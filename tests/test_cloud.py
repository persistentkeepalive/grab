"""Cloud torrents: the settings, the TorBox and rqbit clients, and whole cloud
jobs against a local stand-in for both services, fetched with the real aria2.

    python -m pytest tests
"""
import base64
import http.server
import json
import os
import re
import shutil
import sys
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "host"))
import grab_host as gh  # noqa: E402

MAGNET = "magnet:?xt=urn:btih:" + "c" * 40 + "&dn=Some+Film"
needs_aria2 = pytest.mark.skipif(not shutil.which("aria2c"), reason="aria2c not installed")


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    st = tmp_path / "state"
    for name, value in {
        "STATE_DIR": st, "JOBS_DIR": st / "jobs", "COOKIES_DIR": st / "cookies", "LOG": st / "host.log",
        "CLOUD_PATH": st / "cloud.json", "SETTINGS_PATH": st / "settings.json",
        "QUEUE_LOCK": st / "queue.lock", "OUT_DIR": tmp_path / "out",
        "CLOUD_POLL": 0.05,
    }.items():
        monkeypatch.setattr(gh, name, value)
    return st


# ---------- settings ----------

def test_settings_never_hand_back_the_secrets():
    r = gh.cmd_cloud({"action": "set", "provider": "torbox", "torbox_key": "  tb-secret  "})
    assert r["ok"] and r["torbox_key_set"] and "tb-secret" not in json.dumps(r)
    got = gh.cmd_cloud({"action": "get"})
    assert got["provider"] == "torbox" and got["torbox_key_set"] and "tb-secret" not in json.dumps(got)
    assert gh.read_cloud()["torbox_key"] == "tb-secret"  # trimmed


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_settings_file_is_private():
    gh.cmd_cloud({"action": "set", "provider": "torbox", "torbox_key": "k"})
    assert (gh.CLOUD_PATH.stat().st_mode & 0o777) == 0o600


def test_settings_left_out_are_kept_and_empty_clears():
    gh.cmd_cloud({"action": "set", "provider": "rqbit", "rqbit_url": "https://t.example/", "rqbit_user": "u",
                  "rqbit_pass": "p"})
    gh.cmd_cloud({"action": "set", "provider": "rqbit", "rqbit_user": "v", "rqbit_pass": None})
    c = gh.read_cloud()
    assert c["rqbit_url"] == "https://t.example" and c["rqbit_user"] == "v" and c["rqbit_pass"] == "p"
    gh.cmd_cloud({"action": "set", "rqbit_pass": ""})
    assert gh.read_cloud()["rqbit_pass"] == "" and gh.read_cloud()["provider"] == "rqbit"


@pytest.mark.parametrize("msg", [
    {"provider": "seedr"},
    {"provider": "rqbit", "rqbit_url": "ftp://x.example"},
    {"provider": "rqbit", "rqbit_url": "https://"},
    {"provider": "rqbit", "rqbit_url": "javascript:alert(1)"},
    {"provider": "torbox", "torbox_key": "a\nb"},
    {"provider": "torbox", "torbox_key": 42},
    {"provider": "rqbit", "rqbit_user": "a:b"},
])
def test_settings_refused(msg):
    assert not gh.cmd_cloud(dict(msg, action="set"))["ok"]
    assert not gh.CLOUD_PATH.exists()


def test_test_without_settings():
    r = gh.cmd_cloud({"action": "test"})
    assert not r["ok"] and "Choose a service" in r["error"]


def test_only_magnets_go_to_the_cloud():
    assert gh.cloud_for("torrent", MAGNET) is None  # nothing set up
    gh.cmd_cloud({"action": "set", "provider": "torbox", "torbox_key": "k"})
    assert gh.cloud_for("torrent", MAGNET) == "torbox"
    assert gh.cloud_for("torrent", "https://tracker.example/x.torrent") is None  # maybe a private tracker's
    assert gh.cloud_for("file", "https://example.com/a.zip") is None
    gh.cmd_cloud({"action": "set", "provider": ""})
    assert gh.cloud_for("torrent", MAGNET) is None


# ---------- file names from a torrent ----------

@pytest.mark.parametrize("path,parts", [
    ("Film/film.mp4", ["Film", "film.mp4"]),
    ("../../.bashrc", ["bashrc"]),
    ("/etc/passwd", ["etc", "passwd"]),
    ("a\\..\\b:c", ["a", "b_c"]),
    ("", []),
])
def test_safe_relpath(path, parts):
    assert gh.safe_relpath(path) == parts


def test_targets_one_file_goes_straight_in():
    [(fid, folder, name, size)] = gh.cloud_targets({"title": "x"}, "Film", [(7, "Film/Film.mp4", 10)])
    assert (fid, folder, name, size) == (7, gh.OUT_DIR, "Film.mp4", 10)


