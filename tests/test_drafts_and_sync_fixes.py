"""Tests for local draft auto-save, campaign drafts, UIDVALIDITY reset, and FTS5 safety."""

from __future__ import annotations

from pathlib import Path

from imap_tools import MailBox, MailBoxStartTls, MailBoxUnencrypted

from mailblast.core.security import sanitize_email_html
from mailblast.core.validator import ValidatedRecipient
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import Account, AccountRepository
from mailblast.db.repositories.campaign_repo import Campaign, CampaignRepository
from mailblast.db.repositories.message_repo import MessageRepository
from mailblast.workers.imap_worker import ImapSyncWorker


def _make_account(acc_repo: AccountRepository, email: str = "me@company.com") -> Account:
    return acc_repo.save(
        Account(
            id=None,
            label="Work",
            display_name="Work",
            email=email,
            username=email,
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


def test_local_draft_save_update_search_and_delete(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    db = Database(db_path=tmp_path / "drafts.db")
    acc = _make_account(AccountRepository(db))
    msg_repo = MessageRepository(db)

    draft_id = msg_repo.save_local_draft(
        account_id=acc.id,
        draft_id=None,
        to_addr="client@example.com",
        subject="Initial Draft",
        body_text="Hello there",
        sender="Work <me@company.com>",
    )
    assert draft_id > 0

    # Update existing draft in place
    updated_id = msg_repo.save_local_draft(
        account_id=acc.id,
        draft_id=draft_id,
        to_addr="client@example.com",
        subject="Updated Draft",
        body_text="Updated body content",
        sender="Work <me@company.com>",
    )
    assert updated_id == draft_id

    drafts = msg_repo.list_messages(account_id=acc.id, role="drafts")
    assert len(drafts) == 1
    assert drafts[0].subject == "Updated Draft"
    assert drafts[0].body_text == "Updated body content"

    # Punctuation-only FTS5 query must not raise OperationalError
    all_drafts = msg_repo.list_messages(account_id=acc.id, role="drafts", search_query='""')
    assert len(all_drafts) == 1

    # Delete draft after send
    msg_repo.delete_local_draft(draft_id)
    assert msg_repo.list_messages(account_id=acc.id, role="drafts") == []


def test_folder_uid_validity_reset_clears_stale_cache(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    db = Database(db_path=tmp_path / "uv.db")
    acc = _make_account(AccountRepository(db))
    msg_repo = MessageRepository(db)

    inbox = msg_repo.upsert_folder(acc.id, "INBOX")
    msg_repo.update_folder_uid_validity(inbox.id, 1001)
    msg_repo.update_folder_last_uid(inbox.id, 50)
    msg_repo.insert_message(
        account_id=acc.id,
        folder_id=inbox.id,
        uid=50,
        message_id="<old@example.com>",
        in_reply_to="",
        subject="Old UID",
        sender="a@example.com",
        recipients_to="me@company.com",
        recipients_cc="",
        body_text="old",
        body_html="",
        date_utc="2026-12-19T10:00:00Z",
        is_read=True,
        is_bounce=False,
        has_attachments=False,
    )

    msg_repo.reset_folder_cache(inbox.id, 2002)
    refreshed = msg_repo.upsert_folder(acc.id, "INBOX")
    assert refreshed.uid_validity == 2002
    assert refreshed.last_uid == 0
    assert msg_repo.list_messages(account_id=acc.id, role="inbox") == []


def test_campaign_draft_save_and_launch_promotion(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    db = Database(db_path=tmp_path / "camp_drafts.db")
    acc = _make_account(AccountRepository(db))
    camp_repo = CampaignRepository(db)

    draft = camp_repo.save_draft_campaign(
        Campaign(
            id=None,
            account_id=acc.id,
            template_id=None,
            name="Q1 Draft",
            subject_tpl="Hello {{Name}}",
            html_body="<p>Hi</p>",
        )
    )
    assert draft.id is not None
    assert draft.status == "draft"

    # Update draft
    draft.subject_tpl = "Updated {{Name}}"
    camp_repo.save_draft_campaign(draft)
    campaigns = camp_repo.list_campaigns()
    assert len(campaigns) == 1
    assert campaigns[0].subject_tpl == "Updated {{Name}}"

    # Promote draft to queued with recipients
    draft.status = "queued"
    launched = camp_repo.launch_draft_campaign(
        draft,
        [ValidatedRecipient(email="user@example.com", name="User", custom_fields={})],
    )
    assert launched.id == draft.id
    assert camp_repo.get_campaign(draft.id).status == "queued"
    assert camp_repo.get_stats(draft.id).total == 1


def test_imap_worker_connect_mailbox_modes(tmp_path: Path, monkeypatch) -> None:
    db = Database(db_path=tmp_path / "mb.db")
    worker = ImapSyncWorker(db)

    monkeypatch.setattr("mailblast.workers.imap_worker.MailBox", lambda *a, **kw: ("SSL", kw))
    monkeypatch.setattr("mailblast.workers.imap_worker.MailBoxStartTls", lambda *a, **kw: ("STARTTLS", kw))
    monkeypatch.setattr("mailblast.workers.imap_worker.MailBoxUnencrypted", lambda *a, **kw: ("NONE", kw))

    base = Account(
        id=1,
        label="T",
        display_name="T",
        email="t@example.com",
        username="t@example.com",
        provider_preset="custom",
        smtp_host="smtp.example.com",
        smtp_port=587,
        smtp_security="STARTTLS",
        imap_host="imap.example.com",
        imap_port=993,
        imap_security="SSL",
    )
    assert worker._connect_mailbox(base)[0] == "SSL"
    base.imap_security = "STARTTLS"
    assert worker._connect_mailbox(base)[0] == "STARTTLS"
    base.imap_security = "NONE"
    assert worker._connect_mailbox(base)[0] == "NONE"


def test_sanitize_email_html_preserves_css_and_strips_scripts() -> None:
    raw = (
        "<html><head><style>.hdr { color: #0B57D0; font-weight: bold; }</style>"
        "<script>alert(1)</script></head>"
        "<body><div class='hdr' style='background-color:#f0f4ff;padding:12px;' onclick='steal()'>"
        "<a href='javascript:alert(2)'>Bad</a>"
        "<a href='https://example.com'>Good</a>"
        "</div></body></html>"
    )
    cleaned = sanitize_email_html(raw)
    assert "<script" not in cleaned.lower()
    assert "onclick" not in cleaned.lower()
    assert "javascript:" not in cleaned.lower()
    assert "<style>" in cleaned.lower()
    assert "color: #0B57D0" in cleaned
    assert "background-color:#f0f4ff" in cleaned
    assert "https://example.com" in cleaned


def test_sanitize_email_html_recovers_orphaned_css_from_legacy_cache() -> None:
    legacy_cached = (
        "p a, h1 a { text-decoration: underline; } "
        "p { font-size: 14px; font-family: arial; } "
        "<p>Dear Sir,</p><p>Good Afternoon.</p>"
    )
    cleaned = sanitize_email_html(legacy_cached)
    assert "<style>" in cleaned.lower()
    assert "<p>Dear Sir,</p>" in cleaned


def test_delete_messages_across_all_mailboxes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    db = Database(db_path=tmp_path / "delete_msgs.db")
    acc = _make_account(AccountRepository(db))
    msg_repo = MessageRepository(db)

    ids = []
    for idx, folder_name in enumerate(("INBOX", "Sent", "Drafts", "Spam"), start=1):
        folder = msg_repo.upsert_folder(acc.id, folder_name)
        mid = msg_repo.insert_message(
            account_id=acc.id,
            folder_id=folder.id,
            uid=idx,
            message_id=f"<d{idx}@example.com>",
            in_reply_to="",
            subject=f"Subject {folder_name}",
            sender="a@example.com",
            recipients_to="me@company.com",
            recipients_cc="",
            body_text=f"Body {folder_name}",
            body_html="",
            date_utc="2026-12-20T10:00:00Z",
            is_read=True,
            is_bounce=(folder_name == "INBOX"),
            has_attachments=False,
        )
        ids.append(mid)

    deleted = msg_repo.delete_messages(ids)
    assert deleted == 4
    for role in ("inbox", "sent", "drafts", "undelivered", "spam"):
        assert msg_repo.list_messages(account_id=acc.id, role=role) == []
    # FTS5 index should also be clean
    assert msg_repo.list_messages(account_id=acc.id, role="inbox", search_query="Subject") == []


def test_update_message_body_restores_html_and_fts(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    db = Database(db_path=tmp_path / "update_body.db")
    acc = _make_account(AccountRepository(db))
    msg_repo = MessageRepository(db)

    inbox = msg_repo.upsert_folder(acc.id, "INBOX")
    mid = msg_repo.insert_message(
        account_id=acc.id,
        folder_id=inbox.id,
        uid=42,
        message_id="<42@example.com>",
        in_reply_to="",
        subject="Styled Mail",
        sender="a@example.com",
        recipients_to="me@company.com",
        recipients_cc="",
        body_text="Old text",
        body_html="<table><tr><td>Old</td></tr></table>",
        date_utc="2026-12-20T10:00:00Z",
        is_read=True,
        is_bounce=False,
        has_attachments=False,
    )
    assert mid is not None
    ok = msg_repo.update_message_body(
        folder_id=inbox.id,
        uid=42,
        body_text="Restored text",
        body_html="<table bgcolor='#0B57D0'><tr><td style='background-color:#eee;'>Restored</td></tr></table>",
    )
    assert ok == mid
    loaded = msg_repo.get_message(mid)
    assert loaded is not None
    assert "background-color:#eee;" in loaded.body_html
    assert len(msg_repo.list_messages(account_id=acc.id, role="inbox", search_query="Restored")) == 1
