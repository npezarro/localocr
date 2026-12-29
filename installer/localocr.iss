; Windows installer for LocalOCR (Inno Setup 6). Built in CI:
;   iscc /DAppVersion=<version> /DSourceDir=<pyinstaller dist\LocalOCR> installer\localocr.iss
; Per-user install: no admin prompt. Settings go to %LOCALAPPDATA%\LocalOCR
; (the installed copy has no "data" folder next to it, so it isn't portable).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\LocalOCR"
#endif

[Setup]
AppId={{62FD4F20-2899-425C-8F69-B6231652F538}
AppName=LocalOCR
AppVersion={#AppVersion}
AppPublisher=LocalOCR
AppPublisherURL=https://github.com/npezarro/localocr
AppSupportURL=https://github.com/npezarro/localocr/issues
DefaultDirName={localappdata}\Programs\LocalOCR
DefaultGroupName=LocalOCR
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=LocalOCR-Setup-x64
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\LocalOCR.exe
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
CloseApplications=force
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "autostart"; Description: "Start LocalOCR when I sign in to Windows"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "data\*"

[Icons]
Name: "{group}\LocalOCR"; Filename: "{app}\LocalOCR.exe"
Name: "{group}\Uninstall LocalOCR"; Filename: "{uninstallexe}"
Name: "{userdesktop}\LocalOCR"; Filename: "{app}\LocalOCR.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "LocalOCR"; ValueData: """{app}\LocalOCR.exe"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\LocalOCR.exe"; Description: "Launch LocalOCR"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{cmd}"; Parameters: "/c taskkill /IM LocalOCR.exe /F"; Flags: runhidden; RunOnceId: "StopLocalOCR"
