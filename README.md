# MailBlast Desk

Windows desktop bulk-mail client with an integrated IMAP inbox.

## Run from Source
```powershell
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m mailblast.main
```

## Run Tests
```powershell
.venv\Scripts\pytest.exe -v
```

## Build Windows Installer
1. Install PyInstaller in `.venv`: `pip install pyinstaller`
2. Build bundle: `pyinstaller packaging\mailblast.spec`
3. Compile `packaging\installer.iss` with Inno Setup 6 to produce `dist\MailBlastDesk-Setup-0.1.0.exe`.
   - All user data (`mailblast.db`, `settings.json`, cached attachments, logs) lives in `%LOCALAPPDATA%\MailBlastDesk\` and credentials in Windows Credential Manager, so updates never overwrite user data.
