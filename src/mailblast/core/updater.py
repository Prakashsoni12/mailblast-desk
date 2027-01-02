"""GitHub Releases updater with SHA-256 verification and safe installer handoff."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from packaging.version import Version

from mailblast import __version__


@dataclass
class ReleaseInfo:
    version: str
    tag_name: str
    release_notes: str
    installer_url: str
    installer_name: str
    sha256_url: str | None = None


def check_for_github_update(
    repo: str,
    current_version: str = __version__,
    timeout: int = 10,
) -> ReleaseInfo | None:
    """Query GitHub Releases API; return ReleaseInfo if a newer version exists."""
    repo = repo.strip().strip("/")
    if not repo or "/" not in repo:
        return None

    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"MailBlastDesk/{current_version}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            # GitHub returns 404 when no releases have been published yet (or repo is private).
            return None
        raise

    tag = str(data.get("tag_name", "")).strip()
    latest_ver_str = tag.lstrip("vV")
    if not latest_ver_str:
        return None

    if Version(latest_ver_str) <= Version(current_version.lstrip("vV")):
        return None

    assets = data.get("assets", [])
    installer_asset = None
    sha_asset = None
    for asset in assets:
        name = str(asset.get("name", ""))
        lower = name.lower()
        if lower.endswith(".exe"):
            installer_asset = asset
        elif lower.endswith(".sha256") or lower.endswith("sha256sums.txt"):
            sha_asset = asset

    if not installer_asset:
        return None

    return ReleaseInfo(
        version=latest_ver_str,
        tag_name=tag,
        release_notes=str(data.get("body", "")),
        installer_url=str(installer_asset["browser_download_url"]),
        installer_name=str(installer_asset["name"]),
        sha256_url=str(sha_asset["browser_download_url"]) if sha_asset else None,
    )


def download_release_installer(
    release: ReleaseInfo,
    progress_cb: Callable[[int, int], None] | None = None,
    timeout: int = 60,
) -> Path:
    """Download the installer into %TEMP%\\MailBlastDeskUpdate and verify SHA-256 if provided."""
    target_dir = Path(tempfile.gettempdir()) / "MailBlastDeskUpdate"
    target_dir.mkdir(parents=True, exist_ok=True)
    dest_path = target_dir / os.path.basename(release.installer_name)

    req = urllib.request.Request(
        release.installer_url,
        headers={"User-Agent": f"MailBlastDesk/{__version__}"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        downloaded = 0
        chunk_size = 65536
        with open(dest_path, "wb") as fh:
            while True:
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                fh.write(chunk)
                downloaded += len(chunk)
                if progress_cb:
                    progress_cb(downloaded, total)

    if release.sha256_url:
        _verify_sha256(dest_path, release.sha256_url, timeout=timeout)

    return dest_path


def _verify_sha256(file_path: Path, sha_url: str, timeout: int = 15) -> None:
    req = urllib.request.Request(
        sha_url,
        headers={"User-Agent": f"MailBlastDesk/{__version__}"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        content = resp.read().decode("utf-8", errors="replace").strip()

    expected = content.split()[0].lower() if content else ""
    if len(expected) != 64:
        return

    digest = hashlib.sha256()
    with open(file_path, "rb") as fh:
        for block in iter(lambda: fh.read(65536), b""):
            digest.update(block)
    actual = digest.hexdigest().lower()
    if actual != expected:
        file_path.unlink(missing_ok=True)
        raise ValueError(
            f"Installer checksum mismatch (expected {expected[:12]}..., got {actual[:12]}...)."
        )


def cleanup_update_temp() -> None:
    """Remove leftover downloaded installers from %TEMP%\\MailBlastDeskUpdate."""
    target_dir = Path(tempfile.gettempdir()) / "MailBlastDeskUpdate"
    if target_dir.exists():
        shutil.rmtree(target_dir, ignore_errors=True)


def launch_installer_and_exit(installer_path: Path, silent: bool = False) -> None:
    """Launch the downloaded Windows installer; user data in %LOCALAPPDATA% remains untouched."""
    args = [str(installer_path)]
    if silent:
        args.extend(["/SILENT", "/CLOSEAPPLICATIONS"])
    subprocess.Popen(args, close_fds=True)
