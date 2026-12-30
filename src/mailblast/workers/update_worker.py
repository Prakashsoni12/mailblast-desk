"""Background worker for GitHub Releases update checks and installer downloads."""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from mailblast.core.updater import (
    ReleaseInfo,
    check_for_github_update,
    download_release_installer,
)


class UpdateCheckWorker(QThread):
    """Checks GitHub Releases in the background and optionally downloads the installer."""

    update_available = Signal(object, str)  # (ReleaseInfo, downloaded_installer_path)
    up_to_date = Signal()
    check_failed = Signal(str)

    def __init__(self, repo: str, auto_download: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.repo = repo
        self.auto_download = auto_download

    def run(self) -> None:
        try:
            release: ReleaseInfo | None = check_for_github_update(self.repo)
            if release is None:
                self.up_to_date.emit()
                return

            installer_path = ""
            if self.auto_download:
                path = download_release_installer(release)
                installer_path = str(path)

            self.update_available.emit(release, installer_path)
        except Exception as exc:
            self.check_failed.emit(str(exc))
