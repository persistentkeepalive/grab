#!/usr/bin/env python3
"""Talk to an installed Grab helper the way Chrome does and print its answer.

    python selftest.py <path to grab_host.bat | grab_host.py>

Exit code 0 when the helper answered and found yt-dlp, aria2 and ffmpeg.
"""
import json
import struct
import subprocess
import sys

EXT_ID = "jhjfefgonnnilmhedbifpgogjdeceebj"  # fixed by the "key" in extension/manifest.json
ORIGIN = f"chrome-extension://{EXT_ID}/"


def main():
    if len(sys.argv) != 2:
        print(__doc__.strip())
        return 2
    target = sys.argv[1]
    if target.endswith(".py"):
        return check([sys.executable, target, ORIGIN])
    return check([target, ORIGIN])


def check(cmd):
    """Run the helper command line cmd, send it a ping, print what it says."""
    msg = json.dumps({"cmd": "ping"}).encode()
    try:
        p = subprocess.run(cmd, input=struct.pack("=I", len(msg)) + msg, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"FAIL: could not run the helper: {e}")
        return 1
    out = p.stdout
    if len(out) < 4 or len(out) != 4 + struct.unpack("=I", out[:4])[0]:
        print("FAIL: the helper didn't answer in Chrome's format.")
        print("stdout:", out[:300])
        print("stderr:", p.stderr.decode(errors="replace")[:600])
        return 1
    reply = json.loads(out[4:])
    missing = [name for key, name in (("ytdlp", "yt-dlp"), ("aria2", "aria2"), ("ffmpeg", "ffmpeg")) if not reply.get(key)]
    print(f"helper {reply.get('version', '(no version)')} OK ({reply.get('platform')}), saving to {reply.get('outDir')}")
    if missing:
        print("missing tools: " + ", ".join(missing))
        return 1
    print("yt-dlp, aria2 and ffmpeg found")
    return 0


if __name__ == "__main__":
    sys.exit(main())
