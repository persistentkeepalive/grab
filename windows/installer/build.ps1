<#
Build Grab-Setup-<version>.exe: one installer with everything Grab needs.

  powershell -ExecutionPolicy Bypass -File windows\installer\build.ps1

Needs Inno Setup 6 (winget install JRSoftware.InnoSetup) and internet access.
Downloads Python (embeddable), yt-dlp, aria2, ffmpeg and deno from their
official releases, checks each against a published or pinned SHA-256, and
packs them with the helper and the extension. Output: dist\.

Downloads are cached in windows\installer\build\downloads; delete that folder
to fetch fresh copies (ffmpeg is always the newest build).
#>
param([switch]$NoCompile)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2
$ProgressPreference = 'SilentlyContinue'

$Here  = $PSScriptRoot
$Root  = Split-Path -Parent (Split-Path -Parent $Here)
$Work  = Join-Path $Here 'build'
$Cache = Join-Path $Work 'downloads'
$Stage = Join-Path $Work 'stage'
$Dist  = Join-Path $Root 'dist'

# ---------- what goes in ----------
# Python's embeddable zip and aria2 have no published checksum file: their
# hashes are pinned here (aria2's matches winget's manifest for aria2.aria2).
# The others are checked against the checksum their release publishes.
$PythonVersion = '3.13.16'
$PythonSha256  = '97dae5274cc54867065e8d5a3226e48c35017ed332a0fdb0e27d5b5821961297'
$Aria2Version  = '1.37.0'
$Aria2Sha256   = '67d015301eef0b612191212d564c5bb0a14b5b9c4796b76454276a4d28d9b288'
$YtDlpVersion  = '2026.08.19'    # the installed copy updates itself daily
$DenoVersion   = 'v2.9.7'
# ffmpeg: the newest yt-dlp/FFmpeg-Builds build; dated builds are deleted after a while

$Version = (Get-Content (Join-Path $Root 'extension\manifest.json') -Raw | ConvertFrom-Json).version

function Say($text, $color = 'Gray') { Write-Host $text -ForegroundColor $color }

function Get-Download($url, $name) {
    $path = Join-Path $Cache $name
    if (-not (Test-Path $path)) {
        Say "  download $url"
        # curl.exe falls back to IPv4 on its own where IPv6 doesn't connect
        & curl.exe -fsSL --retry 3 -o "$path.part" $url
        if ($LASTEXITCODE -ne 0) { throw "download failed: $url" }
        Move-Item "$path.part" $path -Force
    }
    return $path
}

function Get-Text($url) {
    $text = & curl.exe -fsSL --retry 3 $url
    if ($LASTEXITCODE -ne 0) { throw "download failed: $url" }
    return ($text -join "`n")
}

function Assert-Hash($path, $expected) {
    $actual = (Get-FileHash $path -Algorithm SHA256).Hash.ToLower()
    if ($actual -ne $expected.ToLower()) {
        Remove-Item $path -Force
        throw "checksum mismatch for $(Split-Path -Leaf $path)`n  expected $expected`n  got      $actual"
    }
    Say "  ok  $(Split-Path -Leaf $path)"
}

function Expand-To($zip, $dest) {
    $tmp = Join-Path $Work ('x-' + [IO.Path]::GetFileNameWithoutExtension($zip))
    if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
    Expand-Archive $zip $tmp
    if ($dest) { Copy-Item "$tmp\*" $dest -Recurse -Force }
    return $tmp
}

New-Item -ItemType Directory -Force -Path $Cache, $Dist | Out-Null
if (Test-Path $Stage) { Remove-Item $Stage -Recurse -Force }
$bin  = Join-Path $Stage 'bin'
$lic  = Join-Path $Stage 'licenses'
New-Item -ItemType Directory -Force -Path $bin, $lic, (Join-Path $Stage 'python') | Out-Null

# ---------- 1. download and check ----------

Say "`n== Downloads (Grab $Version)" 'Cyan'

$py = Get-Download "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip" "python-$PythonVersion-embed-amd64.zip"
Assert-Hash $py $PythonSha256

$aria = Get-Download "https://github.com/aria2/aria2/releases/download/release-$Aria2Version/aria2-$Aria2Version-win-64bit-build1.zip" "aria2-$Aria2Version-win-64bit-build1.zip"
Assert-Hash $aria $Aria2Sha256

$ytBase = "https://github.com/yt-dlp/yt-dlp/releases/download/$YtDlpVersion"
$yt = Get-Download "$ytBase/yt-dlp.exe" "yt-dlp-$YtDlpVersion.exe"
$ytSum = ((Get-Text "$ytBase/SHA2-256SUMS") -split "`n" | Where-Object { $_ -match '\syt-dlp\.exe$' }) -split '\s+' | Select-Object -First 1
Assert-Hash $yt $ytSum

$denoBase = "https://github.com/denoland/deno/releases/download/$DenoVersion"
$deno = Get-Download "$denoBase/deno-x86_64-pc-windows-msvc.zip" "deno-$DenoVersion-x86_64-pc-windows-msvc.zip"
$denoSum = [regex]::Match((Get-Text "$denoBase/deno-x86_64-pc-windows-msvc.zip.sha256sum"), '[0-9A-Fa-f]{64}').Value
Assert-Hash $deno $denoSum

