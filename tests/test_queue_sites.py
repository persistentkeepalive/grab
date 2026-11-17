"""The download queue, and links to a site's page rather than the file
(Google Drive, MediaFire, and any server answering with a web page)."""
import http.server
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "host"))
import grab_host as gh  # noqa: E402


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    st = tmp_path / "state"
    for name, value in {
        "STATE_DIR": st, "JOBS_DIR": st / "jobs", "COOKIES_DIR": st / "cookies", "LOG": st / "host.log",
        "CLOUD_PATH": st / "cloud.json", "SETTINGS_PATH": st / "settings.json",
        "QUEUE_LOCK": st / "queue.lock", "OUT_DIR": tmp_path / "out",
    }.items():
        monkeypatch.setattr(gh, name, value)
    return st


@pytest.fixture
def spawned(monkeypatch):
    """Workers 'started' (not really): their job ids, in order."""
    ids = []
    monkeypatch.setattr(gh, "spawn_worker", lambda job: ids.append(job["id"]))
    return ids


def new_job(n, **kw):
    job = {"id": f"{n:012x}", "kind": "file", "url": f"https://example.com/{n}.bin", "page": None,
           "title": "", "cookies": "", "cloud": None, "status": "queued", "percent": None, "speed": "",
           "eta": "", "file": None, "error": None, "pid": None, "started": time.time(),
           "queued_at": time.time() + n / 1000, "ended": None}
    job.update(kw)
    return job


def on_disk(job_id):
    return gh.read_job(gh.job_path(job_id))


def set_parallel(n):
    assert gh.cmd_queue({"parallel": n}) == {"ok": True, "parallel": n}


# ---------- the queue ----------

def test_only_the_limit_starts_and_the_rest_wait(spawned):
    set_parallel(2)
    for n in (1, 2, 3):
        gh.enqueue(new_job(n))
    assert spawned == [f"{1:012x}", f"{2:012x}"]
    assert on_disk(f"{3:012x}")["waiting"] is True
    assert not on_disk(f"{1:012x}")["waiting"]


def test_a_finished_download_starts_the_oldest_waiting_one(spawned):
    set_parallel(1)
    for n in (1, 2, 3):
        gh.enqueue(new_job(n))
    assert spawned == [f"{1:012x}"]
    first = on_disk(f"{1:012x}")
    first["status"] = "done"
    gh.write_job(first, final=True)
    gh.start_waiting()
    assert spawned == [f"{1:012x}", f"{2:012x}"]


def test_the_default_is_three_and_zero_is_no_limit(spawned):
    assert gh.cmd_queue({}) == {"ok": True, "parallel": 3}
    for n in range(1, 6):
        gh.enqueue(new_job(n))
    assert len(spawned) == 3
    set_parallel(0)  # raising the limit starts the waiting ones at once
    assert len(spawned) == 5


@pytest.mark.parametrize("bad", [-1, 11, "3", True, 2.5, None])
def test_the_setting_is_checked(bad):
    res = gh.cmd_queue({"parallel": bad})
    assert res["ok"] is False and not gh.SETTINGS_PATH.exists()


def test_a_broken_settings_file_means_the_default(state):
    state.mkdir(parents=True)
    for text in ("{not json", "[]", '{"parallel": 99}', '{"parallel": true}'):
        gh.SETTINGS_PATH.write_text(text)
        assert gh.parallel_limit() == 3


def test_a_dead_worker_frees_its_slot_after_the_grace_time(spawned):
    set_parallel(1)
    gone = new_job(1, status="running", waiting=False, pid=None, queued_at=time.time() - 60)
    gh.write_job(gone, final=True)
    gh.enqueue(new_job(2))
    assert spawned == [f"{2:012x}"]


def test_a_just_spawned_worker_holds_its_slot(spawned):
    set_parallel(1)
    gh.write_job(new_job(1, waiting=False, pid=None, queued_at=time.time()), final=True)
    gh.enqueue(new_job(2))
    assert spawned == []