def test_targets_several_files_get_one_folder_without_doubling_it():
    gh.OUT_DIR.mkdir(parents=True)
    (gh.OUT_DIR / "Film").mkdir()  # an earlier download of the same name
    job = {"title": "x"}
    t = gh.cloud_targets(job, "Film", [(0, "Film/Film.mp4", 5), (1, "Film/Subs/en.srt", 1)])
    assert job["cloud_dir"] == str(gh.OUT_DIR / "Film (2)")
    assert [(str(f.relative_to(gh.OUT_DIR)), n) for _, f, n, _ in t] == [("Film (2)", "Film.mp4"),
                                                                         (str(Path("Film (2)/Subs")), "en.srt")]
    # a resume finds the same folder, even though it exists now
    (gh.OUT_DIR / "Film (2)").mkdir()
    assert gh.cloud_targets(job, "Film", [(0, "Film.mp4", 5), (1, "en.srt", 1)])[0][1] == gh.OUT_DIR / "Film (2)"


# ---------- a stand-in for TorBox and rqbit ----------

class Fake:
    """Both services' APIs, as far as Grab uses them, plus the file data."""

    def __init__(self):
        self.files = {0: ("Some Film/Some Film.mp4", os.urandom(3 * 1024 * 1024 + 17)),
                      1: ("Some Film/Subs/en.srt", b"1\n00:00:01,000 --> 00:00:02,000\nhi\n")}
        self.polls_until_done = 2
        self.polls = 0
        self.deleted = []
        self.added = []
        self.create_reply = None   # TorBox: replace the createtorrent answer
        self.stuck = False         # never gets anywhere
        self.auth = []
        self.requests = []
        self.add_delay = 0         # rqbit: seconds before the add answers (fetching metadata)
        self.add_query = None
        self.existing = []         # TorBox: torrents already in the account
        self.rq_has = False        # rqbit: the server has this torrent
        self.sizes = {}            # a size to report instead of the real one

    def status_done(self):
        self.polls += 1
        return not self.stuck and self.polls > self.polls_until_done