$ffBase = 'https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest'
$ffSum = ((Get-Text "$ffBase/checksums.sha256") -split "`n" | Where-Object { $_ -match 'master-latest-win64-gpl\.zip$' }) -split '\s+' | Select-Object -First 1
$ffName = "ffmpeg-$($ffSum.Substring(0, 12))-win64-gpl.zip"   # a new build gets a new cache name
$ff = Get-Download "$ffBase/ffmpeg-master-latest-win64-gpl.zip" $ffName
Assert-Hash $ff $ffSum

# ---------- 2. lay out the install folder ----------

Say "`n== Stage -> $Stage" 'Cyan'

$pyDir = Join-Path $Stage 'python'
Expand-To $py $pyDir | Out-Null
Copy-Item (Join-Path $pyDir 'LICENSE.txt') (Join-Path $lic 'Python-LICENSE.txt')
$Python = Join-Path $pyDir 'python.exe'

$x = Expand-To $aria $null
Copy-Item (Get-ChildItem $x -Recurse -Filter aria2c.exe).FullName $bin
Copy-Item (Get-ChildItem $x -Recurse -Filter COPYING).FullName (Join-Path $lic 'aria2-COPYING.txt')

Copy-Item $yt (Join-Path $bin 'yt-dlp.exe')

$x = Expand-To $deno $null
Copy-Item (Join-Path $x 'deno.exe') $bin

$x = Expand-To $ff $null
foreach ($exe in 'ffmpeg.exe', 'ffprobe.exe') { Copy-Item (Get-ChildItem $x -Recurse -Filter $exe).FullName $bin }
Copy-Item (Get-ChildItem $x -Recurse -Filter LICENSE.txt | Select-Object -First 1).FullName (Join-Path $lic 'ffmpeg-LICENSE.txt')

# license texts the zips don't carry
(Get-Text "https://raw.githubusercontent.com/denoland/deno/$DenoVersion/LICENSE.md") | Set-Content (Join-Path $lic 'deno-LICENSE.txt') -Encoding UTF8
(Get-Text "https://raw.githubusercontent.com/yt-dlp/yt-dlp/$YtDlpVersion/LICENSE") | Set-Content (Join-Path $lic 'yt-dlp-LICENSE.txt') -Encoding UTF8
Copy-Item (Join-Path $Here 'THIRD-PARTY.txt') $lic

Copy-Item (Join-Path $Root 'host\grab_host.py'), (Join-Path $Root 'host\selftest.py'), (Join-Path $Here 'register.py'), (Join-Path $Here 'grab_host.bat') $Stage
Copy-Item (Join-Path $Root 'WINDOWS-SETUP.md') $Stage
Copy-Item (Join-Path $Root 'extension') (Join-Path $Stage 'extension') -Recurse
& $Python -I (Join-Path $Root 'firefox\make_firefox.py') (Join-Path $Root 'extension') (Join-Path $Stage 'extension-firefox') | Out-Host
if ($LASTEXITCODE -ne 0) { throw 'making the Firefox copy failed' }

# installer icon: an .ico can hold the PNGs as they are
$ico = Join-Path $Work 'grab.ico'
# (a file, not -c: PowerShell 5.1 drops the double quotes inside arguments)
$icoScript = Join-Path $Work 'make_ico.py'
Set-Content $icoScript -Encoding ASCII -Value @'
import struct, sys
from pathlib import Path
pngs = [Path(sys.argv[1]) / f"icon-{n}.png" for n in (16, 32, 48, 128)]
data = [p.read_bytes() for p in pngs]
out = struct.pack("<HHH", 0, 1, len(data))
offset = 6 + 16 * len(data)
for n, d in zip((16, 32, 48, 128), data):
    out += struct.pack("<BBBBHHII", n, n, 0, 0, 1, 32, len(d), offset)
    offset += len(d)
Path(sys.argv[2]).write_bytes(out + b"".join(data))
'@
& $Python -I $icoScript (Join-Path $Root 'extension\icons') $ico
if ($LASTEXITCODE -ne 0) { throw 'making the icon failed' }

# ---------- 3. check the staged helper works ----------

Say "`n== Self-test of the staged helper" 'Cyan'
& $Python -I (Join-Path $Stage 'selftest.py') (Join-Path $Stage 'grab_host.bat') | Out-Host
if ($LASTEXITCODE -ne 0) { throw 'self-test failed' }

# ---------- 4. compile ----------

if ($NoCompile) { Say "`nStaged only (-NoCompile)." 'Yellow'; exit 0 }
$iscc = @(
    (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'),
    (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
    (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe')
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw 'Inno Setup 6 not found: winget install JRSoftware.InnoSetup' }

Say "`n== Compile" 'Cyan'
& $iscc /Q "/DAppVersion=$Version" "/DStage=$Stage" "/DOutDir=$Dist" "/DIcon=$ico" (Join-Path $Here 'grab.iss')
if ($LASTEXITCODE -ne 0) { throw "ISCC failed ($LASTEXITCODE)" }
$exe = Join-Path $Dist "Grab-Setup-$Version.exe"
Say ("`nBuilt $exe ({0:N0} MB)" -f ((Get-Item $exe).Length / 1MB)) 'Green'
Say "SHA-256: $((Get-FileHash $exe -Algorithm SHA256).Hash.ToLower())"
