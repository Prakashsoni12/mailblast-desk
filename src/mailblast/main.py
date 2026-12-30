"""Application entry point for MailBlast Desk."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from mailblast import APP_NAME
from mailblast.config.settings import AppSettings
from mailblast.db.connection import Database
from mailblast.ui.main_window import MainWindow
from mailblast.ui.theme_manager import apply_theme


def _set_windows_app_id() -> None:
    """Set explicit Windows AppUserModelID so taskbar shows app icon instead of python.exe."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MailBlastDesk.App.1")
        except Exception:
            pass


def _resolve_icon_path() -> Path | None:
    meipass = getattr(sys, "_MEIPASS", None)
    roots = [Path(meipass)] if meipass else []
    roots.append(Path(__file__).resolve().parents[2])
    roots.append(Path(__file__).resolve().parents[1])
    for root in roots:
        for name in ("mailblast.ico", "mailblast.png"):
            candidate = root / "assets" / "icons" / name
            if candidate.is_file():
                return candidate
    return None


def main() -> int:
    _set_windows_app_id()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    icon_path = _resolve_icon_path()
    if icon_path is not None:
        app.setWindowIcon(QIcon(str(icon_path)))

    settings = AppSettings.load()
    apply_theme(app, settings.theme)

    db = Database()
    window = MainWindow(db=db, settings=settings)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