def test_paused_and_finished_jobs_hold_no_slot(spawned):
    set_parallel(1)
    gh.write_job(new_job(1, status="paused"), final=True)
    gh.write_job(new_job(2, status="error"), final=True)
    gh.enqueue(new_job(3))
    assert spawned == [f"{3:012x}"]


def test_cancelling_a_waiting_job(spawned):
    set_parallel(1)
    gh.enqueue(new_job(1))
    gh.enqueue(new_job(2))
    assert gh.cmd_cancel({"id": f"{2:012x}"}) == {"ok": True}
    j = on_disk(f"{2:012x}")
    assert j["status"] == "cancelled" and j["waiting"] is False
    first = on_disk(f"{1:012x}")
    first["status"] = "done"
    gh.write_job(first, final=True)
    gh.start_waiting()
    assert spawned == [f"{1:012x}"]  # the cancelled one never starts


def test_resume_of_a_waiting_job_keeps_its_place(spawned):
    set_parallel(1)
    gh.enqueue(new_job(1))
    gh.enqueue(new_job(2))
    before = on_disk(f"{2:012x}")
    assert gh.cmd_resume({"id": f"{2:012x}"}) == {"ok": True}
    assert on_disk(f"{2:012x}") == before and spawned == [f"{1:012x}"]


def test_resume_waits_its_turn_too(spawned):
    set_parallel(1)
    gh.enqueue(new_job(1))
    gh.write_job(new_job(2, status="paused"), final=True)
    gh.cmd_resume({"id": f"{2:012x}"})
    assert spawned == [f"{1:012x}"] and on_disk(f"{2:012x}")["waiting"] is True


def test_the_list_never_calls_a_waiting_job_dead_and_starts_it_when_it_can(spawned):
    set_parallel(1)
    gh.write_job(new_job(1, waiting=True, queued_at=time.time() - 3600), final=True)
    gh.write_job(new_job(2, status="running", waiting=False, queued_at=time.time() - 3600), final=True)
    jobs = {j["id"]: j for j in gh.cmd_list({})["jobs"]}
    assert jobs[f"{1:012x}"]["status"] == "queued"  # not "worker stopped unexpectedly"
    assert jobs[f"{2:012x}"]["status"] == "error"   # that one really did stop
    assert spawned == [f"{1:012x}"]                 # its slot was free


def test_a_worker_never_runs_a_job_that_isnt_its_turn(state):
    for n, kw in ((1, {"waiting": True}), (2, {"status": "cancelled"})):
        job = new_job(n, **kw)
        gh.write_job(job, final=True)
        assert gh.run_worker(gh.job_path(job["id"])) == 0
        assert on_disk(job["id"]) == job


def test_a_stale_lock_is_taken_over(spawned, state, monkeypatch):
    state.mkdir(parents=True)
    gh.QUEUE_LOCK.touch()
    old = time.time() - 60
    os.utime(gh.QUEUE_LOCK, (old, old))
    t = time.time()
    gh.enqueue(new_job(1))
    assert spawned == [f"{1:012x}"] and time.time() - t < 2 and not gh.QUEUE_LOCK.exists()


def test_a_held_lock_is_waited_for_and_nothing_starts_without_it(spawned, state, monkeypatch):
    monkeypatch.setattr(gh.queue_lock, "WAIT", 0.3)
    state.mkdir(parents=True)
    gh.QUEUE_LOCK.touch()  # fresh: someone holds it (and never lets go)
    gh.enqueue(new_job(1))
    # its holder (or the next list) starts it: never from a list read without the lock
    assert spawned == [] and gh.QUEUE_LOCK.exists()  # not ours to remove
    assert "queue lock busy" in gh.LOG.read_text()
    old = time.time() - 60
    os.utime(gh.QUEUE_LOCK, (old, old))  # its holder died
    gh.cmd_list({})
    assert spawned == [f"{1:012x}"]


def test_the_lock_never_spins_for_ever(state, monkeypatch):
    monkeypatch.setattr(gh.queue_lock, "WAIT", 0.3)
    real_open = os.open

    def refuse(path, *a, **kw):
        if Path(path) == gh.QUEUE_LOCK:
            raise PermissionError(13, "denied")  # and there's no file to stat
        return real_open(path, *a, **kw)
    monkeypatch.setattr(gh.os, "open", refuse)
    t = time.time()
    with gh.queue_lock() as lock:
        assert not lock.held
    assert time.time() - t < 2


