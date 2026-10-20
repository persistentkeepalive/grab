"""The Windows setup's last step: grab_host.exe --setup [--no-tools] [--no-pause]

Grab-Setup.exe copies the files and writes the registry keys, then runs this
in a console window so its progress shows:

  1. writes the native messaging manifests next to the helper folder, pointing
     at this exe (Chrome-family and Firefox formats);
  2. unless --no-tools, installs yt-dlp, aria2, ffmpeg and deno with winget
     when they aren't found;
  3. runs the self-test, which talks to the helper the way the browser does.

--no-pause is for silent installs: don't wait for Enter after a failure.
Exit code 0 when the helper answered and found its tools.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

import selftest

HOST_NAME = "local.grab"
GECKO_ID = "grab@local.grab"  # browser_specific_settings in the Firefox copy
# command -> winget package; deno is only needed for YouTube
TOOLS = [("yt-dlp", "yt-dlp.yt-dlp"), ("aria2c", "aria2.aria2"),
         ("ffmpeg", "Gyan.FFmpeg"), ("deno", "DenoLand.Deno")]
# winget exit codes that mean "nothing to do": already installed, no upgrade
WINGET_OK = {0, 0x8A15002B, 0x8A150061}


def helper_command(host):
    """How the browser starts the helper: the exe itself, or python + script."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, str(Path(host.__file__).resolve())]


def write_manifests(app_dir, exe):
    common = {"name": HOST_NAME, "description": "Grab download helper", "path": str(exe), "type": "stdio"}
    files = {
        "local.grab.json": {**common, "allowed_origins": [f"chrome-extension://{selftest.EXT_ID}/"]},
        "local.grab.firefox.json": {**common, "allowed_extensions": [GECKO_ID]},
    }
    for name, manifest in files.items():
        # ensure_ascii: a non-ASCII user folder becomes \\u escapes, which
        # every browser reads, so the file's encoding can't go wrong
        (app_dir / name).write_text(json.dumps(manifest, indent=2, ensure_ascii=True) + "\n", encoding="ascii")
        print(f"  {app_dir / name}")


def install_tools(host):
    try:
        subprocess.run(["winget", "--version"], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        print("  winget is missing. Install 'App Installer' from the Microsoft Store,")
        print("  then run Grab-Setup again.")
        return
    for cmd, package in TOOLS:
        if host.which(cmd):
            print(f"  {cmd}: already installed")
            continue
        print(f"  {cmd}: winget install {package}")
        rc = subprocess.run(["winget", "install", "--id", package, "-e", "--silent",
                             "--accept-package-agreements", "--accept-source-agreements"]).returncode
        if (rc & 0xFFFFFFFF) not in WINGET_OK:
            print(f"  winget reported exit code {rc & 0xFFFFFFFF:#x} for {package}")


def main(args, host):
    unknown = [a for a in args if a not in ("--no-tools", "--no-pause")]
    if unknown:
        print(__doc__.strip())
        return 2
    # a user folder with non-ASCII letters mustn't crash the printing
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    exe = Path(sys.executable).resolve()
    # the setup puts the exe in <app>\\helper\\ and the manifests in <app>
    app_dir = exe.parent.parent if getattr(sys, "frozen", False) else Path(host.__file__).resolve().parent

    print("== Browser registration files")
    write_manifests(app_dir, exe if getattr(sys, "frozen", False) else Path(host.__file__).resolve())
    if "--no-tools" not in args:
        print("\n== Download tools")
        install_tools(host)
    print("\n== Self-test")
    rc = selftest.check(helper_command(host) + [selftest.ORIGIN])
    if rc == 0:
        print("\nHelper is working.")
        print("\nLast step: in Chrome (or Edge, Brave...) open chrome://extensions, turn on")
        print('Developer mode, click "Load unpacked" and choose:')
        print(f"    {app_dir / 'extension'}")
        print("Firefox: see the Firefox section of INSTALL.md.")
    else:
        print("\nSomething is missing; see above. If the browser was open, restart it and")
        print("run Grab-Setup again. Still failing? Send a screenshot of this window.")
    if "--no-pause" not in args:
        if rc == 0:
            time.sleep(4)
        else:
            input("\nPress Enter to close this window.")
    return rc
