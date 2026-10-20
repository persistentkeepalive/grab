<#
Remove Grab's helper from Windows for the current user.

Shows everything it would remove and asks before touching anything.
Never touches your downloads (Downloads\Grabbed) or the tools winget
installed (it prints the commands for those instead).
#>
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2

$HostName = 'local.grab'
$Dest = Join-Path $env:LOCALAPPDATA 'Grab'
$keys = @(
    "HKCU:\Software\Google\Chrome\NativeMessagingHosts\$HostName",
    "HKCU:\Software\Microsoft\Edge\NativeMessagingHosts\$HostName",
    "HKCU:\Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\$HostName",
    "HKCU:\Software\Chromium\NativeMessagingHosts\$HostName",
    "HKCU:\Software\Mozilla\NativeMessagingHosts\$HostName"
) | Where-Object { Test-Path $_ }

Write-Host "`nThis will remove:" -ForegroundColor Cyan
foreach ($k in $keys) { Write-Host "  registry key  $k" }
if (Test-Path $Dest) {
    Write-Host "  folder        $Dest"
    Write-Host "                (helper, the extension copy Chrome loads, and the download list)"
}
if (-not $keys -and -not (Test-Path $Dest)) {
    Write-Host '  nothing - Grab is not installed.'
    exit 0
}
Write-Host "`nIt will NOT remove your downloaded files or the winget tools."
Write-Host "First remove the extension in chrome://extensions, then come back here."
$answer = Read-Host "`nType YES to remove the items above"
if ($answer -cne 'YES') { Write-Host 'Nothing removed.'; exit 0 }

foreach ($k in $keys) { Remove-Item -Path $k -Recurse; Write-Host "removed $k" }
if (Test-Path $Dest) { Remove-Item -Path $Dest -Recurse -Force; Write-Host "removed $Dest" }

Write-Host @"

Done. To also remove the tools (only if nothing else uses them):
  winget uninstall yt-dlp.yt-dlp
  winget uninstall aria2.aria2
  winget uninstall Gyan.FFmpeg
  winget uninstall DenoLand.Deno
  winget uninstall Python.Python.3.13
"@
