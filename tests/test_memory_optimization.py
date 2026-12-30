"""Tests for cross-OS paths, memory budgeting, lightweight message summaries, and memory trimming."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QApplication

from mailblast.config.settings import AppSettings, get_app_data_dir
from mailblast.core.memory_optimizer import (
    compute_memory_budget,
    get_process_memory_mb,
    get_system_total_ram_mb,
    trim_process_memory,
)
from mailblast.core.spellcheck import (
    get_spellcheck_service,
    is_spellcheck_loaded,
    release_spellcheck_service,
)
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import Account, AccountRepository
from mailblast.db.repositories.message_repo import MessageRepository
from mailblast.ui.widgets.spellcheck_text_edit import SpellcheckTextEdit


def test_memory_budget_adapts_to_device_ram() -> None:
    low_auto = compute_memory_budget("auto", system_ram_mb=4096)
    assert low_auto.effective_mode == "low_memory"
    assert low_auto.inbox_page_limit == 200
    assert low_auto.webengine_cache_mb == 0

    high_auto = compute_memory_budget("auto", system_ram_mb=16384)
    assert high_auto.effective_mode == "balanced"
    assert high_auto.inbox_page_limit == 500
    assert high_auto.webengine_cache_mb == 16

    forced_low = compute_memory_budget("low_memory", system_ram_mb=32768)
    assert forced_low.effective_mode == "low_memory"

    forced_bal = compute_memory_budget("balanced", system_ram_mb=4096)
    assert forced_bal.effective_mode == "balanced"


def test_system_and_process_memory_probes() -> None:
    ram = get_system_total_ram_mb()
    rss = get_process_memory_mb()
    assert ram is None or ram > 0
    assert rss is None or rss > 0


def test_list_message_summaries_truncates_large_bodies(tmp_path: Path) -> None:
    db = Database(tmp_path / "test_summary.db")
    acc_repo = AccountRepository(db)
    msg_repo = MessageRepository(db)

    acc = acc_repo.save(
        Account(
            id=None,
            label="Work",
            display_name="Tester",
            email="tester@example.com",
            username="tester@example.com",
            provider_preset="custom",
            smtp_host="smtp.example.com",
            smtp_port=587,
            smtp_security="STARTTLS",
            imap_host="imap.example.com",
            imap_port=993,
            imap_security="SSL",
        )
    )
    folder = msg_repo.upsert_folder(acc.id, "INBOX")  # type: ignore[arg-type]
    huge_text = "A" * 5000
    huge_html = "<p>" + ("B" * 20000) + "</p>"
    msg_id = msg_repo.insert_message(
        account_id=acc.id,  # type: ignore[arg-type]
        folder_id=folder.id,
        uid=1,
        message_id="<1@example.com>",
        in_reply_to="",
        subject="Large Email",
        sender="sender@example.com",
        recipients_to="tester@example.com",
        recipients_cc="",
        body_text=huge_text,
        body_html=huge_html,
        date_utc="2026-12-27T00:00:00+00:00",
        is_read=False,
        is_bounce=False,
        has_attachments=False,
    )
    assert msg_id is not None

    summaries = msg_repo.list_message_summaries(account_id=acc.id, role="inbox", limit=50)
    assert len(summaries) == 1
    assert len(summaries[0].body_text) <= 220
    assert summaries[0].body_html == ""  # skipped when body_text is non-empty

    full_msg = msg_repo.get_message(msg_id)
    assert full_msg is not None
    assert len(full_msg.body_text) == 5000
    assert len(full_msg.body_html) == len(huge_html)


def test_spellcheck_lazy_load_and_release(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None

    release_spellcheck_service()
    assert is_spellcheck_loaded() is False

    editor_off = SpellcheckTextEdit(spellcheck_enabled=False)
    assert is_spellcheck_loaded() is False
    editor_off.deleteLater()

    get_spellcheck_service()
    assert is_spellcheck_loaded() is True

    db = Database(tmp_path / "test_trim.db")
    stats = trim_process_memory(db=db, release_spellcheck=True, clear_webengine_cache=False)
    assert stats["spellcheck_released"] is True
    assert is_spellcheck_loaded() is False


def test_cross_os_app_data_dir_and_settings(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr("mailblast.config.settings.sys.platform", "linux")

    linux_dir = get_app_data_dir()
    assert linux_dir == tmp_path / "xdg" / "MailBlastDesk"
    assert linux_dir.is_dir()

    s = AppSettings(memory_mode="low_memory", auto_trim_memory=False)
    s.save()
    loaded = AppSettings.load()
    assert loaded.memory_mode == "low_memory"
    assert loaded.auto_trim_memory is False
