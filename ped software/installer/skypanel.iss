; SkyPanel — Windows Installer (Deutsch / English)
; Build: build_installer.bat oder ISCC.exe installer\skypanel.iss

#define MyAppName "SkyPanel"
#define MyAppVersion "0.5.2"
#define MyAppPublisher "SkyPanel Store Zurich"
#define MyAppURL "https://a320-shop.ch"
#define MyAppSupportEmail "info@a320-shop.ch"
#define MyAppExeName "SkyPanel.exe"
#define MyAppIconName "SkyPanel.ico"
#define StagingDir "..\build\staging\SkyPanel"

[Setup]
AppId={{A7B3C9D1-E4F2-4A8B-9C6D-1E2F3A4B5C6D}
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
OutputBaseFilename=SkyPanel_Setup_{#MyAppVersion}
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
german.AppTagline=Panel-Steuerung für MSFS / Fenix A320 Hardware — {#MyAppSupportEmail}
german.LaunchApp=SkyPanel starten
german.CreateDesktopIcon=Desktop-Verknüpfung erstellen
english.AppTagline=Panel control for MSFS / Fenix A320 hardware — {#MyAppSupportEmail}
english.LaunchApp=Launch SkyPanel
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