def test_a_worker_without_the_lock_doesnt_start(state, monkeypatch):
    monkeypatch.setattr(gh.queue_lock, "WAIT", 0.3)
    job = new_job(1, waiting=False)
    gh.write_job(job, final=True)
    gh.QUEUE_LOCK.touch()  # held, fresh
    assert gh.run_worker(gh.job_path(job["id"])) == 0
    assert on_disk(job["id"]) == job


def test_a_failed_set_aside_says_where_the_page_is(web, monkeypatch):
    base, _ = web
    gh.OUT_DIR.mkdir(parents=True)
    monkeypatch.setattr(gh, "set_aside_page", lambda path: None)
    job = new_job(11, url=base + "/page.zip")
    rc, _ = gh.run_downloader(job, gh.Stop())
    assert rc == 1 and "It's still saved as page.zip, which is that page" in job["site_error"]


def test_a_job_is_run_by_one_worker_only(state, monkeypatch):
    """A second worker for a job that already has a live one leaves it alone."""
    monkeypatch.setattr(gh, "worker_alive", lambda job: job.get("pid") == 4242)
    job = new_job(1, waiting=False, pid=4242)  # queued, its worker alive (just started)
    gh.write_job(job, final=True)
    assert gh.run_worker(gh.job_path(job["id"])) == 0
    assert on_disk(job["id"]) == job


def test_a_worker_ending_starts_the_next(spawned, monkeypatch):
    """The real worker code, with the downloader stood in for."""
    set_parallel(1)
    monkeypatch.setattr(gh, "run_downloader", lambda job, stop: (0, []))
    monkeypatch.setattr(gh, "notify", lambda job: None)
    first = new_job(1, kind="video")  # a video: its yt-dlp update must not hold the slot
    monkeypatch.setattr(gh, "maybe_update_ytdlp", lambda me: spawned.append("update"))
    first["file"] = None
    gh.enqueue(first)
    gh.enqueue(new_job(2))
    assert spawned == [first["id"]]
    gh.run_worker(gh.job_path(first["id"]))
    assert on_disk(first["id"])["status"] == "done"
    assert spawned == [first["id"], f"{2:012x}", "update"]


# ---------- Google Drive and MediaFire links ----------

ID = "1l_5RK28JRL19wpT22B-DY9We3TVXnnQQ"
FILE = f"https://drive.usercontent.google.com/download?id={ID}&export=download&confirm=t"


@pytest.mark.parametrize("url,want", [
    (f"https://drive.google.com/file/d/{ID}/view?usp=sharing", FILE),
    (f"https://drive.google.com/file/d/{ID}", FILE),
    (f"https://drive.google.com/file/u/1/d/{ID}/view", FILE + "&authuser=1"),
    (f"https://drive.google.com/open?id={ID}", FILE),
    (f"https://drive.google.com/uc?id={ID}&export=download", FILE),
    (f"https://docs.google.com/uc?export=download&id={ID}", FILE),
    (f"https://drive.google.com/file/d/{ID}/view?resourcekey=0-abc", FILE + "&resourcekey=0-abc"),
    (f"https://drive.usercontent.google.com/download?id={ID}", FILE),
    (f"https://drive.usercontent.google.com/download?id={ID}&confirm=xyz&uuid=1", None),  # the file already
    (f"https://docs.google.com/document/d/{ID}/edit", f"https://docs.google.com/document/d/{ID}/export?format=docx"),
    (f"https://docs.google.com/spreadsheets/d/{ID}/edit#gid=0",
     f"https://docs.google.com/spreadsheets/d/{ID}/export?format=xlsx"),
    (f"https://docs.google.com/presentation/u/0/d/{ID}/edit?resourcekey=0-k",
     f"https://docs.google.com/presentation/d/{ID}/export?format=pptx&resourcekey=0-k"),
    (f"https://docs.google.com/drawings/d/{ID}/edit", f"https://docs.google.com/drawings/d/{ID}/export/png"),
    (f"https://docs.google.com/forms/d/{ID}/viewform", None),
    ("https://drive.google.com/file/d/short/view", None),
    (f"https://evil.example/file/d/{ID}/view", None),
    (f"https://drive.google.com.evil.example/file/d/{ID}/view", None),
    ("https://example.com/file.zip", None),
    ("not a url", None),
])
def test_drive_links(url, want):
    assert gh.drive_target(url) == want


