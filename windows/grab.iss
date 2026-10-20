; Grab-Setup.exe: installs the Grab helper for the current user (no admin).
; Built by .github/workflows/windows.yml:
;   iscc /DAppVersion=0.3.0 windows\grab.iss
; after PyInstaller has put grab_host.exe in dist\grab_host\ and
; firefox\make_firefox.py has made dist\extension-firefox\.
;
; Same folder as windows\install.ps1 (%LOCALAPPDATA%\Grab) and the same
; registry keys, so it installs over a script install and keeps the
; extension's path. Downloads and the download list (state\) are never touched.

#ifndef AppVersion
  #error Pass the version: iscc /DAppVersion=x.y.z grab.iss
#endif

[Setup]
AppId={{4661827D-97B5-42BF-AEF8-D504336F06F2}
AppName=Grab
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersion}
DefaultDirName={localappdata}\Grab
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
MinVersion=10.0
ArchitecturesAllowed=x64compatible
OutputDir=..\dist
OutputBaseFilename=Grab-Setup-{#AppVersion}
SetupIconFile=grab.ico
UninstallDisplayIcon={app}\helper\grab_host.exe
UninstallDisplayName=Grab
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; a running download holds the helper's files open; offer to close it
; (Pause keeps the progress, Resume carries on)
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll,*.pyd
RestartApplications=no

[Messages]
FinishedLabel=Grab's helper is installed.%n%nLast step, in Chrome, Edge, Brave, Opera or Vivaldi:%n1. Open the extensions page (chrome://extensions) and turn on Developer mode.%n2. Click "Load unpacked" and choose the Grab\extension folder that opens below (in AppData\Local).%n3. Reload any tabs that were already open.%n%nFirefox: see the Firefox section of INSTALL.md.

[Tasks]
Name: tools; Description: "Install missing download tools with winget (yt-dlp, ffmpeg, aria2, deno)"

[InstallDelete]
; the previous version's program files, so nothing stale is left behind;
; only folders this setup fills itself
Type: filesandordirs; Name: "{app}\helper"
Type: filesandordirs; Name: "{app}\extension"
Type: filesandordirs; Name: "{app}\extension-firefox"

[Files]
Source: "..\dist\grab_host\*"; DestDir: "{app}\helper"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\extension\*"; DestDir: "{app}\extension"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\dist\extension-firefox\*"; DestDir: "{app}\extension-firefox"; Flags: ignoreversion recursesubdirs createallsubdirs

[Registry]
; Opera and Vivaldi read Chrome's key. A browser that isn't installed never
; reads its key, so registering all of them is harmless.
Root: HKCU; Subkey: "Software\Google\Chrome\NativeMessagingHosts\local.grab"; ValueType: string; ValueName: ""; ValueData: "{app}\local.grab.json"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Microsoft\Edge\NativeMessagingHosts\local.grab"; ValueType: string; ValueName: ""; ValueData: "{app}\local.grab.json"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\local.grab"; ValueType: string; ValueName: ""; ValueData: "{app}\local.grab.json"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Chromium\NativeMessagingHosts\local.grab"; ValueType: string; ValueName: ""; ValueData: "{app}\local.grab.json"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Mozilla\NativeMessagingHosts\local.grab"; ValueType: string; ValueName: ""; ValueData: "{app}\local.grab.firefox.json"; Flags: uninsdeletekey

[Run]
; writes the two manifests the keys point at, installs missing tools, and
; runs the self-test, in a console window so winget's progress shows
Filename: "{app}\helper\grab_host.exe"; Parameters: "{code:SetupArgs}"; StatusMsg: "Setting up the helper and checking the download tools..."; Flags: waituntilterminated
Filename: "{app}\extension"; Description: "Open the extension folder (for Load unpacked)"; Flags: postinstall shellexec skipifsilent nowait

[UninstallDelete]
Type: files; Name: "{app}\local.grab.json"
Type: files; Name: "{app}\local.grab.firefox.json"

[Code]
function SetupArgs(Param: String): String;
begin
  Result := '--setup';
  if not WizardIsTaskSelected('tools') then
    Result := Result + ' --no-tools';
  if WizardSilent then
    Result := Result + ' --no-pause';
end;
