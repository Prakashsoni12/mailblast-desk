"""Tests for SMTP/DNS diagnostics logging and domain deliverability checks."""

from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

from mailblast.core.dns_check import check_domain_deliverability
from mailblast.core.validator import ValidatedRecipient
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import Account, AccountRepository
from mailblast.db.repositories.campaign_repo import Campaign, CampaignRepository
from mailblast.workers.send_worker import SendWorker


def test_send_logs_persistence_and_smtp_capture(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    db = Database(db_path=tmp_path / "diag.db")
    acc_repo = AccountRepository(db)
    camp_repo = CampaignRepository(db)

    acc = acc_repo.save(
        Account(
            id=None,
            label="Work",
            display_name="Work",
            email="sales@company.com",
            username="sales@company.com",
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

    camp = camp_repo.create_campaign(
        Campaign(
            id=None,
            account_id=acc.id,
            template_id=None,
            name="Diag Camp",
            subject_tpl="Hi",
            html_body="<p>Hi</p>",
        ),
        [ValidatedRecipient(email="prakashsirt8982@gmail.com", name="Prakash", custom_fields={})],
    )

    class _FakeSMTP:
        def mail(self, sender):
            return (250, b"2.1.0 OK")

        def rcpt(self, rcpt):
            return (250, b"2.1.5 OK")

        def data(self, raw):
            return (250, b"2.0.0 OK 1703001234-queue-id")

    msg = EmailMessage()
    msg["From"] = "sales@company.com"
    msg["To"] = "prakashsirt8982@gmail.com"
    msg.set_content("Hello")

    code, reply = SendWorker._send_and_capture_response(
        _FakeSMTP(), "sales@company.com", "prakashsirt8982@gmail.com", msg
    )
    assert code == 250
    assert "1703001234-queue-id" in reply

    camp_repo.add_send_log(
        camp.id,
        event="smtp_accepted",
        email="prakashsirt8982@gmail.com",
        smtp_code=code,
        detail=reply,
    )
    logs = camp_repo.list_send_logs(camp.id)
    assert len(logs) == 1
    assert logs[0]["email"] == "prakashsirt8982@gmail.com"
    assert logs[0]["smtp_code"] == 250


def test_dns_deliverability_warnings_when_missing(monkeypatch) -> None:
    class _EmptyResolver:
        lifetime = 4.0

        def resolve(self, name, rtype):
            raise RuntimeError("NXDOMAIN")

    monkeypatch.setattr("dns.resolver.Resolver", lambda: _EmptyResolver())
    rep = check_domain_deliverability("sales@unconfigured-domain.example")
    assert rep.has_mx is False
    assert rep.has_spf is False
    assert rep.has_dmarc is False
    assert len(rep.warnings) == 3