@pytest.mark.parametrize("url", [
    f"https://drive.google.com/drive/folders/{ID}",
    f"https://drive.google.com/drive/u/0/folders/{ID}?usp=sharing",
    f"https://drive.google.com/drive/mobile/folders/{ID}",
    f"https://drive.google.com/folderview?id={ID}",
])
def test_a_drive_folder_is_refused(url):
    with pytest.raises(gh.SiteError, match="folder"):
        gh.drive_target(url)


KEY = "k4makp2pk726bmb"


@pytest.mark.parametrize("url,want", [
    (f"https://www.mediafire.com/file/{KEY}/Fonts.zip/file", f"https://www.mediafire.com/file/{KEY}"),
    (f"https://mediafire.com/file/{KEY}", f"https://www.mediafire.com/file/{KEY}"),
    (f"http://www.mediafire.com/download/{KEY}/Fonts.zip", f"https://www.mediafire.com/file/{KEY}"),
    (f"https://www.mediafire.com/?{KEY}", f"https://www.mediafire.com/file/{KEY}"),
    # a file address (expires within hours): back to its page, for today's
    (f"https://download850.mediafire.com/TICKET123/{KEY}/Fonts.zip", f"https://www.mediafire.com/file/{KEY}"),
    ("https://www.mediafire.com/", None),
    ("https://www.mediafire.com/help/", None),
    (f"https://mediafire.com.evil.example/file/{KEY}", None),
    (f"https://notmediafire.com/file/{KEY}", None),
    (f"https://www.mediafire.com/file/{KEY}!/x", None),
])
def test_mediafire_links(url, want):
    assert gh.mediafire_page(url) == want


def test_a_mediafire_folder_is_refused():
    with pytest.raises(gh.SiteError, match="folder"):
        gh.mediafire_page(f"https://www.mediafire.com/folder/{KEY}/stuff")


DRIVE_WARNING = f"""<!DOCTYPE html><html><body>
<div class="uc-main"><p>Google Drive can't scan this file for viruses.</p>
<form id="download-form" action="https://drive.usercontent.google.com/download" method="get">
<input type="submit" id="uc-download-link" value="Download anyway"/>
<input type="hidden" name="id" value="{ID}">
<input type="hidden" name="export" value="download">
<input type="hidden" name="confirm" value="t">
<input type="hidden" name="uuid" value="u-u-i-d">
</form></div></body></html>"""

DRIVE_QUOTA = """<html><body><div class="uc-error-caption">Sorry, you can't view or download this file
at this time.</div><p class="uc-error-subcaption">Too many users have viewed or downloaded this file
recently. <a href="#">Learn more</a>.</p></body></html>"""


def fake_site(monkeypatch, answers):
    """site_get() answering from `answers` in order; returns the asked urls."""
    asked = []

    def get(job, url, page=False):
        asked.append(url)
        return answers.pop(0)
    monkeypatch.setattr(gh, "site_get", get)
    return asked


def drive_job():
    return new_job(1, url=f"https://drive.google.com/file/d/{ID}/view")


def test_drive_file_straight_away(monkeypatch):
    asked = fake_site(monkeypatch, [(206, FILE, "application/octet-stream", "")])
    assert gh.site_url(drive_job()) == FILE and asked == [FILE]


def test_drive_virus_warning_form_is_followed(monkeypatch):
    form = f"https://drive.usercontent.google.com/download?id={ID}&export=download&confirm=t&uuid=u-u-i-d"
    asked = fake_site(monkeypatch, [(200, FILE, "text/html; charset=utf-8", DRIVE_WARNING),
                                    (206, form, "application/zip", "")])
    assert gh.site_url(drive_job()) == form and asked == [FILE, form]


