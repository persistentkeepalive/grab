<#
Install Grab on Windows for the current user (no admin rights needed).

  install.cmd

What it does:
  1. Installs Python, yt-dlp, aria2, ffmpeg and deno with winget (skips any
     that are already there).
  2. Copies the helper and the extension to %LOCALAPPDATA%\Grab\.
  3. Registers the helper under HKCU (your user only) for Chrome, Edge, Brave,
     Chromium and Firefox. Opera and Vivaldi read Chrome's registration.
  4. Runs a self-test that talks to the helper the way Chrome does.
Re-running it updates the files in place. Nothing is deleted.
#>
param(
    # older versions registered Edge/Brave only on request; now always, so these do nothing
    [switch]$Edge,
    [switch]$Brave,
    [switch]$SkipWinget
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2

$HostName = 'local.grab'
$ExtId    = 'jhjfefgonnnilmhedbifpgogjdeceebj'   # fixed by the "key" in extension\manifest.json
$GeckoId  = 'grab@local.grab'                    # Firefox: browser_specific_settings in the same file
$Root     = Split-Path -Parent $PSScriptRoot
$Dest     = Join-Path $env:LOCALAPPDATA 'Grab'
$Utf8     = New-Object System.Text.UTF8Encoding($false)   # Chrome's JSON reader doesn't want a BOM

function Say($text, $color = 'Gray') { Write-Host $text -ForegroundColor $color }

function Update-SessionPath {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user    = [Environment]::GetEnvironmentVariable('Path', 'User')
    $links   = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links'
    $env:Path = (@($machine, $user, $links) | Where-Object { $_ }) -join ';'
}

function Test-Tool($name) {
    return [bool](Get-Command $name -ErrorAction SilentlyContinue)
}

function Find-Python {
    # the py launcher knows real installs; "python" may be the Microsoft Store stub
    if (Test-Tool 'py') {
        try {
            $exe = (& py -3 -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1)
            if ($exe -and (Test-Path $exe)) { return $exe.Trim() }
        } catch { }   # no launcher or no Python behind it: try the next way
    }
    $cmd = Get-Command python -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike '*\WindowsApps\*' } | Select-Object -First 1
    if ($cmd) { return $cmd.Source }
    $found = Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python3*\python.exe') -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1
    if ($found) { return $found.FullName }
    return $null
}

function Install-WingetPackage($id, $userScope) {
    $wingetArgs = @('install', '--id', $id, '-e', '--silent', '--accept-package-agreements', '--accept-source-agreements')
    if ($userScope) { $wingetArgs += @('--scope', 'user') }
    Say "  winget install $id"
    & winget @wingetArgs | Out-Host
    # -1978335189 = already installed; -1978335135 = no applicable upgrade
    if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne -1978335189 -and $LASTEXITCODE -ne -1978335135) {
        Say "  winget reported exit code $LASTEXITCODE for $id" 'Yellow'
        return $false
    }
    return $true
}

# ---------- 1. tools ----------

Say "`n== Tools" 'Cyan'
$failed = @()
if (-not $SkipWinget) {
    if (-not (Test-Tool 'winget')) {
        Say "winget is missing. Install 'App Installer' from the Microsoft Store, then run this again." 'Red'
        exit 1
    }
    $packages = @(
        @{ Cmd = 'python';  Id = 'Python.Python.3.13'; User = $true },
        @{ Cmd = 'yt-dlp';  Id = 'yt-dlp.yt-dlp';      User = $false },
        @{ Cmd = 'aria2c';  Id = 'aria2.aria2';        User = $false },
        @{ Cmd = 'ffmpeg';  Id = 'Gyan.FFmpeg';        User = $false },
        @{ Cmd = 'deno';    Id = 'DenoLand.Deno';      User = $false }
    )
    foreach ($p in $packages) {
        $have = if ($p.Cmd -eq 'python') { [bool](Find-Python) } else { Test-Tool $p.Cmd }
        if ($have) { Say "  $($p.Cmd): already installed"; continue }
        if (-not (Install-WingetPackage $p.Id $p.User)) { $failed += $p.Id }
        Update-SessionPath
    }
}
Update-SessionPath

$Python = Find-Python
if (-not $Python) {
    Say "Python wasn't found after installing. Open a new terminal and run install.cmd again." 'Red'
    exit 1
}
& $Python -c "import sys; sys.exit(sys.version_info < (3, 8))"
if ($LASTEXITCODE -ne 0) {
    Say "Python at $Python is older than 3.8. Run: winget install Python.Python.3.13 --scope user, then run install.cmd again." 'Red'
    exit 1
}
Say "  python: $Python"

# ---------- 2. files ----------

