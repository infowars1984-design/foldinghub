; Inno Setup script: makes FoldingHubHelper-Setup.exe from the built FoldingHubHelper.exe. Installs for the current user (no admin needed).
[Setup]
AppName=Folding Hub Helper
AppVersion=1.1.19
AppPublisher=Folding Hub
DefaultDirName={localappdata}\Programs\FoldingHubHelper
DefaultGroupName=Folding Hub
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=FoldingHubHelper-Setup
Compression=lzma
SolidCompression=yes
DisableProgramGroupPage=yes
UninstallDisplayName=Folding Hub Helper

[Files]
Source: "..\dist\FoldingHubHelper.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Folding Hub Helper"; Filename: "{app}\FoldingHubHelper.exe"
Name: "{autodesktop}\Folding Hub Helper"; Filename: "{app}\FoldingHubHelper.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Add a shortcut to the desktop"
Name: "startup"; Description: "Start automatically when I sign in to Windows, and begin helping"; Flags: unchecked

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Folding Hub Helper"; ValueData: """{app}\FoldingHubHelper.exe"" --auto"; Flags: uninsdeletevalue; Tasks: startup

[Run]
Filename: "{app}\FoldingHubHelper.exe"; Description: "Start Folding Hub Helper"; Flags: nowait postinstall skipifsilent
