"""Unit tests for the helper's own logic: input checks, the cookie file, file
names, the yt-dlp and aria2 command lines, output parsing and the caches.
No downloads, no browser; tests/e2e_helper.py covers those.

    python -m pytest tests
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "host"))
import grab_host as gh  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    """Every test gets its own empty state and downloads folders."""
    st = tmp_path / "state"
    for name, value in {
        "STATE_DIR": st, "JOBS_DIR": st / "jobs", "COOKIES_DIR": st / "cookies", "LOG": st / "host.log",
        "IMPERSONATE_CHECK": st / "impersonate.json", "YTDLP_UPDATE_STAMP": st / "ytdlp-update",
        "YTDLP_UPDATE_LOCK": st / "ytdlp-updating", "OUT_DIR": tmp_path / "out",
        "CLOUD_PATH": st / "cloud.json", "SETTINGS_PATH": st / "settings.json",
        "QUEUE_LOCK": st / "queue.lock",
        "UPDATE_CHECK": st / "update-check.json", "UPDATE_STATUS": st / "update.json",
        "UPDATE_DIR": st / "updates", "UPDATE_LOG": st / "update-setup.log",
        "INSTALL_INFO": tmp_path / "share" / "install.json",
        "DEFAULT_OUT_DIR": tmp_path / "Downloads" / "Grabbed",
    }.items():
        monkeypatch.setattr(gh, name, value)
    return st


# ---------- what the helper accepts from the browser ----------

@pytest.mark.parametrize("url,ok", [
    ("https://example.com/v.mp4", True),
    ("http://example.com/", True),
    ("ftp://example.com/a", False),
    ("javascript:alert(1)", False),
    ("file:///etc/passwd", False),
    ("https://example.com/\r\nX-Evil: 1", False),
    ("https://example.com/\0", False),
    ("https://" + "a" * 8200, False),
    (None, False),
    (42, False),
])
def test_valid_url(url, ok):
    assert bool(gh.valid_url(url)) is ok


@pytest.mark.parametrize("url,ok", [
    ("magnet:?xt=urn:btih:" + "a" * 40 + "&dn=x", True),
    ("magnet:?xt=urn:btmh:1220" + "b" * 64, True),
    ("magnet:?dn=no-hash", False),
    ("magnet:?xt=urn:btih:" + "a" * 40 + "\n", False),
    ("https://example.com/x.torrent", True),
    ("ftp://example.com/x.torrent", False),
])
def test_valid_torrent(url, ok):
    assert gh.valid_torrent(url) is ok


def test_torrent_title():
    assert gh.torrent_title("magnet:?xt=urn:btih:" + "a" * 40 + "&dn=Sintel%202010") == "Sintel 2010"
    assert gh.torrent_title("magnet:?xt=urn:btih:" + "a" * 40) == ""
    assert gh.torrent_title("https://example.com/files/Big%20Buck.torrent") == "Big Buck"


def test_stream_headers_keeps_only_safe_known_headers():
    got = gh.stream_headers({
        "origin": "https://player.example", "REFERER": "https://player.example/",
        "User-Agent": "UA/1.0", "Cookie": "secret=1", "X-Evil": "1",
        "Host": "other.example",
    })
    assert got == {"Origin": "https://player.example", "Referer": "https://player.example/", "User-Agent": "UA/1.0"}


@pytest.mark.parametrize("value", ["a\r\nX-Evil: 1", "a\nb", "a\0", "", "x" * 2048, 5, None])
def test_stream_headers_drops_bad_values(value):
    assert gh.stream_headers({"Origin": value}) == {}


def test_stream_headers_ignores_non_dicts():
    assert gh.stream_headers(["Origin", "x"]) == {}
    assert gh.stream_headers(None) == {}


@pytest.mark.parametrize("job_id", ["../../etc/hosts", "ABCDEF123456", "abc", "", None, "a" * 13, "0123456789ab/"])
def test_job_path_rejects_anything_but_an_id(job_id):
    with pytest.raises(ValueError):
        gh.job_path(job_id)


def test_job_path_accepts_an_id(state):
    assert gh.job_path("0123456789ab") == state / "jobs" / "0123456789ab.json"


def test_login_setting():
    assert gh.login_setting("video", {"cookies": "firefox"}) == "firefox"
    assert gh.login_setting("video", {"cookies": "this"}) == "this"
    assert gh.login_setting("video", {"cookies": "netscape"}) is None
    # aria2 can't read a browser's own cookie file
    assert gh.login_setting("file", {"cookies": "firefox"}) == ""
    assert gh.login_setting("torrent", {"cookies": "this"}) == "this"


# ---------- the cookie file (a security boundary) ----------

def cookie(**kw):
    c = {"domain": "example.com", "hostOnly": True, "path": "/", "secure": True, "expires": 0,
         "name": "SESS", "value": "abc"}
    c.update(kw)
    return c


def cookie_lines(job_id="0123456789ab"):
    return [l for l in gh.cookie_path(job_id).read_text(encoding="utf-8").splitlines() if not l.startswith("#")]


def test_cookie_file_format():
    n = gh.write_cookie_file("0123456789ab", [cookie(), cookie(domain=".example.org", hostOnly=False, secure=False,
                                                             expires=1999999999, name="b", value="2")])
    assert n == 2
    assert cookie_lines() == [
        "example.com\tFALSE\t/\tTRUE\t0\tSESS\tabc",
        ".example.org\tTRUE\t/\tFALSE\t1999999999\tb\t2",
    ]


@pytest.mark.parametrize("bad", [
    {"value": "a\tb"}, {"value": "a\nexample.com\tFALSE\t/\tFALSE\t0\tinjected\t1"}, {"name": ""},
    {"name": "a\rb"}, {"domain": "evil.com\t"}, {"domain": "../x"}, {"domain": None}, {"path": "/\n"},
])
def test_cookie_file_drops_unsafe_cookies(bad):
    assert gh.write_cookie_file("0123456789ab", [cookie(**bad)]) == 0
    assert cookie_lines() == []


def test_cookie_file_survives_junk():
    assert gh.write_cookie_file("0123456789ab", "not a list") == 0
    assert gh.write_cookie_file("0123456789ab", [None, 5, "x", cookie(expires="soon")]) == 1
    assert cookie_lines()[0].split("\t")[4] == "0"


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_cookie_file_is_private():
    gh.write_cookie_file("0123456789ab", [cookie()])
    assert gh.cookie_path("0123456789ab").stat().st_mode & 0o777 == 0o600
    assert gh.COOKIES_DIR.stat().st_mode & 0o777 == 0o700


# ---------- file names ----------

def test_output_template_for_known_sites():
    assert gh.output_template({"stream": False, "title": "x", "id": "0123456789ab"}) == "%(title).150B.%(ext)s"


def test_output_template_for_streams_is_safe():
    t = gh.output_template({"stream": True, "title": 'a/b\\c:d*e?"f<g>h|i 100%\x01', "id": "0123456789ab"})
    assert t == "a_b_c_d_e__f_g_h_i 100%%_.%(ext)s"
    assert gh.output_template({"stream": True, "title": " .. ", "id": "0123456789ab"}) == "video.%(ext)s"


def test_free_path_numbers_a_taken_name(tmp_path):
    first = gh.free_path(tmp_path, "Clip.mp4")
    assert first.name == "Clip.mp4" and first.exists()
    assert gh.free_path(tmp_path, "Clip.mp4").name == "Clip (2).mp4"
    assert gh.free_path(tmp_path, "Clip.mp4").name == "Clip (3).mp4"


def test_deliver_file_never_replaces_an_existing_file(state):
    job = {"id": "0123456789ab"}
    old = gh.OUT_DIR / "Clip.mp4"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"old")
    done = gh.job_done_dir(job)
    done.mkdir(parents=True)
    (done / "Clip.mp4").write_bytes(b"new")
    job["file"] = str(done / "Clip.mp4")
    gh.deliver_file(job)
    assert Path(job["file"]) == gh.OUT_DIR / "Clip (2).mp4"
    assert Path(job["file"]).read_bytes() == b"new" and old.read_bytes() == b"old"
    assert not (done / "Clip.mp4").exists()


def test_deliver_file_leaves_a_file_outside_the_job_alone(state):
    f = gh.OUT_DIR / "elsewhere.mp4"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x")
    job = {"id": "0123456789ab", "file": str(f)}
    gh.deliver_file(job)
    assert job["file"] == str(f) and f.exists()


def test_ytdlp_writes_into_the_job_folder(state):
    cmd = gh.ytdlp_cmd(video_job())
    assert cmd[cmd.index("-P") + 1] == str(gh.job_done_dir(video_job()))


# ---------- yt-dlp ----------

def video_job(**kw):
    job = {"id": "0123456789ab", "kind": "video", "url": "https://cdn.example/master.m3u8",
           "page": "https://site.example/watch", "title": "t", "quality": "best", "cookies": "",
           "stream": True, "headers": {}}
    job.update(kw)
    return job


@pytest.fixture
def no_impersonate(monkeypatch):
    monkeypatch.setattr(gh, "can_impersonate", lambda: False)


def test_ytdlp_cmd_ends_with_the_url_after_double_dash(no_impersonate):
    cmd = gh.ytdlp_cmd(video_job())
    assert cmd[-2:] == ["--", "https://cdn.example/master.m3u8"]


def test_ytdlp_cmd_referer_from_page_without_headers(no_impersonate):
    cmd = gh.ytdlp_cmd(video_job())
    assert cmd[cmd.index("--referer") + 1] == "https://site.example/watch"
    assert "--impersonate" not in cmd


def test_ytdlp_cmd_uses_the_players_headers(monkeypatch):
    monkeypatch.setattr(gh, "can_impersonate", lambda: True)
    cmd = gh.ytdlp_cmd(video_job(headers={"Origin": "https://p.example", "Referer": "https://p.example/",
                                          "User-Agent": "UA/1"}))
    assert "--referer" not in cmd  # the player's own Referer instead
    pairs = [cmd[i + 1] for i, a in enumerate(cmd) if a == "--add-header"]
    assert pairs == ["Origin:https://p.example", "Referer:https://p.example/", "User-Agent:UA/1"]
    assert cmd[cmd.index("--impersonate") + 1] == "chrome"


def test_ytdlp_cmd_audio_and_quality(no_impersonate):
    assert "--audio-format" in gh.ytdlp_cmd(video_job(quality="audio"))
    cmd = gh.ytdlp_cmd(video_job(quality="720"))
    assert cmd[cmd.index("-S") + 1] == gh.QUALITY_SORT["720"]


def test_ytdlp_cmd_cookies(no_impersonate):
    assert "--cookies-from-browser" in gh.ytdlp_cmd(video_job(cookies="firefox"))
    assert "--cookies" not in gh.ytdlp_cmd(video_job(cookies="this"))  # no file yet
    gh.write_cookie_file("0123456789ab", [cookie()])
    cmd = gh.ytdlp_cmd(video_job(cookies="this"))
    assert cmd[cmd.index("--cookies") + 1] == str(gh.cookie_path("0123456789ab"))


def test_can_impersonate_asks_yt_dlp_once(monkeypatch, tmp_path):
    exe = tmp_path / "yt-dlp"
    exe.write_text("fake")
    monkeypatch.setattr(gh, "which", lambda name: str(exe))
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "Client  OS  Source\nChrome-136  Macos-15  curl_cffi\n")

    monkeypatch.setattr(gh.subprocess, "run", fake_run)
    assert gh.can_impersonate() is True
    assert gh.can_impersonate() is True
    assert len(calls) == 1  # the second answer came from impersonate.json
    os.utime(exe, (time.time() + 60, time.time() + 60))  # yt-dlp updated itself
    assert gh.can_impersonate() is True
    assert len(calls) == 2


def test_can_impersonate_without_curl_cffi(monkeypatch, tmp_path):
    exe = tmp_path / "yt-dlp"
    exe.write_text("fake")
    monkeypatch.setattr(gh, "which", lambda name: str(exe))
    monkeypatch.setattr(gh.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, "Chrome-136  Macos-15  curl_cffi (unavailable)\n"))
    assert gh.can_impersonate() is False


def test_can_impersonate_without_yt_dlp(monkeypatch):
    monkeypatch.setattr(gh, "which", lambda name: None)
    assert gh.can_impersonate() is False


# ---------- aria2 ----------

MAGNET = "magnet:?xt=urn:btih:" + "a" * 40


def aria2_job(**kw):
    job = {"id": "0123456789ab", "kind": "torrent", "url": MAGNET, "page": None, "cookies": ""}
    job.update(kw)
    return job


@pytest.fixture
def trackers(monkeypatch):
    monkeypatch.setattr(gh, "public_trackers", lambda: ["udp://t1.example:1337/announce", "udp://t2.example:80/announce"])
    monkeypatch.setattr(gh, "which", lambda name: "/usr/bin/" + name)


def test_aria2_magnet_gets_public_trackers(trackers):
    cmd = gh.aria2_cmd(aria2_job())
    assert "--bt-tracker=udp://t1.example:1337/announce,udp://t2.example:80/announce" in cmd
    assert "--seed-time=0" in cmd and "--follow-torrent=mem" in cmd
    assert any(a.startswith("--dht-entry-point=") for a in cmd)
    assert cmd[-1] == MAGNET


def test_aria2_torrent_file_keeps_its_own_trackers(trackers):
    # a private torrent must never be announced to public trackers
    cmd = gh.aria2_cmd(aria2_job(url="https://tracker.example/x.torrent"))
    assert not any(a.startswith("--bt-tracker") for a in cmd)


def test_aria2_plain_file_never_joins_a_swarm(trackers):
    cmd = gh.aria2_cmd(aria2_job(kind="file", url="https://example.com/x.torrent", page="https://example.com/"))
    assert "--follow-torrent=false" in cmd and "--follow-metalink=false" in cmd
    assert not any(a.startswith("--bt-tracker") or a.startswith("--seed") for a in cmd)
    assert cmd[cmd.index("--referer") + 1] == "https://example.com/"


def test_aria2_output_parsing():
    m = gh.ARIA_PROGRESS.search("[#2089b0 400.0KiB/33.2MiB(1%) CN:1 DL:115.7KiB ETA:4m51s]")
    assert m.groups() == ("1", "115.7KiB", "4m51s")
    m = gh.ARIA_PROGRESS.search("[#2089b0 33.2MiB/33.2MiB(100%) CN:1 DL:2.1MiB]")
    assert m.groups() == ("100", "2.1MiB", None)
    done = "10/22 12:00:00 [NOTICE] Download complete: /home/u/Downloads/Grabbed/x.iso"
    assert gh.ARIA_DONE.search(done).group(1) == "/home/u/Downloads/Grabbed/x.iso"


# ---------- videos a site serves through a script ----------

@pytest.mark.parametrize("ctype,disp,ext", [
    ("video/mp4", 'inline; filename="b3b59f.mp4"', "mp4"),
    ("video/mp4", "", "mp4"),
    ("video/webm; codecs=vp9", None, "webm"),
    ("audio/mpeg", None, "mp3"),
    ("application/octet-stream", 'attachment; filename="clip.mkv"', "mkv"),
    ("application/octet-stream", "attachment; filename*=UTF-8''my%20clip.webm", "webm"),
    ("video/mp4", 'attachment; filename="clip.mov"', "mov"),       # the server's name wins when it's media
    # never media: refused, so yt-dlp's safety rule still applies
    ("text/html", 'inline; filename="x.mp4"', None),
    ("application/x-httpd-php", None, None),
    ("application/octet-stream", 'attachment; filename="setup.exe"', None),
    ("video/mp4", 'attachment; filename="evil.php"', "mp4"),      # a script's name: the type decides
    (None, None, None),
])
def test_media_ext(ctype, disp, ext):
    assert gh.media_ext(ctype, disp) == ext


def test_safe_name():
    assert gh.safe_name('a/b:c*?"d<e>|f') == "a_b_c___d_e__f"
    assert gh.safe_name("  ..  ") == "video"
    assert gh.safe_name(None, "x") == "x"
    assert len(gh.safe_name("y" * 400)) == 150


def failed_video_job(**kw):
    job = video_job(stream=False, title="remote_control", page_title="A nice video | Site",
                    url="https://site.example/get_file/1/abc/123.mp4/?br=1", cookies="firefox")
    job.update(kw)
    return job


REFUSED = ["ERROR: The extracted extension ('php') is unusual and will be skipped for safety reasons."]


def test_retry_as_direct_file(monkeypatch, state):
    started = []
    monkeypatch.setattr(gh, "spawn_worker", started.append)
    monkeypatch.setattr(gh, "probe_media_ext", lambda job: "mp4")
    job = failed_video_job()
    assert gh.retry_as_direct_file(job, REFUSED) is True
    assert job["kind"] == "file" and job["out"] == "A nice video _ Site.mp4" and job["status"] == "queued"
    assert job["cookies"] == ""  # aria2 can't read a browser's cookie file
    assert [j["id"] for j in started] == [job["id"]]  # its turn at once: its own slot just freed
    assert json.loads(gh.job_path(job["id"]).read_text(encoding="utf-8"))["out"] == "A nice video _ Site.mp4"


@pytest.mark.parametrize("why,job,tail,ext", [
    ("another error", failed_video_job(), ["ERROR: Unsupported URL"], "mp4"),
    ("not media", failed_video_job(), REFUSED, None),
    ("already retried once", failed_video_job(direct_retry=True), REFUSED, "mp4"),
    ("not a video job", failed_video_job(kind="file"), REFUSED, "mp4"),
])
def test_retry_as_direct_file_only_when_it_should(monkeypatch, why, job, tail, ext):
    monkeypatch.setattr(gh, "spawn_worker", lambda job: pytest.fail("started a download"))
    monkeypatch.setattr(gh, "probe_media_ext", lambda job: ext)
    assert gh.retry_as_direct_file(job, tail) is False, why


def test_aria2_uses_the_chosen_name(monkeypatch):
    monkeypatch.setattr(gh, "which", lambda name: "/usr/bin/" + name)
    cmd = gh.aria2_cmd(aria2_job(kind="file", url="https://site.example/x", out="A video.mp4"))
    assert cmd[cmd.index("--out") + 1] == "A video.mp4"


def test_probe_media_ext_follows_the_redirect():
    """A local server shaped like the site that showed this: a .mp4/ path that
    redirects to remote_control.php, which serves video/mp4."""
    import http.server
    import threading

    seen = {}

    class Site(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.setdefault("paths", []).append(self.path)
            seen["referer"], seen["range"] = self.headers.get("Referer"), self.headers.get("Range")
            if self.path.startswith("/get_file/"):
                self.send_response(302)
                self.send_header("Location", "/remote_control.php?file=123")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Disposition", 'inline; filename="b3b59f63.mp4"')
            self.send_header("Content-Length", "1")
            self.end_headers()
            self.wfile.write(b"\0")

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_port}"
        job = failed_video_job(url=base + "/get_file/1/abc/123.mp4/?br=1", page=base + "/videos/123/")
        assert gh.probe_media_ext(job) == "mp4"
        assert seen["paths"] == ["/get_file/1/abc/123.mp4/?br=1", "/remote_control.php?file=123"]
        assert seen["referer"] == base + "/videos/123/" and seen["range"] == "bytes=0-0"
    finally:
        srv.shutdown()


def test_probe_media_ext_when_the_server_is_gone():
    assert gh.probe_media_ext(failed_video_job(url="http://127.0.0.1:9/x")) is None


def test_unsupported_hint():
    errs = ["WARNING: [generic] Falling back on generic information extractor",
            "ERROR: Unsupported URL: https://site.example/watch/1"]
    assert "Detected streams" in gh.unsupported_hint(video_job(stream=False), errs)
    assert gh.unsupported_hint(video_job(stream=True), errs) is None   # a stream: the real error helps more
    assert gh.unsupported_hint(video_job(stream=False), ["ERROR: HTTP Error 403"]) is None
    assert gh.unsupported_hint(aria2_job(kind="file"), errs) is None


# ---------- the public tracker list ----------

def test_public_trackers_falls_back_when_offline(monkeypatch):
    def offline(*a, **kw):
        raise OSError("offline")
    monkeypatch.setattr("urllib.request.urlopen", offline)
    assert gh.public_trackers() == gh.BUILTIN_TRACKERS


def test_public_trackers_uses_a_fresh_cache(monkeypatch, state):
    state.mkdir(parents=True)
    cached = [f"udp://t{i}.example:{1000 + i}/announce" for i in range(6)]
    (state / "trackers.txt").write_text("\n".join(cached) + "\n", encoding="utf-8")

    def must_not_fetch(*a, **kw):
        raise AssertionError("fetched although the cache is fresh")
    monkeypatch.setattr("urllib.request.urlopen", must_not_fetch)
    assert gh.public_trackers() == cached


def test_public_trackers_ignores_a_bad_cache(monkeypatch, state):
    state.mkdir(parents=True)
    (state / "trackers.txt").write_text("not a tracker\nudp://ok.example:1/announce\n", encoding="utf-8")
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: (_ for _ in ()).throw(OSError()))
    assert gh.public_trackers() == gh.BUILTIN_TRACKERS


def test_builtin_trackers_are_well_formed():
    assert len(gh.BUILTIN_TRACKERS) >= 5
    assert all(gh.TRACKER_RE.match(t) for t in gh.BUILTIN_TRACKERS)


# ---------- starting a job ----------

@pytest.fixture
def no_spawn(monkeypatch):
    started = []
    monkeypatch.setattr(gh, "spawn_worker", started.append)
    monkeypatch.setattr(gh, "which", lambda name: "/usr/bin/" + name)
    return started


@pytest.mark.parametrize("msg,error", [
    ({"kind": "exe", "url": "https://x.example/"}, "unknown kind"),
    ({"kind": "video", "url": "javascript:alert(1)"}, "not an http(s) URL"),
    ({"kind": "video", "url": "https://x.example/", "quality": "8k"}, "unknown quality"),
    ({"kind": "video", "url": "https://x.example/", "cookies": "ie"}, "unknown cookie browser"),
    ({"kind": "torrent", "url": "magnet:?dn=x"}, "not a magnet link"),
])
def test_start_refuses(no_spawn, msg, error):
    r = gh.cmd_start(msg)
    assert r["ok"] is False and error in r["error"]
    assert no_spawn == []


def test_start_video_keeps_only_safe_headers(no_spawn):
    r = gh.cmd_start({"kind": "video", "url": "https://cdn.example/m.m3u8", "page": "https://site.example/",
                      "stream": True, "headers": {"Origin": "https://site.example", "Cookie": "x=1"}})
    assert r["ok"]
    job = json.loads(gh.job_path(r["id"]).read_text(encoding="utf-8"))
    assert job["headers"] == {"Origin": "https://site.example"}
    assert job["status"] == "queued" and no_spawn[0]["id"] == r["id"]


def test_start_file_ignores_headers_and_bad_page(no_spawn):
    r = gh.cmd_start({"kind": "file", "url": "https://x.example/a.zip", "page": "javascript:x",
                      "headers": {"Origin": "https://x.example"}})
    job = json.loads(gh.job_path(r["id"]).read_text(encoding="utf-8"))
    assert job["headers"] == {} and job["page"] is None


def test_start_without_the_tool(monkeypatch):
    monkeypatch.setattr(gh, "which", lambda name: None)
    r = gh.cmd_start({"kind": "video", "url": "https://x.example/"})
    assert r["ok"] is False and "yt-dlp is not installed" in r["error"]


# ---------- yt-dlp's self-update vs. downloads starting ----------

@pytest.fixture
def bundled_ytdlp(monkeypatch, tmp_path):
    """A yt-dlp in Grab-Setup's bin\\ (the only copy Grab updates), and a
    record of the times it was run with -U."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "yt-dlp.exe"
    exe.write_text("fake")
    monkeypatch.setattr(gh, "BUNDLED_BIN", bin_dir)
    monkeypatch.setattr(gh, "which", lambda name: str(exe))
    monkeypatch.setattr(gh, "ipv6_broken", lambda url: False)
    updates = []

    def fake_run(cmd, **kw):
        updates.append(cmd)
        assert gh.YTDLP_UPDATE_LOCK.exists(), "updated without holding the lock"
        return subprocess.CompletedProcess(cmd, 0, "yt-dlp is up to date")

    monkeypatch.setattr(gh.subprocess, "run", fake_run)
    return updates


