"""Tests for CampaignRepository queue state, crash recovery, and message building."""

from __future__ import annotations

from pathlib import Path

from mailblast.core.validator import ValidatedRecipient
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import Account, AccountRepository
from mailblast.db.repositories.campaign_repo import Campaign, CampaignRepository
from mailblast.workers.send_worker import build_personalized_message


def test_campaign_queue_crash_recovery_and_message_build(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)

    att = tmp_path / "offer.txt"
    att.write_text("Special offer", encoding="utf-8")

    db = Database(db_path=tmp_path / "camp.db")
    acc_repo = AccountRepository(db)
    camp_repo = CampaignRepository(db)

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
            daily_limit=100,
        ),
        secret="pw",
    )

    camp = camp_repo.create_campaign(
        Campaign(
            id=None,
            account_id=acc.id,
            template_id=None,
            name="Test Camp",
            subject_tpl="Hello {{Name}}",
            html_body="<p>Hi {{Name}} from {{Company}}</p>",
        ),
        [
            ValidatedRecipient(
                email="r1@example.com",
                name="R1",
                custom_fields={"Name": "R1", "Company": "Acme"},
                attachment_path=str(att),
            )
        ],
    )

    claimed = camp_repo.claim_next_queued(camp.id)
    assert claimed is not None
    assert claimed.status == "sending"

    # Simulate crash recovery on restart
    recovered = camp_repo.recover_in_flight_sending()
    assert recovered == 1

    claimed2 = camp_repo.claim_next_queued(camp.id)
    assert claimed2 is not None

    msg, msg_id = build_personalized_message(
        account=acc,
        campaign=camp,
        recipient_email=claimed2.email,
        recipient_name=claimed2.name,
        custom_fields=claimed2.custom_fields,
        per_recipient_attachment=claimed2.attachment_path,
    )
    assert msg["To"] == "R1 <r1@example.com>"
    assert msg["Subject"] == "Hello R1"
    assert msg["Date"] is not None
    assert msg["Message-ID"] == msg_id
    assert len(list(msg.iter_attachments())) == 1

    camp_repo.mark_sent(claimed2.id, acc.id, msg_id)
    stats = camp_repo.get_stats(camp.id)
    assert stats.sent == 1
    assert stats.queued == 0

    fresh_acc = acc_repo.get_by_id(acc.id)
    assert fresh_acc is not None
    assert fresh_acc.remaining_today == 99
