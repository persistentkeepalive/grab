#!/usr/bin/env python3
"""End-to-end test of an installed Grab helper, talking to it the way the
browser does. Runs real downloads from a local test server.

    python tests/e2e_helper.py                          # Windows: the installed grab_host.bat
    python tests/e2e_helper.py python3 host/grab_host.py   # any helper command line

Needs aria2c, yt-dlp and ffmpeg where the helper can find them (the torrent
tests also run an aria2c as the seeder: GRAB_TEST_ARIA2, else the installed
Grab's bin\aria2c.exe, else aria2c on PATH). Set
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
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ORIGIN = "chrome-extension://jhjfefgonnnilmhedbifpgogjdeceebj/"
BIG = random.Random(1).randbytes(40 * 1024 * 1024)
SMALL = random.Random(2).randbytes(2 * 1024 * 1024)
FILES = {"/big.bin": BIG, "/small.bin": SMALL, "/clip.mp4": SMALL, "/slow.bin": BIG, "/guarded.mp4": SMALL,
         "/script.mp4": SMALL,
         # voice messages, as a chat serves them (the second without an extension)
         "/voice/a1b2.ogg": SMALL[:300000], "/voice/c3d4": SMALL[300000:600000]}
cookies_seen = []
# a fake GitHub "latest release" for the update test: {"json": bytes, "files": {name: bytes}}
RELEASE = {"json": b"{}", "files": {}}
# what a signed-stream host checks: refused (403) unless the request carries
# the player's own headers
PLAYER = {"Origin": "https://player.example", "Referer": "https://player.example/",
          "User-Agent": "GrabTestBrowser/1.0"}


# ---------- a tiny local swarm: tracker (in the test server) + one aria2 seeder ----------

def benc(x):
    if isinstance(x, int):
        return b"i%de" % x
    if isinstance(x, str):
        x = x.encode()
    if isinstance(x, bytes):
        return b"%d:%s" % (len(x), x)
    if isinstance(x, list):
        return b"l" + b"".join(map(benc, x)) + b"e"
    return b"d" + b"".join(benc(k) + benc(x[k]) for k in sorted(x)) + b"e"


PIECE = 256 * 1024
# one torrent per test, so no download meets a file another test left
TORRENT_DATA = {name: random.Random(10 + i).randbytes(size) for i, (name, size) in
                enumerate([("grab-t1.bin", 2_000_000), ("grab-t2.bin", 2_000_000), ("grab-t3.bin", 6_000_000)])}
swarm = {"seed_port": 0, "infohash": {}}


def make_torrent(name, data, announce):
    info = {"name": name, "piece length": PIECE, "length": len(data),
            "pieces": b"".join(hashlib.sha1(data[i:i + PIECE]).digest() for i in range(0, len(data), PIECE))}
    swarm["infohash"][name] = hashlib.sha1(benc(info)).hexdigest()
    return benc({"announce": announce, "info": info})


def seeder_aria2():
    for c in (os.environ.get("GRAB_TEST_ARIA2"),
              os.environ.get("LOCALAPPDATA") and str(Path(os.environ["LOCALAPPDATA"]) / "Grab" / "bin" / "aria2c.exe"),
              shutil.which("aria2c")):
        if c and Path(c).is_file():
            return c
    return None


def start_seeder(base, workdir):
    """aria2 seeding every test torrent from workdir, slowly enough to pause one."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    swarm["seed_port"] = s.getsockname()[1]
    s.close()
    files = []
    for name, data in TORRENT_DATA.items():
        (workdir / name).write_bytes(data)
        t = workdir / f"{name}.torrent"
        t.write_bytes(make_torrent(name, data, base + "/announce"))
        FILES[f"/{name}.torrent"] = t.read_bytes()
        files.append(str(t))
    return subprocess.Popen([seeder_aria2(), "-V", "--seed-ratio=0.0", "--dir", str(workdir),
                             f"--listen-port={swarm['seed_port']}", "--max-overall-upload-limit=1M", "--max-upload-limit=512K",
                             "--enable-dht=false", "--bt-enable-lpd=false", "--enable-peer-exchange=false",
                             "--console-log-level=warn", "--summary-interval=0", *files],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            # its own console: a re-install closes Grab's aria2c.exe with Ctrl-C
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        if self.path.startswith("/release/"):
            body = RELEASE["json"] if self.path == "/release/latest" else RELEASE["files"].get(self.path[len("/release/files/"):])
            if body is None:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/announce"):
            # every peer is told about the seeder only (compact peer list)
            peer = socket.inet_aton("127.0.0.1") + swarm["seed_port"].to_bytes(2, "big")
            body = benc({"interval": 30, "peers": peer})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        # a video served through a script: the .mp4/ address redirects to a
        # .php that sends video/mp4 (yt-dlp refuses the .php name)
        if self.path.startswith("/get_file/"):
            self.send_response(302)
            self.send_header("Location", "/remote_control.php?id=1")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path.startswith("/remote_control.php"):
            self.path = "/script.mp4"
        body = FILES.get(self.path)
        if body is None:
            self.send_error(404)
            return
        if self.path == "/guarded.mp4" and any(self.headers.get(k) != v for k, v in PLAYER.items()):
            self.send_error(403)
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
        ctype = {".mp4": "video/mp4", ".torrent": "application/x-bittorrent", ".ogg": "audio/ogg"}.get(
            Path(self.path).suffix, "audio/webm" if self.path.startswith("/voice/") else "application/octet-stream")
        self.send_header("Content-Type", ctype)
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


def kill_tree(p):
    if os.name == "nt":
        # grab_host.bat is cmd.exe running Python: end both, not just cmd.exe
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        p.kill()
    try:
        p.wait(10)
    except subprocess.TimeoutExpired:
        pass


def nm(msg, timeout=30, env=None):
    """One request to the helper, as the browser sends it. Its answer goes
    to files, not pipes: on Windows, subprocess.run() kills only cmd.exe on
    a timeout and then reads its pipes with no timeout at all, which waits
    for ever while the Python that cmd.exe started still holds them (seen
    once while the setup was replacing Grab's files)."""
    data = json.dumps(msg).encode()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        # its own (hidden) console on Windows, as when the browser starts it:
        # the setup closes Grab's programs by sending their console Ctrl-C,
        # which would otherwise reach this script too (KeyboardInterrupt
        # in the middle of the update test)
        p = subprocess.Popen(helper_cmd() + [ORIGIN], stdin=subprocess.PIPE, stdout=out, stderr=err,
                             env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            p.communicate(struct.pack("=I", len(data)) + data, timeout=timeout)
        except BaseException:  # the timeout, or Ctrl-C: never leave it running
            kill_tree(p)
            raise
        out.seek(0)
        err.seek(0)
        answer, problem = out.read(), err.read()
    assert len(answer) >= 4, f"no answer: {problem.decode(errors='replace')[:500]}"
    return json.loads(answer[4:4 + struct.unpack("=I", answer[:4])[0]])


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
    if not path:
        return False  # a job that ended without a file: a FAIL, not a crash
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
    first = j["file"]
    # the same video again: a second file next to the first, not the old one
    r = nm({"cmd": "start", "kind": "video", "url": base + "/clip.mp4", "page": base + "/", "title": "clip"})
    j = wait(r["id"], {"done", "error"}, timeout=120)
    check(j["status"] == "done" and Path(first).exists() and Path(j["file"]) != Path(first)
          and Path(j["file"]).name == Path(first).stem + " (2).mp4" and same_file(j["file"], SMALL),
          f"a second download gets its own name ({first} -> {j.get('file')}, {j.get('error')})")

    # 4b. a detected stream whose host checks the player's headers
    stream = {"cmd": "start", "kind": "video", "url": base + "/guarded.mp4", "page": "https://player.example/e/abc",
              "title": "guarded", "stream": True}
    r = nm({**stream, "headers": {**PLAYER, "Cookie": "not-passed", "X-Evil": "no"}})
    j = wait(r["id"], {"done", "error"}, timeout=120)
    check(j["status"] == "done" and same_file(j["file"], SMALL), f"stream with the player's headers downloads ({j.get('error')})")
    check(set(j.get("headers") or {}) == set(PLAYER), f"only Origin, Referer, User-Agent kept: {j.get('headers')}")
    r = nm(stream)
    j = wait(r["id"], {"done", "error"}, timeout=120)
    check(j["status"] == "error" and "403" in (j.get("error") or ""), f"same stream without them is refused ({j.get('error')})")
    # a value that would add a header line of its own is dropped, not sent
    r = nm({**stream, "headers": {**PLAYER, "Origin": "https://player.example\r\nX-Evil: 1"}})
    j = wait(r["id"], {"done", "error"}, timeout=120)
    check("Origin" not in (j.get("headers") or {}) and j["status"] == "error", f"header with a line break dropped ({j.get('headers')})")

    # 4a2. voice messages from a chat, downloaded as the popup's "On this tab"
    # list does it (a detected stream, named after the chat)
    for path, ext in (("/voice/a1b2.ogg", ".ogg"), ("/voice/c3d4", ".webm")):
        r = nm({"cmd": "start", "kind": "video", "url": base + path, "page": base + "/c/42", "title": "Chat with Sam",
                "quality": "best", "stream": True, "headers": {"Referer": base + "/", "User-Agent": "TestBrowser/1.0"}})
        j = wait(r["id"], {"done", "error"}, timeout=120)
        f = Path(j.get("file") or "")
        check(j["status"] == "done" and f.name.startswith("Chat with Sam") and f.suffix == ext and same_file(f, FILES[path]),
              f"voice message {path} saved as {f.name or '(nothing)'} ({j.get('error')})")

    # 4b2. a download folder chosen in Settings (without GRAB_OUT_DIR, which
    # would win over it)
    chosen = Path(tempfile.mkdtemp(prefix="grab-chosen-"))
    plain = {k: v for k, v in os.environ.items() if k != "GRAB_OUT_DIR"}
    check(nm({"cmd": "set_out_dir", "path": str(chosen)}, env=plain).get("ok"), "a download folder can be chosen")
    ping = nm({"cmd": "ping"}, env=plain)
    check(ping.get("outDirSource") == "custom" and Path(ping.get("outDir", "")) == chosen, f"the helper uses it: {ping.get('outDir')}")
    r = nm({"cmd": "start", "kind": "file", "url": base + "/small.bin", "page": base + "/", "out": "chosen-name.bin"}, env=plain)
    j = wait(r["id"], {"done", "error"})
    check(j["status"] == "done" and Path(j.get("file") or "").parent == chosen and Path(j["file"]).name == "chosen-name.bin"
          and same_file(j["file"], SMALL), f"the download lands there, under its chosen name ({j.get('file')})")
    check(not nm({"cmd": "set_out_dir", "path": str(chosen / "missing")}, env=plain).get("ok"), "a folder that doesn't exist is refused")
    check(nm({"cmd": "set_out_dir", "path": None}, env=plain).get("ok")
          and nm({"cmd": "ping"}, env=plain).get("outDirSource") == "default", "back to the default folder")
    shutil.rmtree(chosen, ignore_errors=True)

    # 4c. a video a site serves through a script: yt-dlp refuses the .php
    # name, the server says video/mp4, so Grab downloads it directly
    r = nm({"cmd": "start", "kind": "video", "url": base + "/get_file/1/abc/123.mp4/?br=1",
            "page": base + "/videos/1/", "title": "A nice video"})
    j = wait(r["id"], {"done", "error"}, timeout=120)
    check(j["status"] == "done" and same_file(j.get("file"), SMALL) and Path(j["file"]).name == "A nice video.mp4",
          f"script-served video downloaded directly as .mp4 ({j.get('file')}, {j.get('error')})")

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

    # 6. torrents, from the local swarm
    if seeder_aria2():
        seed_dir = Path(tempfile.mkdtemp(prefix="grab-seed-"))
        seeder = start_seeder(base, seed_dir)
        try:
            torrents(base)
        finally:
            seeder.kill()
            seeder.wait()
            shutil.rmtree(seed_dir, ignore_errors=True)
    else:
        check(False, "no aria2c found to seed the torrent tests")

    # 7. Grab updating itself from a (fake) newer release
    update(base)

    cleared = nm({"cmd": "clear"})
    check(cleared.get("ok"), f"clear: {cleared}")
    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


def publish(base, name, data, sums=None):
    RELEASE["files"] = {name: data, "SHA256SUMS": sums if sums is not None
                        else f"{hashlib.sha256(data).hexdigest()}  {name}\n".encode()}
    RELEASE["json"] = json.dumps({
        "tag_name": "v99.0.0", "html_url": "https://github.com/persistentkeepalive/grab/releases/tag/v99.0.0",
        "assets": [{"name": n, "browser_download_url": f"{base}/release/files/{n}"} for n in RELEASE["files"]],
    }).encode()


def wait_update(states, timeout):
    end = time.time() + timeout
    st = {}
    while time.time() < end:
        try:
            st = nm({"cmd": "update_status"}).get("status") or {}
        except (AssertionError, OSError, ValueError, subprocess.TimeoutExpired):
            # the setup closes Grab's programs while it replaces them: a
            # status call can be cut off then
            st = {}
        if st.get("state") in states:
            return st
        time.sleep(1)
    return st


def update(base):
    """The package this install updates from is the one CI just built (the
    Grab-Setup, or the Linux tarball), published as release 99.0.0."""
    if os.name == "nt" and os.environ.get("GRAB_TEST_SETUP"):
        name, data = "Grab-Setup-99.0.0.exe", Path(os.environ["GRAB_TEST_SETUP"]).read_bytes()
    elif os.environ.get("GRAB_TEST_TARBALL"):
        name, data = "grab-99.0.0-linux.tar.gz", Path(os.environ["GRAB_TEST_TARBALL"]).read_bytes()
    else:
        print("SKIP update test (set GRAB_TEST_SETUP or GRAB_TEST_TARBALL)")
        return
    os.environ["GRAB_UPDATE_API"] = base + "/release/latest"  # the helper (and its workers) ask the fake

    # a package that doesn't match its checksum is never installed
    publish(base, name, data, sums=f"{'0' * 64}  {name}\n".encode())
    r = nm({"cmd": "update_check", "force": True})
    check(r.get("newer") and r.get("auto") and r.get("latest") == "99.0.0", f"update found: {r}")
    r = nm({"cmd": "update_install"})
    check(r.get("ok"), f"update started: {r}")
    st = wait_update({"error", "done"}, 300)
    check(st.get("state") == "error" and "checksum" in (st.get("error") or ""), f"bad checksum refused: {st}")

    # the real thing
    publish(base, name, data)
    nm({"cmd": "update_check", "force": True})
    r = nm({"cmd": "update_install"})
    check(r.get("ok"), f"update started again: {r}")
    st = wait_update({"error", "done"}, 600)
    check(st.get("state") == "done", f"update installed: {st}")
    ping = nm({"cmd": "ping"})
    check(ping.get("ok") and ping.get("ytdlp") and ping.get("aria2"), f"helper works after the update: {ping}")


def torrents(base):
    t1, t2, t3 = TORRENT_DATA
    time.sleep(1)  # the seeder checks its files first

    # a .torrent link downloaded as a plain file is saved, not followed into the swarm
    r = nm({"cmd": "start", "kind": "file", "url": f"{base}/{t1}.torrent", "page": base + "/"})
    j = wait(r["id"], {"done", "error"})
    check(j["status"] == "done" and same_file(j["file"], FILES[f"/{t1}.torrent"]),
          f"plain link to a .torrent saves the .torrent itself ({j.get('file')}, {j.get('error')})")

    # a .torrent link as a torrent
    r = nm({"cmd": "start", "kind": "torrent", "url": f"{base}/{t1}.torrent", "page": base + "/"})
    check(r.get("ok"), f"start torrent from a .torrent link: {r}")
    j = wait(r["id"], {"done", "error"}, timeout=180)
    check(j["status"] == "done" and same_file(j["file"], TORRENT_DATA[t1]), f"torrent done, content intact ({j.get('error')})")
    check(j.get("percent") == 100.0, f"torrent shows 100% ({j.get('percent')})")

    # the same torrent again: the file is already there, and aria2 won't overwrite it
    r = nm({"cmd": "start", "kind": "torrent", "url": f"{base}/{t1}.torrent"})
    j = wait(r["id"], {"done", "error"}, timeout=60)
    check(j["status"] == "error" and "already in" in (j.get("error") or ""), f"name clash explained ({j.get('error')})")

    # a magnet link (the metadata comes from the seeder)
    magnet = f"magnet:?xt=urn:btih:{swarm['infohash'][t2]}&dn={t2}&tr={base}/announce"
    r = nm({"cmd": "start", "kind": "torrent", "url": magnet})
    check(r.get("ok") and job(r["id"])["title"] == t2, f"start magnet, titled from dn=: {r}")
    j = wait(r["id"], {"done", "error"}, timeout=180)
    check(j["status"] == "done" and same_file(j["file"], TORRENT_DATA[t2]), f"magnet done, content intact ({j.get('error')})")

    # pause and resume a torrent
    r = nm({"cmd": "start", "kind": "torrent", "url": f"magnet:?xt=urn:btih:{swarm['infohash'][t3]}&tr={base}/announce"})
    jid = r["id"]
    # mid-download: the seeder sends at most 512 KB/s per torrent
    j = wait(jid, {"running"}, cond=lambda j: 5 < (j.get("percent") or 0) < 60, timeout=120)
    check(nm({"cmd": "pause", "id": jid}).get("ok"), f"torrent pause accepted at {j.get('percent')}%")
    j = wait(jid, {"paused", "error", "done"}, timeout=20)
    check(j["status"] == "paused", f"torrent paused (status {j['status']}, {j.get('error')})")
    check(nm({"cmd": "resume", "id": jid}).get("ok"), "torrent resume accepted")
    j = wait(jid, {"done", "error"}, timeout=180)
    check(j["status"] == "done" and same_file(j["file"], TORRENT_DATA[t3]), f"resumed torrent done, content intact ({j.get('error')})")

    # what the helper refuses
    for bad in ("magnet:?dn=no-hash", "ftp://example.com/a.torrent", "javascript:alert(1)"):
        check(not nm({"cmd": "start", "kind": "torrent", "url": bad}).get("ok"), f"refuses {bad}")


if __name__ == "__main__":
    sys.exit(main())