def running_job(job_id, kind="video"):
    job = {"id": job_id, "kind": kind, "status": "running", "pid": 4242}
    gh.JOBS_DIR.mkdir(parents=True, exist_ok=True)
    gh.job_path(job_id).write_text(json.dumps(job), encoding="utf-8")


def test_update_runs_with_the_lock_and_releases_it(bundled_ytdlp):
    gh.maybe_update_ytdlp("0123456789ab")
    assert len(bundled_ytdlp) == 1 and bundled_ytdlp[0][1] == "-U"
    assert not gh.YTDLP_UPDATE_LOCK.exists()
    assert gh.YTDLP_UPDATE_STAMP.exists()
    gh.maybe_update_ytdlp("0123456789ab")  # once a day
    assert len(bundled_ytdlp) == 1


def test_update_waits_while_another_video_downloads(bundled_ytdlp, monkeypatch):
    running_job("0123456789ab")  # this job, finishing
    running_job("bbbbbbbbbbbb")  # another one, running
    monkeypatch.setattr(gh, "worker_alive", lambda job: True)
    gh.maybe_update_ytdlp("0123456789ab")
    assert bundled_ytdlp == []
    assert not gh.YTDLP_UPDATE_LOCK.exists()     # released for that download
    assert not gh.YTDLP_UPDATE_STAMP.exists()    # so the next finish tries again