def test_drive_asking_for_ever_gives_up(monkeypatch):
    fake_site(monkeypatch, [(200, FILE, "text/html", DRIVE_WARNING)] * 2)
    with pytest.raises(gh.SiteError, match="kept asking"):
        gh.site_url(drive_job())


def test_drive_form_elsewhere_isnt_followed(monkeypatch):
    page = DRIVE_WARNING.replace("https://drive.usercontent.google.com/download", "https://evil.example/dl")
    fake_site(monkeypatch, [(200, FILE, "text/html", page)])
    with pytest.raises(gh.SiteError, match="sent a web page"):
        gh.site_url(drive_job())


def test_drive_says_why(monkeypatch):
    fake_site(monkeypatch, [(200, FILE, "text/html", DRIVE_QUOTA)])
    with pytest.raises(gh.SiteError, match=r"^Google Drive said: Sorry, you can.t view or download this file at this time\. Too many users have viewed or downloaded this file recently\. Learn more\.$"):
        gh.site_url(drive_job())


def test_drive_sign_in_needed(monkeypatch):
    fake_site(monkeypatch, [(200, "https://accounts.google.com/v3/signin/identifier?x=1", "text/html", "<html>")])
    with pytest.raises(gh.SiteError, match="isn't shared with everyone.*This browser"):
        gh.site_url(drive_job())


def test_drive_not_found(monkeypatch):
    fake_site(monkeypatch, [(404, FILE, "text/html", "<html><body>Not found</body></html>")])
    with pytest.raises(gh.SiteError, match="doesn't exist, or isn't shared"):
        gh.site_url(drive_job())


def mf_page(href):
    return f"""<html><body><a class="input popsok" aria-label="Download file"
      href="{href}"   id="downloadButton" rel="nofollow">Download (52KB)</a></body></html>"""


@pytest.mark.parametrize("href,ok", [
    (f"https://download850.mediafire.com/t1/{KEY}/Fonts.zip", True),
    (f"http://download850.mediafire.com/t1/{KEY}/Fonts.zip", False),        # not https
    (f"https://download850.mediafire.com.evil.example/t1/{KEY}/Fonts.zip", False),
    ("https://www.mediafire.com/upgrade/", False),
    ("javascript:void(0)", False),
])
def test_mediafire_button(monkeypatch, href, ok):
    job = new_job(1, url=f"https://www.mediafire.com/file/{KEY}/Fonts.zip/file")
    asked = fake_site(monkeypatch, [(200, f"https://www.mediafire.com/file/{KEY}", "text/html", mf_page(href))])
    if ok:
        assert gh.site_url(job) == href
    else:
        with pytest.raises(gh.SiteError, match="didn't show a download button"):
            gh.site_url(job)
    assert asked == [f"https://www.mediafire.com/file/{KEY}"]


def test_mediafire_gone(monkeypatch):
    fake_site(monkeypatch, [(404, "https://www.mediafire.com/file/x", "text/html", "")])
    with pytest.raises(gh.SiteError, match="doesn't exist"):
        gh.site_url(new_job(1, url=f"https://www.mediafire.com/file/{KEY}"))


def test_other_links_arent_asked_about(monkeypatch):
    asked = fake_site(monkeypatch, [])
    assert gh.site_url(new_job(1)) == "https://example.com/1.bin" and asked == []
    assert gh.site_of("https://example.com/1.bin") is None
    assert gh.site_of(f"https://drive.google.com/file/d/{ID}/view") == "Google Drive"
    assert gh.site_of(f"https://drive.google.com/drive/folders/{ID}") == "Google Drive"
    assert gh.site_of(f"https://www.mediafire.com/folder/{KEY}") == "MediaFire"


# ---------- a web page instead of the file ----------

def test_many_comments_dont_hang_the_check(tmp_path):
    p = tmp_path / "x.xml"
    p.write_bytes(b"<!---->" * 585 + b"x")
    t = time.time()
    assert gh.is_web_page(p) is False
    assert time.time() - t < 0.5


