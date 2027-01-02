"""Tests for GitHub Releases updater version comparison."""

from __future__ import annotations

import io
import json

from mailblast.core.updater import check_for_github_update, cleanup_update_temp


class _FakeResp:
    def __init__(self, payload: dict) -> None:
        self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_check_for_github_update_newer_and_same(monkeypatch) -> None:
    payload = {
        "tag_name": "v0.2.0",
        "body": "Bug fixes",
        "assets": [
            {
                "name": "MailBlastDesk-Setup-0.2.0.exe",
                "browser_download_url": "https://example.com/setup.exe",
            }
        ],
    }
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=10: _FakeResp(payload))

    rel = check_for_github_update("acme/mailblast-desk", current_version="0.1.0")
    assert rel is not None
    assert rel.version == "0.2.0"
    assert rel.installer_name == "MailBlastDesk-Setup-0.2.0.exe"

    same = check_for_github_update("acme/mailblast-desk", current_version="0.2.0")
    assert same is None


def test_cleanup_update_temp(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path))
    update_dir = tmp_path / "MailBlastDeskUpdate"
    update_dir.mkdir(parents=True, exist_ok=True)
    leftover = update_dir / "MailBlastDesk-Setup-0.2.0.exe"
    leftover.write_bytes(b"fake-exe")

    cleanup_update_temp()
    assert not update_dir.exists()


def test_check_for_github_update_404_returns_none(monkeypatch) -> None:
    import urllib.error

    def _raise_404(req, timeout=10):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", _raise_404)
    assert check_for_github_update("Prakashsoni12/mailblast-desk", current_version="0.2.0") is None
