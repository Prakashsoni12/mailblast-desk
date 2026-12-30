"""Tests for AppSettings persistence and %LOCALAPPDATA% isolation."""

from __future__ import annotations

from pathlib import Path

from mailblast.config.settings import AppSettings


def test_settings_roundtrip(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    s = AppSettings(
        theme="dark",
        imap_sync_interval_minutes=5,
        notify_new_mail=False,
        github_repo="acme/mailblast-desk",
    )
    s.save()

    loaded = AppSettings.load()
    assert loaded.theme == "dark"
    assert loaded.imap_sync_interval_minutes == 5
    assert loaded.notify_new_mail is False
    assert loaded.github_repo == "acme/mailblast-desk"
    assert (tmp_path / "MailBlastDesk" / "settings.json").exists()
