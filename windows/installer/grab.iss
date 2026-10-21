; Grab-Setup.exe. Built by build.ps1, which passes Stage, OutDir, Icon and
; AppVersion; build with that script rather than opening this file directly.
;
; Per-user install into %LOCALAPPDATA%\Grab (the same folder windows\install.ps1
; uses, so it upgrades a script install in place). No admin rights.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{8F3C2B6A-4D1E-4A9B-B7C5-2E6F9A0D1C34}
AppName=Grab
AppVersion={#AppVersion}
AppVerName=Grab {#AppVersion}
AppPublisher=Grab
AppPublisherURL=https://github.com/persistentkeepalive/grab
DefaultDirName={localappdata}\Grab
DisableDirPage=yes
DefaultGroupName=Grab
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutDir}
OutputBaseFilename=Grab-Setup-{#AppVersion}
SetupIconFile={#Icon}
UninstallDisplayIcon={app}\grab.ico
UninstallDisplayName=Grab
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
; don't offer to close the browser: it only reads the extension files
CloseApplications=no

[InstallDelete]
; replaced as a whole, so files dropped from a new version don't linger
Type: filesandordirs; Name: "{app}\extension"
Type: filesandordirs; Name: "{app}\extension-firefox"
Type: filesandordirs; Name: "{app}\python"

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Icon}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Grab activation guide"; Filename: "{app}\WINDOWS-SETUP.md"
Name: "{group}\Grab extension folder"; Filename: "{app}\extension"
Name: "{group}\Uninstall Grab"; Filename: "{uninstallexe}"

[Run]
Filename: "{code:BrowserExe|chrome}"; Parameters: "chrome://extensions"; Description: "Open Chrome's extensions page"; Flags: postinstall nowait skipifsilent; Check: HasBrowser('chrome')
Filename: "{code:BrowserExe|edge}"; Parameters: "edge://extensions"; Description: "Open Edge's extensions page"; Flags: postinstall nowait skipifsilent unchecked; Check: HasBrowser('edge')
Filename: "{code:BrowserExe|brave}"; Parameters: "brave://extensions"; Description: "Open Brave's extensions page"; Flags: postinstall nowait skipifsilent unchecked; Check: HasBrowser('brave')
Filename: "{app}\extension"; Description: "Show the extension folder"; Flags: postinstall shellexec nowait skipifsilent
Filename: "{app}\WINDOWS-SETUP.md"; Description: "Open the activation guide"; Flags: postinstall shellexec nowait skipifsilent unchecked

[UninstallRun]
Filename: "{app}\python\python.exe"; Parameters: "-I ""{app}\register.py"" uninstall ""{app}"""; Flags: runhidden; RunOnceId: "Unregister"

[UninstallDelete]
; the download list and any saved login cookies (state\), yt-dlp's own
; updates, Python's caches. Downloaded files live elsewhere and stay.
Type: filesandordirs; Name: "{app}"

[Code]
function BrowserPath(Name: String): String;
var
  Candidates: TArrayOfString;
  I: Integer;
begin
  Result := '';
  if Name = 'chrome' then begin
    SetArrayLength(Candidates, 3);
    Candidates[0] := ExpandConstant('{localappdata}\Google\Chrome\Application\chrome.exe');
    Candidates[1] := ExpandConstant('{commonpf64}\Google\Chrome\Application\chrome.exe');
    Candidates[2] := ExpandConstant('{commonpf32}\Google\Chrome\Application\chrome.exe');
  end else if Name = 'edge' then begin
    SetArrayLength(Candidates, 2);
    Candidates[0] := ExpandConstant('{commonpf32}\Microsoft\Edge\Application\msedge.exe');
    Candidates[1] := ExpandConstant('{commonpf64}\Microsoft\Edge\Application\msedge.exe');
  end else if Name = 'brave' then begin
    SetArrayLength(Candidates, 3);
    Candidates[0] := ExpandConstant('{localappdata}\BraveSoftware\Brave-Browser\Application\brave.exe');
    Candidates[1] := ExpandConstant('{commonpf64}\BraveSoftware\Brave-Browser\Application\brave.exe');
    Candidates[2] := ExpandConstant('{commonpf32}\BraveSoftware\Brave-Browser\Application\brave.exe');
  end;
  for I := 0 to GetArrayLength(Candidates) - 1 do
    if FileExists(Candidates[I]) then begin
      Result := Candidates[I];
      exit;
    end;
end;

function HasBrowser(Name: String): Boolean;
begin
  Result := BrowserPath(Name) <> '';
end;

function BrowserExe(Name: String): String;
begin
  Result := BrowserPath(Name);
end;

// After the files are in place: register the helper with the browsers, then
// talk to it the way a browser does.
procedure CurStepChanged(CurStep: TSetupStep);
var
  App, Py: String;
  Code: Integer;
begin
  if CurStep <> ssPostInstall then exit;
  App := ExpandConstant('{app}');
  Py := App + '\python\python.exe';
  WizardForm.StatusLabel.Caption := 'Registering the helper with your browsers...';
  if not Exec(Py, '-I "' + App + '\register.py" install "' + App + '"', App, SW_HIDE, ewWaitUntilTerminated, Code) or (Code <> 0) then begin
    SuppressibleMsgBox('Grab couldn''t register its helper with your browsers (code ' + IntToStr(Code) + '). Run the installer again.', mbError, MB_OK, IDOK);
    exit;
  end;
  WizardForm.StatusLabel.Caption := 'Checking the helper...';
  if not Exec(Py, '-I "' + App + '\selftest.py" "' + App + '\grab_host.bat"', App, SW_HIDE, ewWaitUntilTerminated, Code) or (Code <> 0) then
    SuppressibleMsgBox('The helper self-test failed (code ' + IntToStr(Code) + '). Grab may not work: see Troubleshooting in the activation guide.', mbError, MB_OK, IDOK);
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID <> wpFinished then exit;
  WizardForm.FinishedLabel.Caption :=
    'Grab is installed. One more step, done once: turn the extension on in your browser.' + #13#10 + #13#10 +
    'Chrome, Edge, Brave, Opera or Vivaldi:' + #13#10 +
    '  1. Open the extensions page (you can tick it below).' + #13#10 +
    '  2. Turn on Developer mode.' + #13#10 +
    '  3. Click "Load unpacked" and choose this folder:' + #13#10 +
    '      ' + ExpandConstant('{app}\extension') + #13#10 + #13#10 +
    'Firefox: see the activation guide (Start menu > Grab).';
  WizardForm.AdjustLabelHeight(WizardForm.FinishedLabel);
  WizardForm.RunList.Top := WizardForm.FinishedLabel.Top + WizardForm.FinishedLabel.Height + ScaleY(12);
end;
