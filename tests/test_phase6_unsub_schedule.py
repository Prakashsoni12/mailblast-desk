"""Tests for unsubscribe list management, bounce suppression, and scheduled campaigns."""

from __future__ import annotations

from pathlib import Path

from mailblast.core.validator import ValidatedRecipient
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import Account, AccountRepository
from mailblast.db.repositories.campaign_repo import Campaign, CampaignRepository


def test_unsubscribe_and_suppress_bounced(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    db = Database(db_path=tmp_path / "p6.db")
    acc_repo = AccountRepository(db)
    camp_repo = CampaignRepository(db)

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
            imap_host="",
            imap_port=993,
            imap_security="SSL",
        ),
        secret="pw",
    )

    camp_repo.add_unsubscribed("OptOut@Example.com", reason="User requested")
    assert "optout@example.com" in camp_repo.get_unsubscribed_emails()

    camp = camp_repo.create_campaign(
        Campaign(
            id=None,
            account_id=acc.id,
            template_id=None,
            name="Scheduled Camp",
            subject_tpl="Hi",
            html_body="<p>Hi</p>",
            status="scheduled",
            scheduled_at="2026-12-19T10:00:00+00:00",
        ),
        [ValidatedRecipient(email="bounce@example.com", name="B", custom_fields={})],
    )

    # Scheduled query
    due_before = camp_repo.list_due_scheduled_campaigns("2026-12-19T09:59:00+00:00")
    assert due_before == []
    due_after = camp_repo.list_due_scheduled_campaigns("2026-12-19T10:01:00+00:00")
    assert len(due_after) == 1
    assert due_after[0].id == camp.id

    # Mark bounced and suppress
    with db.session() as conn:
        conn.execute(
            "UPDATE campaign_recipients SET status = 'bounced', bounce_reason = '550 Unknown' "
            "WHERE campaign_id = ?",
            (camp.id,),
        )
    added = camp_repo.suppress_bounced_from_campaign(camp.id)
    assert added == 1
    assert "bounce@example.com" in camp_repo.get_unsubscribed_emails()

    camp_repo.remove_unsubscribed("optout@example.com")
    assert "optout@example.com" not in camp_repo.get_unsubscribed_emails()
