; Inno Setup Script for MailBlast Desk
; Preserves all user data in %LOCALAPPDATA%\MailBlastDesk across upgrades and uninstalls.

#define MyAppName "MailBlast Desk"
#define MyAppVersion "0.2.0"
#define MyAppPublisher "MailBlast Desk"
#define MyAppExeName "MailBlastDesk.exe"

[Setup]
AppId={{7E8C3A42-9F5E-4C4B-A1D2-5E1B8E04A901}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
LicenseFile=..\LICENSE.txt
SetupIconFile=..\assets\icons\mailblast.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=MailBlastDesk-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Remove disposable cache and temp update downloads while preserving mailblast.db (templates, signatures, accounts) and settings.json
Type: filesandordirs; Name: "{localappdata}\MailBlastDesk\cache"
Type: filesandordirs; Name: "{localappdata}\..\Temp\MailBlastDeskUpdate"

[Files]
Source: "..\dist\MailBlastDesk\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall
