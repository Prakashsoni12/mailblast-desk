"""Tests for bounce detection, FTS5 inbox search, and campaign bounce/reply correlation."""

from __future__ import annotations

from pathlib import Path

from mailblast.core.bounce_parser import parse_bounce_message
from mailblast.core.validator import ValidatedRecipient
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import Account, AccountRepository
from mailblast.db.repositories.campaign_repo import Campaign, CampaignRepository
from mailblast.db.repositories.message_repo import MessageRepository


def test_parse_bounce_rfc3464_and_heuristic() -> None:
    raw_dsn = (
        b"From: Mail Delivery Subsystem <mailer-daemon@googlemail.com>\r\n"
        b"Subject: Delivery Status Notification (Failure)\r\n"
        b"Content-Type: multipart/report; report-type=delivery-status; boundary=bnd1\r\n\r\n"
        b"--bnd1\r\nContent-Type: text/plain\r\n\r\nAddress not found.\r\n"
        b"--bnd1\r\nContent-Type: message/delivery-status\r\n\r\n"
        b"Final-Recipient: rfc822; baduser@example.org\r\n"
        b"Status: 5.1.1\r\n"
        b"Diagnostic-Code: smtp; 550 5.1.1 User unknown\r\n"
        b"--bnd1\r\nContent-Type: message/rfc822\r\n\r\n"
        b"Message-ID: <msg-123@company.com>\r\n"
        b"--bnd1--\r\n"
    )
    info = parse_bounce_message(
        subject="Delivery Status Notification (Failure)",
        sender="mailer-daemon@googlemail.com",
        body_text="Address not found.",
        raw_rfc822=raw_dsn,
    )
    assert info.is_bounce is True
    assert info.failed_address == "baduser@example.org"
    assert "550 5.1.1" in info.reason
    assert info.original_message_id == "<msg-123@company.com>"

    # Non-bounce normal email
    normal = parse_bounce_message("Q4 Proposal", "partner@acme.com", "Looks good!")
    assert normal.is_bounce is False