Say "`n== Files -> $Dest" 'Cyan'
New-Item -ItemType Directory -Force -Path $Dest, (Join-Path $Dest 'extension') | Out-Null
Copy-Item (Join-Path $Root 'host\grab_host.py') $Dest -Force
Copy-Item (Join-Path $Root 'host\selftest.py') $Dest -Force
# robocopy /E: copy the folder tree into place, never deleting anything there
& robocopy (Join-Path $Root 'extension') (Join-Path $Dest 'extension') /E /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { Say "Copying the extension failed (robocopy exit $LASTEXITCODE)." 'Red'; exit 1 }
& $Python (Join-Path $Root 'firefox\make_firefox.py') (Join-Path $Root 'extension') (Join-Path $Dest 'extension-firefox') | Out-Host
if ($LASTEXITCODE -ne 0) { Say "Making the Firefox copy of the extension failed." 'Red'; exit 1 }

$bat = Join-Path $Dest 'grab_host.bat'
if ($Python -match '[^\x00-\x7F]') {
    Say "Note: the Python path has non-English characters; if the self-test fails, install Python to a plain path like C:\Python313." 'Yellow'
}
$batText = "@echo off`r`n""$Python"" ""%~dp0grab_host.py"" %*`r`n"
[IO.File]::WriteAllText($bat, $batText, [Text.Encoding]::Default)

$manifestPath = Join-Path $Dest "$HostName.json"
$manifest = [ordered]@{
    name            = $HostName
    description     = 'Grab download helper'
    path            = $bat
    type            = 'stdio'
    allowed_origins = @("chrome-extension://$ExtId/")
}
[IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json), $Utf8)

# Firefox's format names the add-on instead of a chrome-extension:// origin
$firefoxManifestPath = Join-Path $Dest "$HostName.firefox.json"
$firefoxManifest = [ordered]@{
    name               = $HostName
    description        = 'Grab download helper'
    path               = $bat
    type               = 'stdio'
    allowed_extensions = @($GeckoId)
}
[IO.File]::WriteAllText($firefoxManifestPath, ($firefoxManifest | ConvertTo-Json), $Utf8)
Say "  helper:    $bat"
Say "  manifests: $manifestPath"
Say "             $firefoxManifestPath"

# ---------- 3. registry ----------

# Registering a browser that isn't installed is harmless: nothing reads the key.
Say "`n== Browser registration (HKCU)" 'Cyan'
$keys = @(
    @{ Name = 'Chrome, Opera, Vivaldi'; Key = "HKCU:\Software\Google\Chrome\NativeMessagingHosts\$HostName"; File = $manifestPath },
    @{ Name = 'Edge';     Key = "HKCU:\Software\Microsoft\Edge\NativeMessagingHosts\$HostName";                File = $manifestPath },
    @{ Name = 'Brave';    Key = "HKCU:\Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\$HostName";   File = $manifestPath },
    @{ Name = 'Chromium'; Key = "HKCU:\Software\Chromium\NativeMessagingHosts\$HostName";                      File = $manifestPath },
    @{ Name = 'Firefox';  Key = "HKCU:\Software\Mozilla\NativeMessagingHosts\$HostName";                       File = $firefoxManifestPath }
)
foreach ($k in $keys) {
    if (Test-Path $k.Key) {
        $old = (Get-Item $k.Key).GetValue('')
        if ($old -and $old -ne $k.File) { Say "  $($k.Name): replacing previous value: $old" 'Yellow' }
    } else {
        New-Item -Path $k.Key -Force | Out-Null
    }
    Set-ItemProperty -Path $k.Key -Name '(default)' -Value $k.File
    Say "  $($k.Name): $($k.Key)"
}

# ---------- 4. self-test ----------

Say "`n== Self-test" 'Cyan'
& $Python (Join-Path $Dest 'selftest.py') $bat | Out-Host
$testOk = ($LASTEXITCODE -eq 0)

Say ''
if ($failed.Count -gt 0) { Say ("winget couldn't install: " + ($failed -join ', ') + ". Try: winget install --id <name>") 'Yellow' }
if ($testOk) { Say 'Helper is working.' 'Green' } else { Say 'Self-test failed - see above. Send a screenshot of this window.' 'Red' }
Say @"

Last step, in your browser:
  Chrome, Edge, Brave, Opera, Vivaldi:
    1. Open the extensions page (chrome://extensions, edge://extensions, ...)
       and turn on "Developer mode".
    2. Click "Load unpacked" and choose:
         $Dest\extension
    3. The ID should read $ExtId.
  Firefox: load $Dest\extension-firefox (see "Firefox" in docs\install.md).
  If the browser was open while this ran, restart it once so it sees the new tools.
"@ 'White'