def test_a_page_is_set_aside_without_overwriting(tmp_path):
    p = tmp_path / "a.zip"
    p.write_bytes(b"<html>new")
    (tmp_path / "a.zip.html").write_bytes(b"older")
    assert gh.set_aside_page(p) == tmp_path / "a.zip.1.html"
    assert (tmp_path / "a.zip.html").read_bytes() == b"older" and not p.exists()


def test_drive_empty_file(monkeypatch):
    fake_site(monkeypatch, [(416, FILE, "application/octet-stream", "")])
    assert gh.site_url(drive_job()) == FILE


def test_a_broken_answer_is_a_site_error_not_a_crash(monkeypatch):
    import http.client

    def broken(*a, **kw):
        raise http.client.BadStatusLine("garbage")
    monkeypatch.setattr("urllib.request.OpenerDirector.open", broken)
    with pytest.raises(gh.SiteError, match="Couldn't reach www.mediafire.com"):
        gh.site_get(new_job(9), f"https://www.mediafire.com/file/{KEY}", page=True)


def test_any_failure_asking_the_site_fails_the_job_cleanly(monkeypatch):
    def boom(job, page):
        raise RuntimeError("unexpected")
    monkeypatch.setattr(gh, "resolve_mediafire", boom)
    job = new_job(10, url=f"https://www.mediafire.com/file/{KEY}")
    rc, _ = gh.run_downloader(job, gh.Stop())
    assert rc == 1 and job["site_error"] == "Couldn't get the file's address from MediaFire. Press Retry."

@pytest.mark.parametrize("name,data,page", [
    ("a.zip", b"<!DOCTYPE html><html><head>", True),
    ("a.zip", b"\xef\xbb\xbf\n  <!doctype HTML>\n<html>", True),
    ("a.zip", b"<!-- served by x -->\n<html lang=en>", True),
    ("download.php", b"<html>\n<body>Log in</body>", True),
    ("a.html", b"<!DOCTYPE html><html>", False),   # asked for a page
    ("a.HTM", b"<html>", False),
    ("a.zip", b"PK\x03\x04<html>", False),
    ("a.txt", b"some notes about <html> tags", False),
    ("a.xml", b"<?xml version='1.0'?><htmlish/>", False),
    ("a.bin", b"<htmlfoo>", False),
    ("a.bin", b"", False),
])
def test_is_web_page(tmp_path, name, data, page):
    p = tmp_path / name
    p.write_bytes(data)
    assert gh.is_web_page(p) is page


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True