def test_update_ignores_other_kinds_and_dead_workers(bundled_ytdlp, monkeypatch):
    running_job("cccccccccccc", kind="file")      # aria2 doesn't use yt-dlp
    running_job("dddddddddddd")                   # a video whose worker is gone
    monkeypatch.setattr(gh, "worker_alive", lambda job: job["id"] != "dddddddddddd")
    gh.maybe_update_ytdlp("0123456789ab")
    assert len(bundled_ytdlp) == 1


def test_update_skips_while_another_update_holds_the_lock(bundled_ytdlp):
    gh.STATE_DIR.mkdir(parents=True, exist_ok=True)
    gh.YTDLP_UPDATE_LOCK.write_text("999", encoding="utf-8")
    gh.maybe_update_ytdlp("0123456789ab")
    assert bundled_ytdlp == []
    assert gh.YTDLP_UPDATE_LOCK.exists()  # not ours to remove


def test_update_takes_over_a_lock_left_by_a_dead_update(bundled_ytdlp):
    gh.STATE_DIR.mkdir(parents=True, exist_ok=True)
    gh.YTDLP_UPDATE_LOCK.write_text("999", encoding="utf-8")
    old = time.time() - gh.YTDLP_UPDATE_WAIT - 60
    os.utime(gh.YTDLP_UPDATE_LOCK, (old, old))
    gh.maybe_update_ytdlp("0123456789ab")
    assert len(bundled_ytdlp) == 1 and not gh.YTDLP_UPDATE_LOCK.exists()


