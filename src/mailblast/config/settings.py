"""Application paths and persistent user preferences across Windows, macOS, and Linux."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from mailblast import APP_STORAGE_DIR_NAME


def get_app_data_dir() -> Path:
    """Return the OS-appropriate user data directory for MailBlastDesk (created if missing)."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        base = Path(local_app_data)
    elif sys.platform == "win32":
        base = Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        xdg_data = os.environ.get("XDG_DATA_HOME")
        base = Path(xdg_data) if xdg_data else (Path.home() / ".local" / "share")
    data_dir = base / APP_STORAGE_DIR_NAME
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_db_path() -> Path:
    """Return the SQLite database path inside %LOCALAPPDATA%\\MailBlastDesk."""
    return get_app_data_dir() / "mailblast.db"


def get_cache_dir() -> Path:
    """Return the attachment/preview cache directory inside %LOCALAPPDATA%\\MailBlastDesk."""
    cache = get_app_data_dir() / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    return cache


def get_attachments_dir() -> Path:
    """Return the downloaded email attachments directory."""
    att_dir = get_cache_dir() / "attachments"
    att_dir.mkdir(parents=True, exist_ok=True)
    return att_dir


def get_logs_dir() -> Path:
    """Return the log directory inside %LOCALAPPDATA%\\MailBlastDesk."""
    logs = get_app_data_dir() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    return logs


DEFAULT_GITHUB_REPO = "Prakashsoni12/mailblast-desk"


@dataclass
class AppSettings:
    """User-configurable application preferences."""

    theme: str = "system"  # "light" | "dark" | "system"
    imap_sync_interval_minutes: int = 3
    default_delay_min_sec: int = 5
    default_delay_max_sec: int = 15
    notify_new_mail: bool = True
    notify_delivery_events: bool = True
    auto_check_updates: bool = True
    github_repo: str = DEFAULT_GITHUB_REPO
    spellcheck_enabled: bool = True
    ai_enabled: bool = True
    ai_provider: str = "openai"  # "openai" | "gemini" | "ollama" | "custom"
    ai_base_url: str = ""
    ai_model: str = "gpt-4o-mini"
    ai_default_tone: str = "professional"
    memory_mode: str = "auto"  # "auto" | "balanced" | "low_memory"
    auto_trim_memory: bool = True

    @classmethod
    def settings_file(cls) -> Path:
        return get_app_data_dir() / "settings.json"

    @classmethod
    def load(cls) -> "AppSettings":
        path = cls.settings_file()
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            valid_fields = {f for f in cls.__dataclass_fields__}
            filtered = {k: v for k, v in raw.items() if k in valid_fields}
            if not filtered.get("github_repo"):
                filtered["github_repo"] = DEFAULT_GITHUB_REPO
            return cls(**filtered)
        except (OSError, json.JSONDecodeError, TypeError):
            return cls()

    def save(self) -> None:
        path = self.settings_file()
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
