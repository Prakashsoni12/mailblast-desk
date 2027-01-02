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
    excludes=[
        "tkinter",
        "_tkinter",
        "unittest",
        "pydoc",
        "doctest",
        "pytest",
        "_pytest",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.Qt3DInput",
        "PySide6.Qt3DLogic",
        "PySide6.Qt3DAnimation",
        "PySide6.Qt3DExtras",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtGraphs",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtBluetooth",
        "PySide6.QtNfc",
        "PySide6.QtSensors",
        "PySide6.QtSerialPort",
        "PySide6.QtSerialBus",
        "PySide6.QtSql",
        "PySide6.QtTest",
        "PySide6.QtDesigner",
        "PySide6.QtHelp",
        "PySide6.QtRemoteObjects",
        "PySide6.QtScxml",
        "PySide6.QtStateMachine",
        "PySide6.QtTextToSpeech",
    ],
    noarchive=False,
)

# Strip unused Chromium DevTools .pak files and non-English WebEngine locales
_EXCLUDED_DATA_NAMES = {
    "qtwebengine_devtools_resources.debug.pak",
    "qtwebengine_devtools_resources.pak",
}
_KEEP_LOCALES = {"en-us.pak", "en-gb.pak"}
a.datas = [
    entry
    for entry in a.datas
    if Path(entry[0]).name.lower() not in _EXCLUDED_DATA_NAMES
    and not (
        "qtwebengine_locales" in entry[0].replace("\\", "/").lower()
        and Path(entry[0]).name.lower() not in _KEEP_LOCALES
    )
]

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
