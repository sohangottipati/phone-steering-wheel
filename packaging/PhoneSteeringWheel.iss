; Inno Setup script for Phone Steering Wheel. Built by packaging/build.py:
;   ISCC.exe /DMyVersion=1.2.0 packaging\PhoneSteeringWheel.iss
; Installs for the current user only (no admin prompt) into
; %LOCALAPPDATA%\Programs\Phone Steering Wheel. Settings and the HTTPS
; certificate stay in %LOCALAPPDATA%\PhoneSteeringWheel.
;
; The virtual Xbox controller needs the ViGEmBus driver. If it isn't installed,
; the installer offers it as a (pre-ticked) checkbox and runs its own installer,
; which asks Windows for permission once. Silent installs (the in-app updater)
; never touch the driver.

#ifndef MyVersion
  #define MyVersion "0.0.0"
#endif

[Setup]
AppId={{5CDE06D7-6CC2-4411-AD6A-0B745A157527}
AppName=Phone Steering Wheel
AppVersion={#MyVersion}
AppVerName=Phone Steering Wheel {#MyVersion}
AppPublisher=Sohan Gottipati
AppPublisherURL=https://sohan.website/wheel/download
AppSupportURL=https://github.com/sohangottipati/phone-steering-wheel
AppUpdatesURL=https://github.com/sohangottipati/phone-steering-wheel/releases
VersionInfoVersion={#MyVersion}
VersionInfoProductName=Phone Steering Wheel
VersionInfoDescription=Phone Steering Wheel installer
DefaultDirName={localappdata}\Programs\Phone Steering Wheel
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=PhoneSteeringWheelSetup
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\PhoneSteeringWheel.exe
UninstallDisplayName=Phone Steering Wheel
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "vigembus"; Description: "Install the controller driver (ViGEmBus). Needed for Xbox controller mode."; GroupDescription: "Controller:"; Check: ViGEmBusMissing

[InstallDelete]
; start each update from a clean app folder
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\PhoneSteeringWheel\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Phone Steering Wheel"; Filename: "{app}\PhoneSteeringWheel.exe"
Name: "{autodesktop}\Phone Steering Wheel"; Filename: "{app}\PhoneSteeringWheel.exe"; Tasks: desktopicon

[Run]
; the driver's own installer (bundled with the app); Windows asks for permission
Filename: "msiexec.exe"; Parameters: "/i ""{app}\_internal\vgamepad\win\vigem\install\x64\ViGEmBusSetup_x64.msi"" /passive /norestart"; StatusMsg: "Installing the controller driver..."; Tasks: vigembus; Flags: shellexec waituntilterminated; Verb: runas; Check: not WizardSilent
; normal install: a "Launch Phone Steering Wheel" checkbox on the last page
Filename: "{app}\PhoneSteeringWheel.exe"; Description: "Launch Phone Steering Wheel"; Flags: nowait postinstall skipifsilent
; silent install (the in-app updater): start it again by itself
Filename: "{app}\PhoneSteeringWheel.exe"; Flags: nowait; Check: WizardSilent

[Code]
function ViGEmBusMissing: Boolean;
begin
  Result := not RegKeyExists(HKLM, 'SYSTEM\CurrentControlSet\Services\ViGEmBus');
end;
