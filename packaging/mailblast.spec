# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for MailBlast Desk (--onedir Windows bundle)."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

project_root = Path(SPECPATH).parent
icon_path = project_root / "assets" / "icons" / "mailblast.ico"

a = Analysis(
    [str(project_root / "src" / "mailblast" / "main.py")],
    pathex=[str(project_root / "src")],
    binaries=[],
    datas=[
        (str(project_root / "src" / "mailblast" / "db" / "schema.sql"), "mailblast/db"),
        (str(project_root / "assets" / "icons"), "assets/icons"),
        *collect_data_files("spellchecker"),
    ],
    hiddenimports=[
        "keyring.backends.Windows",
        "win32ctypes.pywin32",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MailBlastDesk",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    icon=str(icon_path) if icon_path.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="MailBlastDesk",
)
