"""Tests for DB-backed To-field email auto-suggestions in ComposeDialog."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtWidgets import QApplication

from mailblast.core.validator import ValidatedRecipient
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import Account, AccountRepository
from mailblast.db.repositories.campaign_repo import Campaign, CampaignRepository
from mailblast.db.repositories.message_repo import MessageRepository
from mailblast.ui.views.compose_dialog import ComposeDialog


def _get_app() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_list_known_emails_and_compose_to_autocomplete(tmp_path: Path) -> None:
    _get_app()
    db = Database(tmp_path / "test.db")
    db.initialize()

    acc_repo = AccountRepository(db)
    acc = acc_repo.save(
        Account(
            id=None,
            label="SM Vibration",
            display_name="SM Vibration",
            email="info@smvibration.com",
            username="info@smvibration.com",
            provider_preset="custom",
            smtp_host="smtp.example.com",
            smtp_port=587,
            smtp_security="starttls",
            imap_host="imap.example.com",
            imap_port=993,
            imap_security="ssl",
        )
    )
    assert acc.id is not None

    camp_repo = CampaignRepository(db)
    camp_repo.create_campaign(
        Campaign(
            id=None,
            account_id=acc.id,
            template_id=None,
            name="C1",
            subject_tpl="Hi",
            html_body="<p>Hi</p>",
        ),
        [
            ValidatedRecipient(email="alice@partner.com", name="Alice Partner", custom_fields={}),
        ],
    )

    msg_repo = MessageRepository(db)
    msg_repo.save_local_draft(
        account_id=acc.id,
        draft_id=None,
        to_addr="Bob Client <bob@client.org>, carol@vendor.io",
        subject="Quote",
        body_text="Hello",
        sender="SM Vibration <info@smvibration.com>",
    )

    known = msg_repo.list_known_emails()
    joined = " | ".join(known)
    assert "alice@partner.com" in joined
    assert "bob@client.org" in joined
    assert "carol@vendor.io" in joined
    assert "info@smvibration.com" in joined

    dlg = ComposeDialog(account_repo=acc_repo, msg_repo=msg_repo)
    dlg._on_to_text_edited("alice")
    assert dlg._to_completer.completionCount() == 1
    assert "alice@partner.com" in dlg._to_completer.currentCompletion()

    # Comma-separated multi-recipient completion
    dlg.to_edit.setText("alice@partner.com, bo")
    dlg._on_to_text_edited("alice@partner.com, bo")
    assert dlg._to_completer.completionCount() == 1
    dlg._on_to_suggestion_activated("Bob Client <bob@client.org>")
    assert dlg.to_edit.text() == "alice@partner.com, Bob Client <bob@client.org>"