@pytest.fixture
def web(tmp_path):
    """A local server: /page.zip is a login page, /real.zip is a file; /set
    and /redirect check which cookies Python's requests send."""
    seen = {}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.setdefault(self.path, []).append(self.headers.get("Cookie"))
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", f"http://localhost:{self.server.server_port}/elsewhere")
                self.end_headers()
                return
            if self.path == "/page.zip" or self.path in ("/elsewhere", "/here"):
                body, ctype = b"<!DOCTYPE html><html><body>Please log in</body></html>", "text/html"
            else:
                body, ctype = b"PK\x03\x04" + b"z" * 5000, "application/zip"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = Server(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", seen
    srv.shutdown()


needs_aria2 = pytest.mark.skipif(not shutil.which("aria2c"), reason="aria2 isn't installed")


@needs_aria2
def test_a_web_page_saved_as_the_file_is_an_error(web):
    base, _ = web
    gh.OUT_DIR.mkdir(parents=True)
    job = new_job(1, url=base + "/page.zip")
    rc, _tail = gh.run_downloader(job, gh.Stop())
    assert rc == 1 and job["file"] is None and "sent a web page instead of the file" in job["site_error"]
    # kept, but not as "page.zip"
    assert [p.name for p in gh.OUT_DIR.iterdir()] == ["page.zip.html"]
    assert "Grab kept it as page.zip.html." in job["site_error"]
    # finish_job shows that as the error
    gh.finish_job(job, gh.Stop(), rc, _tail)
    assert job["status"] == "error" and job["error"].startswith("The site sent a web page") \
        and "site_error" not in job


@needs_aria2
def test_a_real_file_is_kept(web):
    base, _ = web
    gh.OUT_DIR.mkdir(parents=True)
    job = new_job(2, url=base + "/real.zip")
    rc, _tail = gh.run_downloader(job, gh.Stop())
    assert rc == 0 and Path(job["file"]).read_bytes().startswith(b"PK") and "site_error" not in job


@needs_aria2
def test_the_site_is_asked_and_aria2_gets_its_answer(web, monkeypatch):
    base, _ = web
    gh.OUT_DIR.mkdir(parents=True)
    monkeypatch.setattr(gh, "resolve_mediafire", lambda job, page: base + "/real.zip")
    job = new_job(3, url=f"https://www.mediafire.com/file/{KEY}/Fonts.zip/file")
    rc, _tail = gh.run_downloader(job, gh.Stop())
    assert rc == 0 and Path(job["file"]).name == "real.zip"
    assert job["url"] == f"https://www.mediafire.com/file/{KEY}/Fonts.zip/file"  # Retry asks again


def test_a_site_refusal_is_the_error(monkeypatch):
    def no(job, page):
        raise gh.SiteError("MediaFire says this file doesn't exist (any more).")
    monkeypatch.setattr(gh, "resolve_mediafire", no)
    monkeypatch.setattr(gh, "notify", lambda job: None)
    job = new_job(4, url=f"https://www.mediafire.com/file/{KEY}")
    rc, tail = gh.run_downloader(job, gh.Stop())
    gh.finish_job(job, gh.Stop(), rc, tail)
    assert job["status"] == "error" and job["error"] == "MediaFire says this file doesn't exist (any more)."


def test_pause_while_asking_the_site(monkeypatch):
    stop = gh.Stop()

    def slow(job, page):
        stop.paused = True
        time.sleep(2)
        return "https://never.example/"
    monkeypatch.setattr(gh, "resolve_mediafire", slow)
    t = time.time()
    rc, _ = gh.run_downloader(new_job(5, url=f"https://www.mediafire.com/file/{KEY}"), stop)
    assert rc == 1 and time.time() - t < 1.5


def write_cookies(job, jar):
    job["cookies"] = gh.THIS_BROWSER
    gh.write_cookie_file(job["id"], jar)


def test_site_get_sends_the_jobs_cookies_to_their_site_only(web):
    base, seen = web
    job = new_job(6, page="https://example.com/where-the-link-was")
    write_cookies(job, [
        {"domain": "127.0.0.1", "hostOnly": True, "path": "/", "name": "sid", "value": "s1"},
        {"domain": "127.0.0.1", "hostOnly": True, "path": "/", "name": "http", "value": "h1", "httpOnly": True},
        {"domain": "127.0.0.1", "hostOnly": True, "path": "/other", "name": "nope", "value": "x"},
        {"domain": "other.example", "path": "/", "name": "foreign", "value": "f"},
    ])
    status, final, ctype, body = gh.site_get(job, base + "/here", page=True)
    assert status == 200 and "Please log in" in body and ctype == "text/html"
    assert sorted(seen["/here"][0].split("; ")) == ["http=h1", "sid=s1"]
    gh.site_get(job, base + "/redirect")
    assert seen["/redirect"][0] and seen["/elsewhere"] == [None]  # not carried to another host


def test_site_get_without_login_sends_no_cookies(web):
    base, seen = web
    job = new_job(7)
    gh.write_cookie_file(job["id"], [{"domain": "127.0.0.1", "hostOnly": True, "path": "/", "name": "a", "value": "b"}])
    job["cookies"] = ""  # the file exists, but the setting is off
    gh.site_get(job, base + "/real.zip")
    assert seen["/real.zip"] == [None]


def test_site_get_unreachable_names_only_the_host():
    with pytest.raises(gh.SiteError, match=r"Couldn't reach 127\.0\.0\.1") as e:
        gh.site_get(new_job(8), "http://127.0.0.1:9/secret-token-123")
    assert "secret" not in str(e.value)


def test_settings_file_is_json(state):
    set_parallel(4)
    assert json.loads(gh.SETTINGS_PATH.read_text()) == {"parallel": 4}