def test_a_download_waits_for_a_running_update(monkeypatch):
    gh.STATE_DIR.mkdir(parents=True, exist_ok=True)
    gh.YTDLP_UPDATE_LOCK.write_text("999", encoding="utf-8")
    stop = type("Stop", (), {"paused": False, "cancelled": False})()
    job = video_job()
    waited = []

    def sleep(s):
        waited.append(s)
        if len(waited) == 3:
            gh.YTDLP_UPDATE_LOCK.unlink()  # the update finishes

    monkeypatch.setattr(gh.time, "sleep", sleep)
    gh.wait_for_ytdlp_update(job, stop)
    assert len(waited) == 3 and "Waiting for yt-dlp" in job["speed"]


def test_updates_only_the_bundled_copy(monkeypatch, tmp_path):
    monkeypatch.setattr(gh, "BUNDLED_BIN", tmp_path / "bin")
    monkeypatch.setattr(gh, "which", lambda name: "/usr/bin/yt-dlp")
    monkeypatch.setattr(gh.subprocess, "run", lambda *a, **kw: pytest.fail("updated a system copy"))
    gh.maybe_update_ytdlp("0123456789ab")


# ---------- the log ----------

def test_log_rotates_past_its_limit(monkeypatch, state):
    monkeypatch.setattr(gh, "LOG_MAX", 100)
    for i in range(10):
        gh.log(f"line {i} " + "x" * 20)
    old, current = (state / "host.log.1").read_text(encoding="utf-8"), gh.LOG.read_text(encoding="utf-8")
    assert "line 9" in current and "line 9" not in old  # the newest lines stay in host.log
    assert "line 0" not in old + current                # only one old copy is kept
    assert len(old) <= 100 + 50 and len(current) <= 100 + 50  # one line past the limit at most
    assert sorted(p.name for p in state.iterdir()) == ["host.log", "host.log.1"]


