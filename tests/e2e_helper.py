#!/usr/bin/env python3
"""End-to-end test of an installed Grab helper, talking to it the way the
browser does. Runs real downloads from a local test server.

    python tests/e2e_helper.py                          # Windows: the installed grab_host.bat
    python tests/e2e_helper.py python3 host/grab_host.py   # any helper command line

Needs aria2c, yt-dlp and ffmpeg where the helper can find them. Set
GRAB_OUT_DIR (and on Linux XDG_STATE_HOME) to keep the test's files apart;
it clears finished jobs from the helper's list when done. With
GRAB_TEST_SETUP set to a Grab-Setup.exe, it also re-installs Grab silently
while a download runs, then checks that Retry finishes that download.
"""
import hashlib
import http.server
import json
import os
import random
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

ORIGIN = "chrome-extension://jhjfefgonnnilmhedbifpgogjdeceebj/"
BIG = random.Random(1).randbytes(40 * 1024 * 1024)
SMALL = random.Random(2).randbytes(2 * 1024 * 1024)
FILES = {"/big.bin": BIG, "/small.bin": SMALL, "/clip.mp4": SMALL, "/slow.bin": BIG}
cookies_seen = []


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        body = FILES.get(self.path)
        if body is None:
            self.send_error(404)
            return
        cookies_seen.append((self.path, self.headers.get("Cookie")))
        start, end = 0, len(body) - 1
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start = int(a or 0)
            end = int(b) if b else end
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(body)}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", "video/mp4" if self.path.endswith(".mp4") else "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            # ~320 KB/s per connection, so a pause lands mid-download; slow.bin
            # ~32 KB/s, so a re-install surely starts before it's done
            delay = 0.5 if self.path == "/slow.bin" else 0.05
            for i in range(start, end + 1, 16384):
                self.wfile.write(body[i:min(i + 16384, end + 1)])
                time.sleep(delay)
        except OSError:
            pass

    def log_message(self, *a):
        pass


class Server(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # pause and cancel drop aria2's connections mid-transfer; expected
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


def helper_cmd():
    if len(sys.argv) > 1:
        return sys.argv[1:]
    return [str(Path(os.environ["LOCALAPPDATA"]) / "Grab" / "grab_host.bat")]


def nm(msg):
    data = json.dumps(msg).encode()
    p = subprocess.run(helper_cmd() + [ORIGIN], input=struct.pack("=I", len(data)) + data,
                       capture_output=True, timeout=30)
    out = p.stdout
    assert len(out) >= 4, f"no answer: {p.stderr.decode(errors='replace')[:500]}"
    return json.loads(out[4:4 + struct.unpack("=I", out[:4])[0]])


def job(jid):
    return next(j for j in nm({"cmd": "list"})["jobs"] if j["id"] == jid)


def wait(jid, statuses, timeout=90, cond=None):
    end = time.time() + timeout
    while time.time() < end:
        j = job(jid)
        if j["status"] in statuses and (cond is None or cond(j)):
            return j
        time.sleep(0.5)
    raise AssertionError(f"job {jid} stuck at {j['status']} (wanted {statuses}): {j.get('error')}")


failures = 0


def check(cond, what):
    global failures
    print(("PASS " if cond else "FAIL ") + what, flush=True)
    failures += not cond


def same_file(path, body):
    p = Path(path)
    return p.is_file() and hashlib.sha256(p.read_bytes()).digest() == hashlib.sha256(body).digest()


def main():
    srv = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"

    ping = nm({"cmd": "ping"})
    check(ping.get("ok") and ping.get("ytdlp") and ping.get("aria2") and ping.get("ffmpeg"), f"ping finds the tools: {ping}")

    # 1. fast link download with the browser's cookies handed over
    jar = [{"domain": "127.0.0.1", "hostOnly": True, "path": "/", "secure": False, "expires": 0,
            "name": "SESS", "value": "from-the-browser"}]
    r = nm({"cmd": "start", "kind": "file", "url": base + "/small.bin", "page": base + "/",
            "cookies": "this", "cookieJar": jar})
    check(r.get("ok"), f"start file job: {r}")
    j = wait(r["id"], {"done", "error"})
    check(j["status"] == "done" and same_file(j["file"], SMALL), f"file job done, content intact ({j.get('error')})")
    check(any(p == "/small.bin" and c and "SESS=from-the-browser" in c for p, c in cookies_seen), "cookie reached the site")

    # 2. pause, then resume to a complete, intact file
    r = nm({"cmd": "start", "kind": "file", "url": base + "/big.bin", "page": base + "/"})
    jid = r["id"]
    wait(jid, {"running"}, cond=lambda j: (j.get("percent") or 0) > 3)
    check(nm({"cmd": "pause", "id": jid}).get("ok"), "pause accepted")
    j = wait(jid, {"paused", "error", "done"}, timeout=20)
    check(j["status"] == "paused", f"job paused (status {j['status']})")
    time.sleep(2)
    check(job(jid)["status"] == "paused", "still paused 2 s later (worker really stopped)")
    check(nm({"cmd": "resume", "id": jid}).get("ok"), "resume accepted")
    j = wait(jid, {"done", "error"}, timeout=120)
    check(j["status"] == "done" and same_file(j["file"], BIG), f"resumed job done, 40 MB intact ({j.get('error')})")

    # 3. cancel
    r = nm({"cmd": "start", "kind": "file", "url": base + "/big.bin", "page": base + "/"})
    wait(r["id"], {"running"}, cond=lambda j: (j.get("percent") or 0) > 1)
    nm({"cmd": "cancel", "id": r["id"]})
    j = wait(r["id"], {"cancelled", "error", "done"}, timeout=20)
    check(j["status"] == "cancelled", f"job cancelled (status {j['status']})")

    # 4. a video through yt-dlp (direct file, generic extractor)
    r = nm({"cmd": "start", "kind": "video", "url": base + "/clip.mp4", "page": base + "/", "title": "clip"})
    j = wait(r["id"], {"done", "error"}, timeout=120)
    check(j["status"] == "done" and j.get("file") and same_file(j["file"], SMALL), f"yt-dlp job done ({j.get('error')})")

    # 5. a re-install (an update) while a download runs: setup has to close
    # the helper's programs, and Retry carries on from the partial file
    setup = os.environ.get("GRAB_TEST_SETUP")
    if setup:
        r = nm({"cmd": "start", "kind": "file", "url": base + "/slow.bin", "page": base + "/"})
        jid = r["id"]
        wait(jid, {"running"}, cond=lambda j: (j.get("percent") or 0) > 1)
        rc = subprocess.run([setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                             "/LOG=" + str(Path(setup).with_name("reinstall.log"))], timeout=600).returncode
        check(rc == 0, f"re-install during a download: exit code {rc}")
        # the closed worker shows as an error once the helper notices it's gone
        j = wait(jid, {"error", "paused", "cancelled", "done"}, timeout=90)
        check(j["status"] != "done", f"setup stopped the running download (status {j['status']})")
        check(nm({"cmd": "resume", "id": jid}).get("ok"), "retry accepted after the re-install")
        j = wait(jid, {"done", "error"}, timeout=600)
        check(j["status"] == "done" and same_file(j["file"], BIG), f"retried job done, 40 MB intact ({j.get('error')})")

    cleared = nm({"cmd": "clear"})
    check(cleared.get("ok"), f"clear: {cleared}")
    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
