<#
Build Grab-Setup-<version>.exe: one installer with everything Grab needs.

  powershell -ExecutionPolicy Bypass -File windows\installer\build.ps1

Needs Inno Setup 6 (winget install JRSoftware.InnoSetup) and internet access.
Downloads Python (embeddable), yt-dlp, aria2, ffmpeg and deno from their
official releases, checks each against a published or pinned SHA-256, and
packs them with the helper and the extension. Output: dist\.

Downloads are cached in windows\installer\build\downloads; every version is
pinned, so a cached copy is the same file a fresh download would be.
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
# ffmpeg's is the one gyan.dev publishes for that release. yt-dlp and deno are
# checked against the checksum their release publishes.
$PythonVersion = '3.13.16'
$PythonSha256  = '97dae5274cc54867065e8d5a3226e48c35017ed332a0fdb0e27d5b5821961297'
$Aria2Version  = '1.37.0'
$Aria2Sha256   = '67d015301eef0b612191212d564c5bb0a14b5b9c4796b76454276a4d28d9b288'
$FfmpegVersion = '9.0.2'         # gyan.dev release build, kept on GitHub for good
$FfmpegSha256  = '60f467265b1e312373dbcd92200c2618a74850f98d3d078e94296bb3fa2047ba'
$YtDlpVersion  = '2026.08.19'    # the installed copy updates itself daily
$DenoVersion   = 'v2.9.7'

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
    if (-not $expected) { throw "no published checksum found for $(Split-Path -Leaf $path)" }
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

$ffName = "ffmpeg-$FfmpegVersion-essentials_build.zip"
$ff = Get-Download "https://github.com/GyanD/codexffmpeg/releases/download/$FfmpegVersion/$ffName" $ffName
Assert-Hash $ff $FfmpegSha256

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
Copy-Item (Get-ChildItem $x -Recurse -Filter LICENSE | Select-Object -First 1).FullName (Join-Path $lic 'ffmpeg-LICENSE.txt')

# license texts the zips don't carry
(Get-Text "https://raw.githubusercontent.com/denoland/deno/$DenoVersion/LICENSE.md") | Set-Content (Join-Path $lic 'deno-LICENSE.txt') -Encoding UTF8
(Get-Text "https://raw.githubusercontent.com/yt-dlp/yt-dlp/$YtDlpVersion/LICENSE") | Set-Content (Join-Path $lic 'yt-dlp-LICENSE.txt') -Encoding UTF8
Copy-Item (Join-Path $Here 'THIRD-PARTY.txt') $lic
Copy-Item (Join-Path $Root 'LICENSE') (Join-Path $lic 'Grab-LICENSE.txt')

Copy-Item (Join-Path $Root 'host\grab_host.py'), (Join-Path $Root 'host\selftest.py'), (Join-Path $Here 'register.py'), (Join-Path $Here 'grab_host.bat') $Stage
# installed as WINDOWS-SETUP.md: the Start menu's activation guide
Copy-Item (Join-Path $Root 'docs\windows-setup.md') (Join-Path $Stage 'WINDOWS-SETUP.md')
Copy-Item (Join-Path $Root 'extension') (Join-Path $Stage 'extension') -Recurse
& $Python -I (Join-Path $Root 'firefox\make_firefox.py') (Join-Path $Root 'extension') (Join-Path $Stage 'extension-firefox') | Out-Host
if ($LASTEXITCODE -ne 0) { throw 'making the Firefox copy failed' }

$ico = Join-Path $Root 'windows\grab.ico'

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