def serve(fake):
    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def reply(self, code, obj=None, body=None, headers=()):
            data = body if body is not None else json.dumps(obj).encode()
            self.send_response(code)
            for k, v in headers:
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(n) if n else b""

        def file(self, idx):
            data = fake.files[idx][1]
            rng = re.match(r"bytes=(\d+)-(\d*)$", self.headers.get("Range") or "")
            if not rng:
                return self.reply(200, body=data, headers=[("Accept-Ranges", "bytes")])
            start = int(rng.group(1))
            end = int(rng.group(2)) if rng.group(2) else len(data) - 1
            end = min(end, len(data) - 1)
            self.reply(206, body=data[start:end + 1], headers=[
                ("Accept-Ranges", "bytes"), ("Content-Range", f"bytes {start}-{end}/{len(data)}")])

        def handle_any(self, method):
            u = urlsplit(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            fake.auth.append(self.headers.get("Authorization"))
            fake.requests.append((method, u.path))
            p = u.path
            # --- TorBox ---
            if p.startswith("/v1/api/"):
                p = p[len("/v1/api"):]
                if p != "/torrents/requestdl" and self.headers.get("Authorization") != "Bearer tb-key":
                    return self.reply(401, {"success": False, "error": "BAD_TOKEN", "detail": "bad token"})
                if p == "/user/me":
                    return self.reply(200, {"success": True, "data": {"plan": 0}})
                if p == "/torrents/createtorrent":
                    raw = self.body().decode()
                    fake.added.append(re.search(r'name="magnet"\r\n\r\n(.*?)\r\n', raw).group(1))
                    return self.reply(200, fake.create_reply or {"success": True, "data": {"torrent_id": 99}})
                if p == "/torrents/mylist" and "id" not in q:
                    return self.reply(200, {"success": True, "data": fake.existing})
                if p == "/torrents/mylist":
                    done = fake.status_done()
                    return self.reply(200, {"success": True, "data": {
                        "id": 99, "name": "Some Film", "download_state": "completed" if done else "downloading",
                        "progress": 1 if done else 0.4 + 0.01 * fake.polls, "download_speed": 5 * 1048576, "eta": 30,
                        "download_finished": done, "download_present": done,
                        "files": [{"id": i, "name": n, "short_name": n.rsplit("/", 1)[-1],
                                   "size": fake.sizes.get(i, len(d))}
                                  for i, (n, d) in fake.files.items()]}})
                if p == "/torrents/requestdl":
                    assert q["token"] == "tb-key" and q["torrent_id"] == "99"
                    base = f"http://127.0.0.1:{self.server.server_port}"
                    return self.reply(200, {"success": True, "data": f"{base}/cdn/{q['file_id']}?sig=x"})
                if p == "/torrents/controltorrent":
                    fake.deleted.append(json.loads(self.body()))
                    return self.reply(200, {"success": True, "data": None})
                if p.startswith("/queued/"):
                    fake.deleted.append(json.loads(self.body()))
                    return self.reply(200, {"success": True})
                return self.reply(404, {"success": False, "error": "ENDPOINT_NOT_FOUND"})
            if p.startswith("/cdn/"):
                return self.file(int(p.rsplit("/", 1)[1]))
            # --- rqbit, under /rq (as behind a reverse proxy) ---
            if p.startswith("/rq/"):
                want = "Basic " + base64.b64encode(b"me:pw").decode()
                if self.headers.get("Authorization") != want:
                    return self.reply(401, body=b"unauthorized")
                p = p[len("/rq"):]
                # rqbit takes its id or the info hash
                p = re.sub(r"^/torrents/(3|" + "c" * 40 + r")(?=/|$)", "/torrents/3", p)
                details = {"name": "Some Film", "files": [
                    {"name": n.rsplit("/", 1)[-1], "components": n.split("/")[1:], "length": len(d), "included": True}
                    for _, (n, d) in sorted(fake.files.items())]}
                if p == "/torrents" and method == "GET":
                    return self.reply(200, {"torrents": []})
                if p == "/torrents/3" and not fake.rq_has:
                    return self.reply(404, {"human_readable": "torrent not found"})
                if p == "/torrents" and method == "POST":
                    fake.rq_has = True
                    fake.add_query = q
                    body = self.body().decode()
                    threading.Event().wait(fake.add_delay)
                    fake.added.append(body)
                    return self.reply(200, {"id": 3, "details": details})
                if p == "/torrents/3/stats/v1":
                    done = fake.status_done()
                    total = sum(len(d) for _, d in fake.files.values())
                    return self.reply(200, {
                        "state": "live", "finished": done, "error": None, "total_bytes": total,
                        "progress_bytes": total if done else fake.polls * 1000,
                        "live": None if done else {"download_speed": {"mbps": 2.0, "human_readable": "2.00 MiB/s"},
                                                   "time_remaining": {"human_readable": "1m"}}})
                if p == "/torrents/3":
                    return self.reply(200, details)
                m = re.match(r"/torrents/3/stream/(\d+)$", p)
                if m:
                    return self.file(int(m.group(1)))
                if p == "/torrents/3/delete":
                    fake.deleted.append(3)
                    return self.reply(200, {})
            return self.reply(404, body=b"not found")

        def do_GET(self):
            self.handle_any("GET")

        def do_POST(self):
            self.handle_any("POST")

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    srv = serve(f)
    f.base = f"http://127.0.0.1:{srv.server_port}"
    monkeypatch.setattr(gh, "TORBOX_API", f.base + "/v1/api")
    yield f
    srv.shutdown()


def cloud_job(provider):
    job = {"id": "abcdef123456", "kind": "torrent", "url": MAGNET, "title": "Some Film", "cloud": provider,
           "status": "running", "percent": None, "speed": "", "eta": "", "file": None, "error": None}
    gh.write_job(job, final=True)
    return job


def use_torbox(key="tb-key"):
    gh.cmd_cloud({"action": "set", "provider": "torbox", "torbox_key": key})


def use_rqbit(fake, pw="pw"):
    gh.cmd_cloud({"action": "set", "provider": "rqbit", "rqbit_url": fake.base + "/rq/", "rqbit_user": "me",
                  "rqbit_pass": pw})


# ---------- whole cloud jobs ----------

@needs_aria2
def test_torbox_job_end_to_end(fake):
    use_torbox()
    job = cloud_job("torbox")
    assert gh.run_cloud(job, gh.Stop()) == (0, [])
    assert fake.added == [MAGNET]
    folder = gh.OUT_DIR / "Some Film"
    assert job["file"] == str(folder)
    assert (folder / "Some Film.mp4").read_bytes() == fake.files[0][1]
    assert (folder / "Subs" / "en.srt").read_bytes() == fake.files[1][1]
    assert fake.deleted == [{"torrent_id": 99, "operation": "delete"}] and job["cloud_ref"] is None
    assert sorted(job["cloud_files"]) == ["0", "1"]
    # no aria2 input file (with its links) left behind
    assert not list(gh.COOKIES_DIR.glob("*.cloud"))
    # the CDN link never carried the API key in a header
    assert "tb-key" not in json.dumps(job)


@needs_aria2
def test_rqbit_job_end_to_end_with_one_file(fake):
    del fake.files[1]
    use_rqbit(fake)
    job = cloud_job("rqbit")
    assert gh.run_cloud(job, gh.Stop()) == (0, [])
    assert fake.added == [MAGNET]
    assert job["file"] == str(gh.OUT_DIR / "Some Film.mp4")
    assert Path(job["file"]).read_bytes() == fake.files[0][1]
    assert fake.deleted == [3]
    assert job["cloud_ref"] is None
    assert fake.add_query == {"overwrite": "true", "timeout_ms": str(gh.CLOUD_STALL * 1000)}
    # everything after the add went by info hash
    assert any(p == "/rq/torrents/" + "c" * 40 + "/stats/v1" for _, p in fake.requests)
    # the password reached aria2 (the stream answered) without being in the job record
    assert "pw" not in json.dumps(job).replace("pwd", "")


@needs_aria2
def test_whole_worker_marks_it_done(fake):
    use_torbox()
    job = cloud_job("torbox")
    job["status"] = "queued"
    gh.write_job(job, final=True)
    assert gh.run_worker(str(gh.job_path(job["id"]))) == 0
    done = gh.read_job(gh.job_path(job["id"]))
    assert done["status"] == "done" and done["percent"] == 100.0 and done["error"] is None
    assert Path(done["file"]).is_dir()


def test_refused_torrent_goes_peer_to_peer(fake):
    use_torbox()
    fake.create_reply = {"success": False, "error": "DOWNLOAD_TOO_LARGE", "detail": "Too large for your plan."}
    job = cloud_job("torbox")
    assert gh.run_cloud(job, gh.Stop()) is None
    assert job["cloud"] is None and not job.get("cloud_ref")
    assert job["note"] == "TorBox: Too large for your plan. Downloading peer-to-peer instead."
    assert gh.read_job(gh.job_path(job["id"]))["cloud"] is None  # a resume stays peer-to-peer


def test_full_slots_remove_the_queued_entry(fake):
    use_torbox()
    fake.create_reply = {"success": True, "data": {"queued_id": 5}}
    job = cloud_job("torbox")
    assert gh.run_cloud(job, gh.Stop()) is None
    assert {"queued_id": 5, "operation": "delete"} in fake.deleted
    assert "slots are busy" in job["note"]


def test_wrong_key_goes_peer_to_peer_and_says_so(fake):
    use_torbox("wrong")
    job = cloud_job("torbox")
    assert gh.run_cloud(job, gh.Stop()) is None
    assert "didn't accept the API key" in job["note"]


def test_wrong_password_on_test(fake):
    use_rqbit(fake, pw="nope")
    r = gh.cmd_cloud({"action": "test"})
    assert not r["ok"] and "username or password" in r["error"]
    use_rqbit(fake)
    assert gh.cmd_cloud({"action": "test"}) == {"ok": True, "info": "Connected to your server."}
    use_torbox()
    assert gh.cmd_cloud({"action": "test"})["ok"]


def test_unreachable_service_on_test():
    gh.cmd_cloud({"action": "set", "provider": "rqbit", "rqbit_url": "http://127.0.0.1:9"})
    r = gh.cmd_cloud({"action": "test"})
    assert not r["ok"] and "couldn't reach 127.0.0.1" in r["error"]


def test_stuck_in_the_cloud_goes_peer_to_peer(fake, monkeypatch):
    monkeypatch.setattr(gh, "CLOUD_STALL", 0.3)
    use_torbox()
    fake.stuck = True
    fake.polls = 10**6  # progress stays at the same value
    job = cloud_job("torbox")
    assert gh.run_cloud(job, gh.Stop()) is None
    assert "No progress in TorBox" in job["note"]
    assert fake.deleted == [{"torrent_id": 99, "operation": "delete"}]


def test_pause_keeps_the_cloud_copy(fake):
    use_torbox()
    job = cloud_job("torbox")
    stop = gh.Stop()
    fake.stuck = True
    threading.Timer(0.3, lambda: setattr(stop, "paused", True)).start()
    assert gh.run_cloud(job, stop) == (1, [])
    assert job["cloud_ref"] == {"id": 99, "via": "torbox"} and job["cloud_added"] and fake.deleted == []
    assert job["speed"].startswith("In TorBox")


def test_cancel_removes_the_cloud_copy(fake):
    use_torbox()
    job = cloud_job("torbox")
    stop = gh.Stop()
    fake.stuck = True
    threading.Timer(0.3, lambda: setattr(stop, "cancelled", True)).start()
    assert gh.run_cloud(job, stop) == (1, [])
    assert job["cloud_ref"] is None and fake.deleted == [{"torrent_id": 99, "operation": "delete"}]


@pytest.fixture
def inline_forget(monkeypatch):
    """forget_later() starts a background process; run it here instead."""
    started = []
    monkeypatch.setattr(gh, "spawn_detached", lambda extra: started.append(extra) or gh.run_forget())
    return started


def test_cancel_of_a_paused_job_removes_the_cloud_copy(fake, inline_forget):
    use_torbox()
    job = cloud_job("torbox")
    job.update(status="paused", cloud_ref={"id": 99, "via": "torbox"}, pid=None)
    gh.write_job(job, final=True)
    assert gh.cmd_cancel({"id": job["id"]})["ok"]
    after = gh.read_job(gh.job_path(job["id"]))
    assert after["status"] == "cancelled" and after["cloud_ref"] is None
    assert fake.deleted == [{"torrent_id": 99, "operation": "delete"}]


@needs_aria2
def test_resume_skips_files_already_fetched(fake):
    use_torbox()
    job = cloud_job("torbox")
    first = gh.OUT_DIR / "Some Film" / "Some Film.mp4"
    first.parent.mkdir(parents=True)
    first.write_bytes(fake.files[0][1])
    job.update(cloud_ref={"id": 99, "via": "torbox"}, cloud_added=True,
               cloud_files={"0": [str(first), len(fake.files[0][1])]},
               cloud_dir=str(gh.OUT_DIR / "Some Film"))
    fake.polls_until_done = 0
    assert gh.run_cloud(job, gh.Stop()) == (0, [])
    assert fake.added == []  # not handed over again
    assert not (first.parent / "Some Film.1.mp4").exists()  # not fetched a second time
    assert (gh.OUT_DIR / "Some Film" / "Subs" / "en.srt").exists()
    assert sum(1 for m, p in fake.requests if p.startswith("/cdn/0")) == 0


def test_status_survives_a_short_outage(fake, monkeypatch):
    use_torbox()
    job = cloud_job("torbox")
    calls = {"n": 0}
    real = gh.TorBox.status

    def flaky(self, ref):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise gh.CloudError("couldn't reach api.torbox.app (timed out)")
        raise gh.CloudGone("TorBox no longer has this torrent")
    monkeypatch.setattr(gh.TorBox, "status", flaky)
    assert gh.run_cloud(job, gh.Stop()) is None
    assert calls["n"] == 3 and "no longer has" in job["note"]
    monkeypatch.setattr(gh.TorBox, "status", real)


@needs_aria2
def test_failed_fetch_is_an_error_that_retry_continues(fake):
    use_torbox()
    del fake.files[1]
    job = cloud_job("torbox")
    fake.files[0] = ("Some Film.mp4", fake.files[0][1])
    real_link = gh.TorBox.link
    gh.TorBox.link = lambda self, ref, fid: (fake.base + "/cdn-missing/0", {})
    try:
        rc, tail = gh.run_cloud(job, gh.Stop())
    finally:
        gh.TorBox.link = real_link
    assert rc != 0 and job["cloud_error"].startswith("Fetching from TorBox failed: ")
    assert "not found" in job["cloud_error"].lower() and "://" not in job["cloud_error"]
    assert "If there are any errors" not in job["cloud_error"]
    assert job["cloud_ref"] == {"id": 99, "via": "torbox"} and fake.deleted == []  # kept for Retry
    gh.finish_job(job, gh.Stop(), rc, tail)
    assert job["status"] == "error" and job["error"].startswith("Fetching from TorBox failed")
    assert "cloud_error" not in job
    # Retry: the link works again, and the job carries on
    job.update(status="running", error=None)
    assert gh.run_cloud(job, gh.Stop()) == (0, [])
    assert Path(job["file"]).read_bytes() == fake.files[0][1] and fake.added == [MAGNET]


def test_clear_removes_what_a_failed_job_left_in_the_cloud(fake, inline_forget):
    use_torbox()
    job = cloud_job("torbox")
    job.update(status="error", cloud_ref={"id": 99, "via": "torbox"})
    gh.write_job(job, final=True)
    assert gh.cmd_clear({})["cleared"] == 1
    assert fake.deleted == [{"torrent_id": 99, "operation": "delete"}]
    assert inline_forget and not list(gh.COOKIES_DIR.glob("forget-*"))  # its list is gone too


def test_start_records_the_cloud(fake, monkeypatch):
    monkeypatch.setattr(gh, "spawn_worker", lambda job: None)
    monkeypatch.setattr(gh, "which", lambda t: "/usr/bin/" + t)
    use_torbox()
    r = gh.cmd_start({"kind": "torrent", "url": MAGNET})
    assert gh.read_job(gh.job_path(r["id"]))["cloud"] == "torbox"
    r = gh.cmd_start({"kind": "torrent", "url": "https://example.com/x.torrent"})
    assert gh.read_job(gh.job_path(r["id"]))["cloud"] is None


@pytest.mark.parametrize("bps,text", [(0, "0B/s"), (512, "512B/s"), (5 * 1048576, "5.0MiB/s"), (None, "")])
def test_human_rate(bps, text):
    assert gh.human_rate(bps) == text


@pytest.mark.parametrize("s,text", [(30, "30s"), (95, "1m35s"), (3700, "1h01m"), (0, ""), (None, ""), (8640000, "")])
def test_human_eta(s, text):
    assert gh.human_eta(s) == text


@pytest.mark.parametrize("magnet,h", [
    ("magnet:?xt=urn:btih:" + "AB" * 20 + "&dn=x", "ab" * 20),
    ("magnet:?dn=x&xt=urn:btih:" + "MFRGGZDFMZTWQ2LKNNWG23TPOBYXE43U", "6162636465666768696a6b6c6d6e6f7071727374"),
    ("magnet:?xt=urn:btmh:1220" + "b" * 64, None),
    ("magnet:?xt=urn:btih:" + "z" * 40, None),
])
def test_magnet_hash(magnet, h):
    assert gh.magnet_hash(magnet) == h


def test_pause_while_rqbit_fetches_metadata(fake):
    """rqbit answers the add only once it has the metadata; Pause must not wait for that."""
    import time
    use_rqbit(fake)
    fake.add_delay = 5
    job = cloud_job("rqbit")
    stop = gh.Stop()
    threading.Timer(0.3, lambda: setattr(stop, "paused", True)).start()
    t = time.time()
    assert gh.run_cloud(job, stop) == (1, [])
    assert time.time() - t < 2
    # the hash is known already, and the add isn't confirmed: a resume adds it again
    assert job["cloud_ref"] == {"id": "c" * 40, "via": "rqbit"} and not job.get("cloud_added")
    assert gh.read_job(gh.job_path(job["id"]))["cloud_ref"] == {"id": "c" * 40, "via": "rqbit"}


@needs_aria2
def test_resume_after_pause_during_add_adds_again(fake):
    use_rqbit(fake)
    job = cloud_job("rqbit")
    job.update(cloud_ref={"id": "c" * 40, "via": "rqbit"}, cloud_added=False)
    fake.rq_has = True  # the paused add finished on the server meanwhile
    assert gh.run_cloud(job, gh.Stop()) == (0, [])
    assert fake.added == [MAGNET]
    assert fake.deleted == [3]  # still Grab's own copy, so it's removed


def test_rqbit_lost_the_torrent(fake, monkeypatch):
    use_rqbit(fake)
    job = cloud_job("rqbit")
    job.update(cloud_ref={"id": 12345, "via": "rqbit"}, cloud_added=True)
    assert gh.run_cloud(job, gh.Stop()) is None
    assert "no longer has" in job["note"]



# ---------- found in review ----------

def test_aria2_closed_from_outside_is_not_done(fake, monkeypatch):
    """aria2 can end with 0 without the whole file (closed by an update or Task
    Manager): without its "Download complete" the file doesn't count."""
    use_torbox()
    del fake.files[1]
    monkeypatch.setattr(gh, "cloud_fetch_file", lambda *a: (0, [], None))
    job = cloud_job("torbox")
    rc, _ = gh.run_cloud(job, gh.Stop())
    assert rc != 0 and "stopped before the file was complete" in job["cloud_error"]
    assert job["cloud_ref"] and fake.deleted == [] and not job.get("cloud_files")


@needs_aria2
def test_service_size_differing_is_logged_not_fetched_forever(fake):
    """TorBox's figure can differ from what its server sends; aria2 checked the
    real length, so it counts, and a Retry doesn't fetch x.1, x.2..."""
    use_torbox()
    del fake.files[1]
    fake.sizes[0] = len(fake.files[0][1]) + 1000
    job = cloud_job("torbox")
    assert gh.run_cloud(job, gh.Stop()) == (0, [])
    assert "said" in gh.LOG.read_text()
    job.update(cloud_ref=None, cloud_added=False)
    fake.polls = 0
    assert gh.run_cloud(job, gh.Stop()) == (0, [])
    assert sorted(p.name for p in gh.OUT_DIR.iterdir()) == ["Some Film.mp4"]


def test_a_removal_that_fails_stays_queued(fake, monkeypatch, inline_forget):
    use_torbox()
    job = cloud_job("torbox")
    job.update(status="paused", cloud_ref={"id": 99, "via": "torbox"}, pid=None)
    gh.write_job(job, final=True)
    real = gh.TorBox.delete

    def down(self, ref):
        raise gh.CloudError("couldn't reach api.torbox.app")
    monkeypatch.setattr(gh.TorBox, "delete", down)
    assert gh.cmd_cancel({"id": job["id"]})["ok"]
    assert gh.forget_pending(job["id"])  # still queued
    monkeypatch.setattr(gh.TorBox, "delete", real)
    assert gh.cmd_clear({})["cleared"] == 1  # Clear tries the queue again
    assert fake.deleted == [{"torrent_id": 99, "operation": "delete"}]
    assert not gh.forget_pending(job["id"])


def test_retry_waits_for_the_old_copy_to_go(fake, monkeypatch):
    """Cancel then a quick Retry: the lookup must not find the copy being removed."""
    import time
    use_torbox()
    job = cloud_job("torbox")
    gh.COOKIES_DIR.mkdir(parents=True)
    pending = gh.forget_path(job["id"])
    pending.write_text("{}")
    threading.Timer(0.5, lambda: pending.unlink()).start()
    fake.existing = []
    seen = []
    real_find = gh.TorBox.find
    monkeypatch.setattr(gh.TorBox, "find", lambda self, m: seen.append(gh.forget_pending(job["id"])) or real_find(self, m))
    stop = gh.Stop()
    threading.Timer(1.5, lambda: setattr(stop, "paused", True)).start()
    t = time.time()
    gh.run_cloud(job, stop)
    assert seen == [False] and time.time() - t >= 0.5


def test_torbox_find_pages_through_the_account(fake, monkeypatch):
    use_torbox()
    calls = []

    def call(self, method, path, query=None, form=None, body=None):
        calls.append(query["offset"])
        if query["offset"] == 0:
            return [{"id": i, "hash": "0" * 40} for i in range(1000)]
        return [{"id": 7, "hash": "c" * 40}]
    monkeypatch.setattr(gh.TorBox, "call", call)
    assert gh.TorBox("k").find(MAGNET) == {"id": 7, "ours": False}
    assert calls == [0, 1000]


@needs_aria2
def test_retry_fetches_again_what_is_missing_from_disk(fake):
    use_torbox()
    job = cloud_job("torbox")
    assert gh.run_cloud(job, gh.Stop()) == (0, [])
    shutil.rmtree(gh.OUT_DIR / "Some Film")
    fake.deleted.clear()
    fake.polls = 0
    job.update(cloud_ref=None, cloud_added=False)  # as after a cancel
    assert gh.run_cloud(job, gh.Stop()) == (0, [])
    assert (gh.OUT_DIR / "Some Film" / "Some Film.mp4").read_bytes() == fake.files[0][1]


def test_an_odd_answer_is_an_error_not_a_crash(fake):
    use_torbox()
    fake.sizes[0] = "lots"
    job = cloud_job("torbox")
    rc, tail = gh.run_cloud(job, gh.Stop())
    assert rc == 1 and job["cloud_error"].startswith("Cloud download failed")
    gh.finish_job(job, gh.Stop(), rc, tail)
    assert job["status"] == "error"


def test_unreachable_for_long_goes_peer_to_peer(fake, monkeypatch):
    monkeypatch.setattr(gh, "CLOUD_UNREACHABLE", 0.3)
    use_torbox()
    job = cloud_job("torbox")

    def down(self, ref):
        raise gh.CloudError("couldn't reach api.torbox.app (timed out)")
    monkeypatch.setattr(gh.TorBox, "status", down)
    assert gh.run_cloud(job, gh.Stop()) is None
    assert "couldn't reach" in job["note"]


def test_a_failed_removal_keeps_the_reference(fake, monkeypatch):
    use_torbox()
    job = cloud_job("torbox")
    job["cloud_ref"] = {"id": 99, "via": "torbox"}

    def down(self, ref):
        raise gh.CloudError("couldn't reach api.torbox.app")
    monkeypatch.setattr(gh.TorBox, "delete", down)
    assert gh.cloud_forget(job) is False and job["cloud_ref"] == {"id": 99, "via": "torbox"}


@needs_aria2
def test_torbox_copy_the_user_already_had_is_left_there(fake):
    use_torbox()
    fake.existing = [{"id": 99, "hash": "C" * 40, "name": "Some Film"}]
    job = cloud_job("torbox")
    assert gh.run_cloud(job, gh.Stop()) == (0, [])
    assert fake.added == [] and fake.deleted == []
    assert (gh.OUT_DIR / "Some Film" / "Some Film.mp4").exists()


@needs_aria2
def test_rqbit_copy_the_user_already_had_is_left_there(fake):
    use_rqbit(fake)
    fake.rq_has = True
    job = cloud_job("rqbit")
    assert gh.run_cloud(job, gh.Stop()) == (0, [])
    assert fake.added == [] and fake.deleted == []


def test_rqbit_test_with_a_wrong_address(fake):
    gh.cmd_cloud({"action": "set", "provider": "rqbit", "rqbit_url": fake.base + "/nothing-here"})
    r = gh.cmd_cloud({"action": "test"})
    assert not r["ok"] and "isn't an rqbit server" in r["error"]


def test_password_keeps_its_spaces():
    gh.cmd_cloud({"action": "set", "provider": "rqbit", "rqbit_url": "https://t.example", "rqbit_pass": " p w "})
    assert gh.read_cloud()["rqbit_pass"] == " p w "


@pytest.mark.parametrize("name,out", [
    ("CON", "_CON"), ("nul.txt", "_nul.txt"), ("com1.mkv", "_com1.mkv"), ("console.txt", "console.txt"),
    ("CONIN$", "_CONIN$"), ("com\u00b9.txt", "_com\u00b9.txt"),
    ("a" * 200 + ".mkv", "a" * 140 + ".mkv"), ("b" * 200, "b" * 150), (" .. ", "file"),
])
def test_safe_part(name, out):
    assert gh.safe_part(name) == out


def test_no_links():
    assert gh.no_links("failed URI=https://cdn.example/x?token=s3cret now") == "failed <link> now"


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
def test_real_pause_resume_and_cancel_of_a_worker(fake, state, tmp_path):
    """The worker as its own process: Pause (SIGUSR1) and Cancel (SIGTERM to its
    group) while it waits on the cloud, and the cloud copy removed on Cancel."""
    import subprocess
    import time

    use_rqbit(fake)
    fake.stuck = True
    job = cloud_job("rqbit")
    job["status"] = "queued"
    gh.write_job(job, final=True)
    env = dict(os.environ, XDG_STATE_HOME=str(tmp_path / "xdg"), GRAB_OUT_DIR=str(gh.OUT_DIR))
    # the worker finds its state where this test keeps it
    (tmp_path / "xdg").mkdir()
    os.symlink(state, tmp_path / "xdg" / "grab")
    script = str(Path(gh.__file__).resolve())

    def start():
        return subprocess.Popen([sys.executable, script, "--worker", str(gh.job_path(job["id"]))],
                                env=env, start_new_session=True)

    def wait_for(pred, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            j = gh.read_job(gh.job_path(job["id"]))
            if j and pred(j):
                return j
            time.sleep(0.1)
        raise AssertionError(f"timed out; job is {gh.read_job(gh.job_path(job['id']))}")

    proc = start()
    j = wait_for(lambda j: j["status"] == "running" and str(j.get("speed", "")).startswith("In your server"))
    gh.request_stop(j, "pause")
    j = wait_for(lambda j: j["status"] == "paused")
    assert proc.wait(10) == 0 and j["cloud_ref"]["id"] == "c" * 40 and fake.deleted == []

    j.update(status="queued", pid=None)  # what Resume does: mark it, then a worker
    gh.write_job(j, final=True)
    proc = start()
    j = wait_for(lambda j: j["status"] == "running" and str(j.get("speed", "")).startswith("In your server"))
    assert fake.added == [MAGNET]  # not added a second time
    gh.request_stop(j, "cancel")
    j = wait_for(lambda j: j["status"] == "cancelled")
    proc.wait(10)
    assert fake.deleted == [3] and j["cloud_ref"] is None


def test_a_removal_that_can_never_work_is_given_up(fake, monkeypatch, inline_forget):
    use_torbox()
    monkeypatch.setattr(gh, "FORGET_TRIES", 3)

    def down(self, ref):
        raise gh.CloudError("TorBox didn't accept the API key.")
    monkeypatch.setattr(gh.TorBox, "delete", down)
    job = cloud_job("torbox")
    job.update(status="error", cloud_ref={"id": 99, "via": "torbox"})
    gh.write_job(job, final=True)
    gh.cmd_clear({})
    assert gh.forget_pending(job["id"])
    gh.run_forget()
    assert gh.forget_pending(job["id"])
    gh.run_forget()
    assert not gh.forget_pending(job["id"])
    assert "gave up removing it" in gh.LOG.read_text()


def test_torbox_not_found_counts_as_gone(fake):
    fake.create_reply = None
    tb = gh.TorBox("tb-key")
    # the stand-in answers 404 for an unknown endpoint, as TorBox does
    with pytest.raises(gh.CloudGone):
        tb.call("POST", "/torrents/nothing")
