"""UI tests for SpellcheckTextEdit and ComposeDialog AI integration."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtWidgets import QApplication

from mailblast.config.settings import AppSettings
from mailblast.core.ai_assistant import AiComposeResult
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import AccountRepository
from mailblast.ui.views.compose_dialog import ComposeDialog


def _get_app() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_compose_dialog_spellcheck_and_ai_apply_with_undo(tmp_path: Path) -> None:
    _get_app()
    db = Database(tmp_path / "test.db")
    db.initialize()
    acc_repo = AccountRepository(db)
    cfg = AppSettings(spellcheck_enabled=True, ai_enabled=True, ai_default_tone="professional")

    dlg = ComposeDialog(
        account_repo=acc_repo,
        subject="Meeting",
        quoted_body="On Mon, Bob wrote:\n> See you then?",
        settings=cfg,
    )
    dlg.body_edit.setPlainText(
        "Please recieve this.\n\nOn Mon, Bob wrote:\n> See you then?"
    )

    # Test inline spellcheck suggestion bar + apply
    dlg._on_spelling_suggestion("recieve", "receive", 7, 14)
    assert not dlg.spell_bar.isHidden()
    dlg._apply_spell_suggestion()
    assert "Please receive this." in dlg.body_edit.toPlainText()
    assert dlg.spell_bar.isHidden()

    # Test AI preview + apply preserving quoted reply + Ctrl+Z undo
    dlg._pending_quoted_suffix = "\n\nOn Mon, Bob wrote:\n> See you then?"
    dlg._on_ai_finished(
        True,
        AiComposeResult(
            subject="Meeting Confirmation",
            body="Hi Bob,\n\nI look forward to seeing you then.",
            notes="Polished tone",
        ),
    )
    assert not dlg.ai_review_bar.isHidden()
    assert "I look forward to seeing you then." in dlg.ai_preview_edit.toPlainText()

    dlg._apply_ai_result()
    assert dlg.ai_review_bar.isHidden()
    assert dlg.subject_edit.text() == "Meeting Confirmation"
    applied = dlg.body_edit.toPlainText()
    assert "I look forward to seeing you then." in applied
    assert "> See you then?" in applied

    # Undo restores previous body text
    dlg.body_edit.undo()
    assert "Please receive this." in dlg.body_edit.toPlainText()
    dlg.close()