# ---------- release consistency ----------

def test_helper_version_matches_the_extension():
    manifest = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
    assert gh.VERSION == manifest["version"], "bump VERSION in host/grab_host.py with the manifest"


def test_ping_reports_the_version(monkeypatch):
    monkeypatch.setattr(gh, "which", lambda name: None)
    assert gh.cmd_ping({})["version"] == gh.VERSION

def test_firefox_manifest(tmp_path):
    out = tmp_path / "ff"
    subprocess.run([sys.executable, str(ROOT / "firefox" / "make_firefox.py"), str(ROOT / "extension"), str(out)],
                   check=True, capture_output=True)
    m = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert "key" not in m and m["background"] == {"scripts": ["pick.js", "background.js"]}
    assert m["browser_specific_settings"]["gecko"]["id"] == "grab@local.grab"



def test_extension_exposes_no_files_to_pages():
    # web-accessible files let any site detect Grab by loading them; the
    # button's font goes in through FontFace instead
    m = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
    assert "web_accessible_resources" not in m
    assert "getURL" not in (ROOT / "extension" / "content.js").read_text(encoding="utf-8")


# ---------- updating Grab itself ----------

class FakeGitHub:
    """A local server answering like GitHub's releases: /latest (the release
    JSON) and /files/<name> (the release's files)."""

    def __init__(self):
        import http.server
        import threading
        self.files, self.release, self.status = {}, {}, 200
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/latest":
                    body, code = json.dumps(fake.release).encode(), fake.status
                elif self.path.startswith("/files/") and self.path[7:] in fake.files:
                    body, code = fake.files[self.path[7:]], 200
                else:
                    body, code = b"not found", 404
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_port}"

    def publish(self, version, files, sums=None):
        import hashlib
        self.files = dict(files)
        self.files["SHA256SUMS"] = sums if sums is not None else "".join(
            f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in files.items()).encode()
        self.release = {"tag_name": f"v{version}", "html_url": f"https://github.com/o/r/releases/tag/v{version}",
                        "assets": [{"name": n, "browser_download_url": f"{self.base}/files/{n}"} for n in self.files]}


