; SkyPanel Firmware Updater — Windows Installer (Deutsch / English)
; Build: build_firmware_updater_installer.bat

#define MyAppName "SkyPanel Firmware Updater"
#define MyAppVersion "1.0.4"
#define MyAppPublisher "SkyPanel Store Zurich"
#define MyAppURL "https://a320-shop.ch/konto/downloads"
#define MyAppSupportEmail "info@a320-shop.ch"
#define MyAppExeName "SkyPanelFirmwareUpdater.exe"
#define MyAppIconName "SkyPanelFirmwareUpdater.ico"
#define StagingDir "..\build\staging\SkyPanelFirmwareUpdater"

[Setup]
AppId={{B8C4D2E1-F3A5-4B9C-8D7E-2F1A3B4C5D6E}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL=mailto:{#MyAppSupportEmail}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=C:\Users\skytycoon\Desktop
OutputBaseFilename=SkyPanel_FirmwareUpdater_Setup_{#MyAppVersion}
SetupIconFile=assets\logo.ico
WizardImageFile=assets\wizard-large.bmp
WizardSmallImageFile=assets\wizard-small.bmp
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#MyAppIconName}
VersionInfoVersion={#MyAppVersion}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} Setup
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}

[Languages]
Name: "german"; MessagesFile: "compiler:Languages\German.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
german.AppTagline=Panel-Firmware online laden und Pro Micro flashen. Nur fuer Fenix A320 (MSFS). {#MyAppSupportEmail}
german.LaunchApp=SkyPanel Firmware Updater starten
german.CreateDesktopIcon=Desktop-Verknuepfung erstellen
english.AppTagline=Download panel firmware online and flash Pro Micro. Fenix A320 (MSFS) only. {#MyAppSupportEmail}
english.LaunchApp=Launch SkyPanel Firmware Updater
english.CreateDesktopIcon=Create a desktop shortcut

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#StagingDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "assets\logo.ico"; DestDir: "{app}"; DestName: "{#MyAppIconName}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppIconName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppIconName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchApp}"; Flags: nowait postinstall skipifsilent shellexec

[Code]
procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpWelcome then
    WizardForm.WelcomeLabel2.Caption := ExpandConstant('{cm:AppTagline}');
end;