def test_inbox_search_and_bounce_reply_correlation(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    db = Database(db_path=tmp_path / "inbox.db")
    acc_repo = AccountRepository(db)
    camp_repo = CampaignRepository(db)
    msg_repo = MessageRepository(db)

    acc = acc_repo.save(
        Account(
            id=None,
            label="Work",
            display_name="Work",
            email="me@company.com",
            username="me@company.com",
            provider_preset="custom",
            smtp_host="smtp.company.com",
            smtp_port=587,
            smtp_security="STARTTLS",
            imap_host="imap.company.com",
            imap_port=993,
            imap_security="SSL",
        ),
        secret="pw",
    )

    camp = camp_repo.create_campaign(
        Campaign(
            id=None,
            account_id=acc.id,
            template_id=None,
            name="Outreach",
            subject_tpl="Hi",
            html_body="<p>Hi</p>",
        ),
        [
            ValidatedRecipient(email="bad@example.com", name="Bad", custom_fields={}),
            ValidatedRecipient(email="good@example.com", name="Good", custom_fields={}),
        ],
    )
    rec1 = camp_repo.claim_next_queued(camp.id)
    camp_repo.mark_sent(rec1.id, acc.id, "<m1@company.com>")
    rec2 = camp_repo.claim_next_queued(camp.id)
    camp_repo.mark_sent(rec2.id, acc.id, "<m2@company.com>")

    inbox = msg_repo.upsert_folder(acc.id, "INBOX")
    bounce_info = parse_bounce_message(
        "Undelivered Mail Returned to Sender",
        "MAILER-DAEMON@mx.example.com",
        "Delivery failed for bad@example.com: 550 5.1.1 User unknown",
    )
    msg_repo.insert_message(
        account_id=acc.id,
        folder_id=inbox.id,
        uid=1,
        message_id="<b1@mx.example.com>",
        in_reply_to="",
        subject="Undelivered Mail Returned to Sender",
        sender="MAILER-DAEMON@mx.example.com",
        recipients_to="me@company.com",
        recipients_cc="",
        body_text="550 5.1.1 User unknown",
        body_html="",
        date_utc="2026-12-19T10:00:00Z",
        is_read=False,
        is_bounce=bounce_info.is_bounce,
        has_attachments=False,
    )
    msg_repo.apply_bounce_correlation(bounce_info)

    msg_repo.insert_message(
        account_id=acc.id,
        folder_id=inbox.id,
        uid=2,
        message_id="<r1@example.com>",
        in_reply_to="<m2@company.com>",
        subject="Re: Hi",
        sender="good@example.com",
        recipients_to="me@company.com",
        recipients_cc="",
        body_text="Interested in your proposal!",
        body_html="",
        date_utc="2026-12-19T10:05:00Z",
        is_read=False,
        is_bounce=False,
        has_attachments=False,
    )
    msg_repo.apply_reply_correlation("<m2@company.com>", "good@example.com")

    stats = camp_repo.get_stats(camp.id)
    assert stats.bounced == 1
    assert stats.replied == 1

    undelivered = msg_repo.list_messages(account_id=acc.id, role="undelivered")
    assert len(undelivered) == 1

    search_hits = msg_repo.list_messages(account_id=acc.id, role="inbox", search_query="proposal")
    assert len(search_hits) == 1
    assert search_hits[0].sender == "good@example.com"


def test_local_sent_message_appears_in_sent_folder_and_search(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    db = Database(db_path=tmp_path / "sent.db")
    acc_repo = AccountRepository(db)
    msg_repo = MessageRepository(db)

    acc = acc_repo.save(
        Account(
            id=None,
            label="Work",
            display_name="Sender",
            email="sender@company.com",
            username="sender@company.com",
            provider_preset="custom",
            smtp_host="smtp.company.com",
            smtp_port=587,
            smtp_security="STARTTLS",
            imap_host="",
            imap_port=993,
            imap_security="SSL",
        ),
        secret="pw",
    )

    msg_repo.record_local_sent_message(
        account_id=acc.id,
        message_id="<sent-1@company.com>",
        in_reply_to="",
        subject="Welcome Packet",
        sender="Sender <sender@company.com>",
        recipients_to="client@example.com",
        body_text="Attached is your welcome packet.",
        body_html="<p>Attached is your welcome packet.</p>",
        has_attachments=True,
    )

    sent_msgs = msg_repo.list_messages(account_id=acc.id, role="sent")
    assert len(sent_msgs) == 1
    assert sent_msgs[0].subject == "Welcome Packet"
    assert sent_msgs[0].recipients_to == "client@example.com"

    search_sent = msg_repo.list_messages(account_id=acc.id, role="sent", search_query="welcome")
    assert len(search_sent) == 1


def test_folder_min_uid_tracks_oldest_cached_uid(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    db = Database(db_path=tmp_path / "minuid.db")
    acc_repo = AccountRepository(db)
    msg_repo = MessageRepository(db)

    acc = acc_repo.save(
        Account(
            id=None,
            label="Work",
            display_name="Work",
            email="me@company.com",
            username="me@company.com",
            provider_preset="custom",
            smtp_host="smtp.company.com",
            smtp_port=587,
            smtp_security="STARTTLS",
            imap_host="imap.company.com",
            imap_port=993,
            imap_security="SSL",
        ),
        secret="pw",
    )
    inbox = msg_repo.upsert_folder(acc.id, "INBOX")
    assert msg_repo.get_folder_min_uid(inbox.id) is None

    for uid in (120, 105, 150):
        msg_repo.insert_message(
            account_id=acc.id,
            folder_id=inbox.id,
            uid=uid,
            message_id=f"<m{uid}@example.com>",
            in_reply_to="",
            subject=f"Msg {uid}",
            sender="a@example.com",
            recipients_to="me@company.com",
            recipients_cc="",
            body_text="hello",
            body_html="",
            date_utc="2026-12-19T10:00:00Z",
            is_read=True,
            is_bounce=False,
            has_attachments=False,
        )
    assert msg_repo.get_folder_min_uid(inbox.id) == 105
    assert msg_repo.get_folder_uids(inbox.id) == {105, 120, 150}