@pytest.fixture
def github(monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setenv("GRAB_UPDATE_API", fake.base + "/latest")
    monkeypatch.setattr(gh, "UPDATE_API", fake.base + "/latest")
    yield fake
    fake.srv.shutdown()


@pytest.fixture
def setup_install(monkeypatch, tmp_path):
    """A Windows install made by Grab-Setup (it has bin)."""
    (tmp_path / "bin").mkdir()
    monkeypatch.setattr(gh, "WINDOWS", True)
    monkeypatch.setattr(gh, "BUNDLED_BIN", tmp_path / "bin")
    monkeypatch.setattr(gh, "VERSION", "0.4.2")


def test_parse_version():
    assert gh.parse_version("v0.4.10") == (0, 4, 10) > gh.parse_version("0.4.9")
    for bad in ("0.4", "v1.2.3-beta", "1.2.3.4", "", None, 5, "x.y.z"):
        assert gh.parse_version(bad) is None


def test_update_url_ok(monkeypatch):
    monkeypatch.delenv("GRAB_UPDATE_API", raising=False)
    assert gh.update_url_ok("https://github.com/o/r/releases/download/v1.0.0/x.exe")
    assert gh.update_url_ok("https://api.github.com/repos/o/r/releases/latest")
    for bad in ("http://github.com/x", "https://github.com.evil.example/x", "https://evil.example/github.com/x",
                "file:///etc/passwd", None):
        assert not gh.update_url_ok(bad)


def test_expected_sha256():
    sums = "a" * 64 + "  Grab-Setup-1.0.0.exe\n" + "b" * 64 + " *grab-1.0.0-linux.tar.gz\nnot a line\n"
    assert gh.expected_sha256(sums, "Grab-Setup-1.0.0.exe") == "a" * 64
    assert gh.expected_sha256(sums, "grab-1.0.0-linux.tar.gz") == "b" * 64
    assert gh.expected_sha256(sums, "other.exe") is None
    assert gh.expected_sha256("zz  Grab-Setup-1.0.0.exe", "Grab-Setup-1.0.0.exe") is None


def test_update_package(monkeypatch, tmp_path, setup_install):
    assert gh.update_package("1.0.0") == "Grab-Setup-1.0.0.exe"
    monkeypatch.setattr(gh, "BUNDLED_BIN", None)  # install.cmd: no bundled tools
    assert gh.update_package("1.0.0") is None
    monkeypatch.setattr(gh, "WINDOWS", False)
    src = tmp_path / "grab-src"
    src.mkdir()
    (src / "install.sh").write_text("#!/bin/sh\n")
    gh.INSTALL_INFO.parent.mkdir(parents=True)
    gh.INSTALL_INFO.write_text(json.dumps({"source": str(src)}))
    assert gh.update_package("1.0.0") == "grab-1.0.0-linux.tar.gz"
    (src / ".git").mkdir()  # a git checkout: `git pull` updates it
    assert gh.update_package("1.0.0") is None


def test_check_finds_a_newer_release(github, setup_install):
    github.publish("0.5.0", {"Grab-Setup-0.5.0.exe": b"new setup"})
    r = gh.cmd_update_check({})
    assert r["ok"] and r["newer"] and r["auto"] and r["latest"] == "0.5.0" and r["current"] == "0.4.2"
    assert r["notes"] == "https://github.com/o/r/releases/tag/v0.5.0"
    github.publish("0.6.0", {"Grab-Setup-0.6.0.exe": b"newer"})
    assert gh.cmd_update_check({})["latest"] == "0.5.0"            # answered from the last check
    assert gh.cmd_update_check({"force": True})["latest"] == "0.6.0"


def test_check_up_to_date_and_never_older(github, setup_install):
    github.publish("0.4.2", {"Grab-Setup-0.4.2.exe": b"same"})
    assert gh.cmd_update_check({})["newer"] is False
    github.publish("0.3.0", {"Grab-Setup-0.3.0.exe": b"old"})
    assert gh.cmd_update_check({"force": True})["newer"] is False


def test_check_private_repo_or_offline(github, setup_install):
    github.status = 404  # what GitHub answers for a private repository
    r = gh.cmd_update_check({})
    assert r["ok"] and "error" in r and "newer" not in r


def test_check_skips_prereleases_and_bad_assets(github, setup_install):
    github.publish("0.5.0", {"Grab-Setup-0.5.0.exe": b"x"})
    github.release["prerelease"] = True
    assert "error" in gh.cmd_update_check({})
    github.publish("0.5.0", {"Grab-Setup-0.5.0.exe": b"x"})
    github.release["assets"][0]["browser_download_url"] = "ftp://evil.example/Grab-Setup-0.5.0.exe"
    r = gh.cmd_update_check({"force": True})
    assert r["newer"] and r["auto"] is False  # no trustworthy package: offer the release page only


def test_install_refuses(github, setup_install, monkeypatch):
    monkeypatch.setattr(gh, "spawn_detached", lambda args: pytest.fail("started an update"))
    github.publish("0.4.2", {"Grab-Setup-0.4.2.exe": b"same"})
    assert "up to date" in gh.cmd_update_install({})["error"]
    github.publish("0.5.0", {"grab-0.5.0-linux.tar.gz": b"only linux"})
    gh.cmd_update_check({"force": True})
    assert "can't update itself" in gh.cmd_update_install({})["error"]
    github.publish("0.5.0", {"Grab-Setup-0.5.0.exe": b"new"})
    gh.cmd_update_check({"force": True})
    monkeypatch.setattr(gh, "downloads_running", lambda: True)
    assert "Downloads are running" in gh.cmd_update_install({})["error"]
    monkeypatch.setattr(gh, "downloads_running", lambda: False)
    gh.write_update_status(state="downloading", version="0.5.0", percent=10)
    assert "already running" in gh.cmd_update_install({})["error"]


def test_install_starts_the_worker(github, setup_install, monkeypatch):
    started = []
    monkeypatch.setattr(gh, "spawn_detached", started.append)
    monkeypatch.setattr(gh, "downloads_running", lambda: False)
    github.publish("0.5.0", {"Grab-Setup-0.5.0.exe": b"new"})
    r = gh.cmd_update_install({})
    assert r == {"ok": True, "version": "0.5.0"} and started[0][-1] == "--update"
    assert gh.read_update_status()["state"] == "downloading"


def test_windows_update_runs_the_verified_setup(github, setup_install, monkeypatch):
    github.publish("0.5.0", {"Grab-Setup-0.5.0.exe": b"the new setup"})
    started = []
    monkeypatch.setattr(gh, "spawn_detached", started.append)
    gh.run_update()
    exe = gh.UPDATE_DIR / "Grab-Setup-0.5.0.exe"
    assert exe.read_bytes() == b"the new setup"
    assert started == [[str(exe), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/LOG={gh.UPDATE_LOG}"]]
    assert gh.read_update_status()["state"] == "installing"
    gh.UPDATE_LOG.write_text("... Installation process succeeded.\n")
    assert gh.read_update_status()["state"] == "done"


def test_update_with_a_bad_checksum_installs_nothing(github, setup_install, monkeypatch):
    github.publish("0.5.0", {"Grab-Setup-0.5.0.exe": b"tampered"}, sums=b"0" * 64 + b"  Grab-Setup-0.5.0.exe\n")
    monkeypatch.setattr(gh, "spawn_detached", lambda args: pytest.fail("ran an unverified setup"))
    gh.run_update()
    status = gh.read_update_status()
    assert status["state"] == "error" and "checksum" in status["error"]
    assert not any(gh.UPDATE_DIR.glob("Grab-Setup-*"))


def make_tarball(entries):
    import io
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            if data is None:
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.mark.parametrize("entries", [
    {"grab-1.0.0/ok.txt": b"x", "grab-1.0.0/../../evil.txt": b"x"},
    {"grab-1.0.0/link": None},
    {"grab-1.0.0/a": b"x", "other/b": b"x"},
    {"/abs.txt": b"x"},
])
def test_safe_extract_refuses(tmp_path, entries):
    tar = tmp_path / "t.tar.gz"
    tar.write_bytes(make_tarball(entries))
    with pytest.raises(ValueError):
        gh.safe_extract(tar, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists()


def test_linux_update_unpacks_over_the_folder_and_reruns_install_sh(github, monkeypatch, tmp_path):
    monkeypatch.setattr(gh, "WINDOWS", False)
    monkeypatch.setattr(gh, "VERSION", "0.4.2")
    src = tmp_path / "grab-0.4.2"
    (src / "extension").mkdir(parents=True)
    (src / "install.sh").write_text("old")
    gh.INSTALL_INFO.parent.mkdir(parents=True)
    gh.INSTALL_INFO.write_text(json.dumps({"source": str(src)}))
    github.publish("0.5.0", {"grab-0.5.0-linux.tar.gz": make_tarball({
        "grab-0.5.0/install.sh": b"#!/bin/sh\necho new\n", "grab-0.5.0/extension/content.js": b"new content"})})
    ran = []

    def fake_run(cmd, **kw):
        ran.append((cmd, kw["cwd"]))
        return subprocess.CompletedProcess(cmd, 0, "helper OK")

    monkeypatch.setattr(gh.subprocess, "run", fake_run)
    gh.run_update()
    assert gh.read_update_status()["state"] == "done", gh.read_update_status()
    assert (src / "extension" / "content.js").read_text() == "new content"
    assert (src / "install.sh").read_text().startswith("#!/bin/sh")
    assert ran == [(["bash", str(src / "install.sh")], src)]


# ---------- the download folder ----------

@pytest.fixture
def no_env_out_dir(monkeypatch):
    monkeypatch.delenv("GRAB_OUT_DIR", raising=False)


def test_out_dir_default(no_env_out_dir):
    assert gh.resolve_out_dir() == (gh.DEFAULT_OUT_DIR, "default")


def test_out_dir_chosen(no_env_out_dir, tmp_path):
    chosen = tmp_path / "Videos"
    chosen.mkdir()
    assert gh.cmd_set_out_dir({"path": str(chosen)}) == {"ok": True, "outDir": str(chosen)}
    assert gh.resolve_out_dir() == (chosen, "custom")


def test_out_dir_falls_back_when_the_folder_is_gone(no_env_out_dir, tmp_path):
    chosen = tmp_path / "USB"
    chosen.mkdir()
    gh.cmd_set_out_dir({"path": str(chosen)})
    chosen.rmdir()  # the drive was unplugged
    assert gh.resolve_out_dir() == (gh.DEFAULT_OUT_DIR, "missing")
    assert gh.read_settings()["out_dir"] == str(chosen)  # remembered, used again when it's back
    chosen.mkdir()
    assert gh.resolve_out_dir() == (chosen, "custom")


def test_out_dir_env_wins(monkeypatch, tmp_path):
    gh.save_out_dir(str(tmp_path))
    monkeypatch.setenv("GRAB_OUT_DIR", str(tmp_path / "from-env"))
    assert gh.resolve_out_dir() == (tmp_path / "from-env", "env")


def test_out_dir_reset(no_env_out_dir, tmp_path):
    gh.cmd_set_out_dir({"path": str(tmp_path)})
    assert gh.cmd_set_out_dir({"path": None})["ok"]
    assert "out_dir" not in gh.read_settings() and gh.resolve_out_dir()[1] == "default"


@pytest.mark.parametrize("path,error", [
    ("relative/folder", "full path"),
    ("", "isn't a folder"),
    (5, "isn't a folder"),
    ("C:\\a\0b" if os.name == "nt" else "/a\0b", "isn't a folder"),
])
def test_set_out_dir_refuses(no_env_out_dir, path, error):
    r = gh.cmd_set_out_dir({"path": path})
    assert not r["ok"] and error in r["error"]
    assert "out_dir" not in gh.read_settings()


def test_set_out_dir_refuses_a_missing_folder(no_env_out_dir, tmp_path):
    r = gh.cmd_set_out_dir({"path": str(tmp_path / "nope")})
    assert not r["ok"] and "doesn't exist" in r["error"]


def test_set_out_dir_refuses_a_file(no_env_out_dir, tmp_path):
    f = tmp_path / "a-file.txt"
    f.write_text("x")
    assert not gh.cmd_set_out_dir({"path": str(f)})["ok"]


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="POSIX permissions")
def test_set_out_dir_refuses_a_read_only_folder(no_env_out_dir, tmp_path):
    ro = tmp_path / "read-only"
    ro.mkdir()
    ro.chmod(0o555)
    try:
        r = gh.cmd_set_out_dir({"path": str(ro)})
        assert not r["ok"] and "can't save" in r["error"]
    finally:
        ro.chmod(0o755)


def test_pick_out_dir(no_env_out_dir, monkeypatch, tmp_path):
    monkeypatch.setattr(gh, "pick_folder", lambda: str(tmp_path))
    assert gh.cmd_pick_out_dir({}) == {"ok": True, "outDir": str(tmp_path)}
    assert gh.read_settings()["out_dir"] == str(tmp_path)  # saved by the helper itself
    monkeypatch.setattr(gh, "pick_folder", lambda: "")
    assert gh.cmd_pick_out_dir({})["cancelled"] is True
    assert gh.read_settings()["out_dir"] == str(tmp_path)  # cancelling keeps the choice
    monkeypatch.setattr(gh, "pick_folder", lambda: None)
    r = gh.cmd_pick_out_dir({})
    assert not r["ok"] and "type the folder" in r["error"]


def test_ping_reports_the_folder(monkeypatch):
    monkeypatch.setattr(gh, "which", lambda name: None)
    monkeypatch.setattr(gh, "OUT_DIR_SOURCE", "missing")
    gh.save_out_dir("/gone/drive")
    r = gh.cmd_ping({})
    assert r["outDirSource"] == "missing" and r["outDirChosen"] == str(Path("/gone/drive"))


def test_start_file_with_a_chosen_name(no_spawn):
    r = gh.cmd_start({"kind": "file", "url": "https://img.example/x?w=1", "out": "../../evil/photo:big.jpg"})
    job = json.loads(gh.job_path(r["id"]).read_text(encoding="utf-8"))
    # a name, never a path: no separators, no leading dot, the extension kept
    assert job["out"] == "_.._evil_photo_big.jpg"
    assert not any(c in job["out"] for c in "/\\:") and not job["out"].startswith(".")
    r = gh.cmd_start({"kind": "video", "url": "https://v.example/x", "out": "ignored.mp4"})
    assert "out" not in json.loads(gh.job_path(r["id"]).read_text(encoding="utf-8"))


def test_folder_and_queue_settings_keep_each_other(tmp_path, monkeypatch):
    # both live in settings.json: saving one never drops the other
    monkeypatch.setattr(gh, "start_waiting", lambda wait=None: None)
    assert gh.save_out_dir(str(tmp_path))
    assert gh.cmd_queue({"parallel": 5})["ok"]
    assert gh.read_settings() == {"out_dir": str(tmp_path), "parallel": 5}
    assert gh.save_out_dir(None)
    assert gh.read_settings() == {"parallel": 5}


def test_a_setting_that_cant_be_saved_says_so(tmp_path, monkeypatch):
    def locked(src, dst):
        raise PermissionError(13, "in use")
    monkeypatch.setattr(gh.os, "replace", locked)
    monkeypatch.setattr(gh.time, "sleep", lambda s: None)
    r = gh.cmd_set_out_dir({"path": str(tmp_path)})
    assert r["ok"] is False and "try again" in r["error"]
    assert not gh.SETTINGS_PATH.exists() and not list(gh.SETTINGS_PATH.parent.glob("settings.*.tmp"))


def test_a_full_disk_while_saving_a_setting_says_so(monkeypatch):
    real = Path.write_text

    def full(self, *a, **k):
        if self.name.startswith("settings."):
            raise OSError(28, "No space left on device")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "write_text", full)
    monkeypatch.setattr(gh, "start_waiting", lambda wait=None: None)
    r = gh.cmd_queue({"parallel": 2})
    assert r["ok"] is False and "try again" in r["error"]
    assert not gh.QUEUE_LOCK.exists()  # the lock is let go


def test_a_job_keeps_the_folder_it_started_in(tmp_path, monkeypatch, no_spawn):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    monkeypatch.setattr(gh, "OUT_DIR", first)
    job = json.loads(gh.job_path(gh.cmd_start({"kind": "file", "url": "https://x.example/a.bin"})["id"])
                     .read_text(encoding="utf-8"))
    assert job["out_dir"] == str(first)
    # the setting changes while it's paused: it resumes into the same folder
    monkeypatch.setattr(gh, "OUT_DIR", second)
    assert gh.job_out_dir(job) == first
    # that folder is gone (an unplugged drive): the current one instead
    first.rmdir()
    assert gh.job_out_dir(job) == second
    # jobs from before this version, and nonsense, use the current one
    assert gh.job_out_dir({}) == second and gh.job_out_dir({"out_dir": "relative"}) == second


def test_the_worker_saves_into_the_jobs_folder(tmp_path, monkeypatch, no_spawn):
    started_in, now = tmp_path / "started-in", tmp_path / "now"
    started_in.mkdir()
    monkeypatch.setattr(gh, "OUT_DIR", started_in)
    jid = gh.cmd_start({"kind": "file", "url": "https://x.example/a.bin"})["id"]
    monkeypatch.setattr(gh, "OUT_DIR", now)  # the setting changed before it ran
    seen = {}

    def downloader(job, stop):
        seen["dir"], seen["cmd"] = gh.OUT_DIR, gh.aria2_cmd(job)
        return 0, []
    monkeypatch.setattr(gh, "run_downloader", downloader)
    monkeypatch.setattr(gh, "finish_job", lambda job, stop, rc, tail: rc)
    monkeypatch.setattr(gh, "install_stop_handlers", lambda job, stop: None)
    assert gh.run_worker(gh.job_path(jid)) == 0
    assert seen["dir"] == started_in and str(started_in) in seen["cmd"]
    assert not now.exists()
