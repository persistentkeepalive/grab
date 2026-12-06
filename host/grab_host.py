#!/usr/bin/env python3
"""Grab native messaging host (Linux and Windows).

Chrome starts this with one framed JSON message on stdin (sendNativeMessage)
and expects one framed reply on stdout. Downloads run in a detached worker
(`grab_host.py --worker JOBFILE`) so they survive the browser closing.

Job state:  Linux ~/.local/state/grab/jobs/   Windows %LOCALAPPDATA%\\Grab\\state\\jobs\\
Downloads:  <Downloads folder>/Grabbed/
"""
import json
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

# the release this helper belongs to; matches extension/manifest.json (a unit
# test checks), so the popup can tell when one was updated without the other
VERSION = "0.4.3"

WINDOWS = os.name == "nt"
HOME = Path.home()


def windows_downloads_dir():
    """The real Downloads folder (it can be moved, e.g. to D:\\)."""
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD), ("d4", ctypes.c_ubyte * 8)]

        # FOLDERID_Downloads {374DE290-123F-4565-9164-39C4925E467B}
        fid = GUID(0x374DE290, 0x123F, 0x4565, (ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(out)) == 0:
            path = out.value
            ctypes.windll.ole32.CoTaskMemFree(out)
            return Path(path)
    except Exception:
        pass
    return HOME / "Downloads"


if WINDOWS:
    LOCAL = Path(os.environ.get("LOCALAPPDATA") or HOME / "AppData/Local")
    STATE_DIR = LOCAL / "Grab" / "state"
    DOWNLOADS = windows_downloads_dir()
    # bin\ next to this file: the tools Grab-Setup.exe ships (search_path puts
    # it first). Then winget's portable-app links; Chrome started before an
    # install doesn't have them on PATH yet
    BUNDLED_BIN = Path(__file__).resolve().parent / "bin"
    USER_BIN = []
    EXTRA_PATH = [str(LOCAL / "Microsoft" / "WinGet" / "Links")]
    INSTALL_HINT = {"yt-dlp": "run Grab-Setup.exe again, or: winget install yt-dlp.yt-dlp",
                    "aria2c": "run Grab-Setup.exe again, or: winget install aria2.aria2"}
else:
    STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", HOME / ".local/state")) / "grab"
    DOWNLOADS = HOME / "Downloads"
    BUNDLED_BIN = None
    # ~/.local/bin and ~/.deno/bin are where the official yt-dlp and deno
    # installers put them. They come before the browser's PATH: a desktop
    # session often doesn't include them, and would find a distro's older
    # yt-dlp (one that can't connect like a browser) first
    USER_BIN = [str(HOME / ".local/bin"), str(HOME / ".deno/bin")]
    # Chrome may also start us with a minimal PATH
    EXTRA_PATH = ["/usr/local/bin", "/usr/bin"]
    INSTALL_HINT = {"yt-dlp": "see docs/install.md, then run ./install.sh again",
                    "aria2c": "see docs/install.md, then run ./install.sh again"}

JOBS_DIR = STATE_DIR / "jobs"
COOKIES_DIR = STATE_DIR / "cookies"
SETTINGS_PATH = STATE_DIR / "settings.json"  # the helper's own settings: the download folder, downloads at once
DEFAULT_OUT_DIR = DOWNLOADS / "Grabbed"


def read_settings():
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            s = json.load(f)
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def update_settings(**changes):
    """Change some settings and keep the rest (None removes one). False when
    they couldn't be saved. Under the queue's lock: each popup request is its
    own process, and two saving at once would each drop the other's change."""
    with queue_lock() as lock:  # waits out one a killed process left
        if not lock.held:
            return False
        s = read_settings()
        for k, v in changes.items():
            if v is None:
                s.pop(k, None)
            else:
                s[k] = v
        tmp = SETTINGS_PATH.with_suffix(f".{os.getpid()}.tmp")
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(s), encoding="utf-8")
        except OSError as e:  # a full disk, a read-only folder
            log(f"couldn't save settings: {e!r}")
            drop(tmp)
            return False
        for _ in range(40):
            try:
                os.replace(tmp, SETTINGS_PATH)
                return True
            except PermissionError:  # Windows: another process reading it
                time.sleep(0.05)
        drop(tmp)
        return False


def resolve_out_dir():
    """Where downloads go, and why: GRAB_OUT_DIR (tests, scripts) > the folder
    chosen in Settings, while it exists and can be written to > Downloads/Grabbed.
    A chosen folder that's gone (an unplugged drive) falls back, it isn't lost."""
    if os.environ.get("GRAB_OUT_DIR"):
        return Path(os.environ["GRAB_OUT_DIR"]), "env"
    chosen = read_settings().get("out_dir")
    if isinstance(chosen, str) and chosen:
        p = Path(chosen)
        if p.is_absolute() and p.is_dir() and os.access(p, os.W_OK):
            return p, "custom"
        return DEFAULT_OUT_DIR, "missing"
    return DEFAULT_OUT_DIR, "default"


OUT_DIR, OUT_DIR_SOURCE = resolve_out_dir()
LOG = STATE_DIR / "host.log"
LOG_MAX = 1024 * 1024  # then host.log becomes host.log.1, replacing the last one

QUALITY_SORT = {
    "best": "res,ext:mp4:m4a",
    "1080": "res:1080,ext:mp4:m4a",
    "720": "res:720,ext:mp4:m4a",
    "480": "res:480,ext:mp4:m4a",
}
# browsers whose cookie file yt-dlp can read (--cookies-from-browser)
COOKIE_BROWSERS = {"chrome", "chromium", "brave", "edge", "opera", "vivaldi", "firefox"}
# "this": the extension sends the browser's cookies itself (see write_cookie_file)
THIS_BROWSER = "this"
MAX_COOKIES = 500
FINISHED = {"done", "error", "cancelled"}
ACTIVE = {"queued", "running"}
MAX_LISTED = 30

# Windows: keep console programs (yt-dlp.exe, aria2c.exe, taskkill) from
# flashing a console window
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def windows_saved_path():
    """PATH as saved now in the registry: a browser started before winget
    installed ffmpeg still passes us the old one."""
    import winreg
    parts = []
    for root, key in ((winreg.HKEY_CURRENT_USER, r"Environment"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
        try:
            with winreg.OpenKey(root, key) as k:
                parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
        except OSError:
            pass
    return parts


def search_path():
    saved = windows_saved_path() if WINDOWS else []
    # the bundled tools first: they're the versions Grab was built and tested
    # with, and the copy of yt-dlp that keeps itself up to date
    first = [str(BUNDLED_BIN)] if BUNDLED_BIN and BUNDLED_BIN.is_dir() else []
    first += [d for d in USER_BIN if os.path.isdir(d)]
    return os.pathsep.join(first + [os.environ.get("PATH", "")] + EXTRA_PATH + saved)


def which(name):
    return shutil.which(name, path=search_path())


def log(msg):
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        try:
            if LOG.stat().st_size > LOG_MAX:
                os.replace(LOG, LOG.with_name(LOG.name + ".1"))
        except OSError:
            pass  # no log yet, or another process is rotating it right now
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


# ---------- job files ----------

def job_path(job_id):
    if not re.fullmatch(r"[0-9a-f]{12}", job_id or ""):
        raise ValueError("bad job id")
    return JOBS_DIR / f"{job_id}.json"


def control_path(job_id):
    """Windows only: pause/cancel requests are left here for the worker."""
    return JOBS_DIR / f"{job_id}.ctl"


def cookie_path(job_id):
    return COOKIES_DIR / f"{job_path(job_id).stem}.txt"


def cookie_field(v):
    return isinstance(v, str) and len(v) < 8192 and not any(c in v for c in "\t\r\n\0")


def write_cookie_file(job_id, jar):
    """Save the cookies the extension sent, in the Netscape cookies.txt format
    that yt-dlp (--cookies) and aria2 (--load-cookies) read. Readable by this
    user only; removed when the job finishes or is cleared."""
    lines = ["# Netscape HTTP Cookie File", "# written by Grab for one download; deleted afterwards"]
    for c in jar[:MAX_COOKIES] if isinstance(jar, list) else []:
        if not isinstance(c, dict):
            continue
        domain, path, name, value = c.get("domain"), c.get("path") or "/", c.get("name"), c.get("value")
        if not (isinstance(domain, str) and re.fullmatch(r"\.?[A-Za-z0-9.-]+", domain)):
            continue
        if not all(cookie_field(v) for v in (path, name, value)) or not name:
            continue
        # host-only cookies are written without the leading dot, domain cookies
        # with it; the parsers check the two agree
        host_only = bool(c.get("hostOnly"))
        domain = domain.lstrip(".") if host_only else "." + domain.lstrip(".")
        try:
            expires = max(int(c.get("expires") or 0), 0)
        except (TypeError, ValueError):
            expires = 0
        lines.append("\t".join([domain, "FALSE" if host_only else "TRUE", path,
                                "TRUE" if c.get("secure") else "FALSE", str(expires), name, value]))
    COOKIES_DIR.mkdir(parents=True, exist_ok=True)
    if not WINDOWS:
        os.chmod(COOKIES_DIR, 0o700)
    path = cookie_path(job_id)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return len(lines) - 2


def remove_cookie_file(job_id):
    for path in (cookie_path, cloud_spec_path):  # the spec: left by a hard-killed fetch
        try:
            path(job_id).unlink(missing_ok=True)
        except (OSError, ValueError):
            pass


def read_job(path):
    # On Windows opening fails for a moment while the worker replaces the
    # file; without a retry the job would briefly vanish from the list, and a
    # Pause or Cancel would say "no such job"
    for _ in range(20):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except PermissionError:
            time.sleep(0.02)
        except (OSError, ValueError):
            return None
    return None


def write_job(job, final=False):
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    path = job_path(job["id"])
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(job, f)
    # On Windows the replace fails while the popup is reading the file; a
    # progress update can just be skipped, the final state must land.
    for _ in range(40 if final else 4):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    try:
        tmp.unlink()
    except OSError:
        pass


# ---------- platform: processes ----------

def worker_alive(job):
    """True if job's pid is still our worker for this job (guards against pid reuse)."""
    pid = job.get("pid")
    if not pid:
        return False
    if WINDOWS:
        return windows_pid_is_worker(pid)
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            cmd = f.read().split(b"\0")
    except OSError:
        return False
    return b"--worker" in cmd and any(job["id"].encode() in c for c in cmd)


def windows_pid_is_worker(pid):
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    handle = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        if not k32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return False
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            name = os.path.basename(buf.value).lower()
            return name.startswith("python")
        return True
    finally:
        k32.CloseHandle(handle)


def worker_python():
    """Windows: run the worker with pythonw.exe so it has no console window."""
    if WINDOWS:
        w = Path(sys.executable).with_name("pythonw.exe")
        if w.exists():
            return str(w)
    return sys.executable


def spawn_worker(job):
    # detached, so closing Chrome doesn't take running downloads with it
    spawn_detached([worker_python(), os.path.abspath(__file__), "--worker", str(job_path(job["id"]))])


def request_stop(job, what):
    """Ask a running worker to 'pause' or 'cancel'."""
    if WINDOWS:
        # written whole then renamed into place, so the worker never sees a
        # half-written (empty) request
        JOBS_DIR.mkdir(parents=True, exist_ok=True)
        ctl = control_path(job["id"])
        tmp = ctl.with_suffix(f".{os.getpid()}.ctltmp")
        tmp.write_text(what, encoding="utf-8")
        for _ in range(40):
            try:
                os.replace(tmp, ctl)
                return
            except PermissionError:  # the worker is reading the previous one
                time.sleep(0.05)
    elif what == "cancel":
        # worker is a session leader: this reaches it and yt-dlp/aria2/ffmpeg
        os.killpg(job["pid"], signal.SIGTERM)
    else:
        # SIGUSR1 tells the worker to stop its downloader and record "paused"
        os.kill(job["pid"], signal.SIGUSR1)


def kill_tree(proc):
    """Windows: stop the downloader and everything it started (ffmpeg)."""
    if proc and proc.poll() is None:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)


# ---------- queue ----------
#
# At most `parallel` downloads run at once; the rest wait ("queued" with
# "waiting": true) and start, oldest first, as running ones end. Ten links
# at 16 connections each would otherwise all crawl at once. Whoever frees a
# slot or adds a job (a worker ending, start, resume, the setting changing,
# and the popup's list as a safety net) calls start_waiting(), under a lock
# file, since those are separate processes.

QUEUE_LOCK = STATE_DIR / "queue.lock"
PARALLEL_DEFAULT = 3
PARALLEL_MAX = 10  # 0 is "no limit"
STARTING_GRACE = 30  # a spawned worker not alive yet still holds its slot this long


def parallel_limit():
    n = read_settings().get("parallel", PARALLEL_DEFAULT)
    return n if isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= PARALLEL_MAX else PARALLEL_DEFAULT


def cmd_queue(msg):
    """Get, or set with "parallel", how many downloads run at once."""
    if "parallel" in msg:
        n = msg["parallel"]
        if not (isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= PARALLEL_MAX):
            return {"ok": False, "error": f"parallel must be 0 (no limit) to {PARALLEL_MAX}"}
        if not update_settings(parallel=n):
            return {"ok": False, "error": "couldn't save the setting, try again"}
        start_waiting()  # a higher limit starts waiting downloads now
    return {"ok": True, "parallel": parallel_limit()}


class queue_lock:
    """Held while deciding which waiting jobs start. Held for milliseconds;
    one left by a killed process is taken over after STALE seconds, which
    the default wait outlasts."""
    WAIT = 20
    STALE = 15

    def __init__(self, wait=None):
        self.wait = self.WAIT if wait is None else wait

    def __enter__(self):
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        deadline = time.time() + self.wait
        while True:
            try:
                os.close(os.open(QUEUE_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
                self.held = True
                return self
            except OSError:  # held; or on Windows being removed right now
                pass
            try:
                if time.time() - QUEUE_LOCK.stat().st_mtime > self.STALE:
                    drop(QUEUE_LOCK)
            except OSError:
                pass  # just released: the next pass takes it
            if time.time() > deadline:
                # whoever holds it starts what it can; the popup's list or the
                # next worker to end starts the rest
                log("queue lock busy")
                self.held = False
                return self
            time.sleep(0.05)

    def __exit__(self, *_exc):
        if self.held:
            drop(QUEUE_LOCK)


def holds_slot(job):
    if job.get("status") not in ACTIVE or job.get("waiting"):
        return False
    queued_at = job.get("queued_at") or job.get("started", 0)
    return worker_alive(job) or time.time() - queued_at < STARTING_GRACE


def all_jobs():
    return [j for j in (read_job(p) for p in JOBS_DIR.glob("*.json")) if j] if JOBS_DIR.is_dir() else []


def start_waiting(wait=None):
    """Start waiting jobs, oldest first, while there are free slots."""
    with queue_lock(wait) as lock:
        if not lock.held:
            return  # never start jobs from a list read without the lock
        jobs = all_jobs()
        waiting = sorted((j for j in jobs if j.get("status") == "queued" and j.get("waiting")),
                         key=lambda j: j.get("queued_at") or 0)
        if not waiting:
            return
        limit = parallel_limit()
        busy = sum(holds_slot(j) for j in jobs)
        for job in waiting:
            if limit and busy >= limit:
                break
            job["waiting"] = False
            job["queued_at"] = time.time()
            write_job(job, final=True)
            spawn_worker(job)
            busy += 1


def enqueue(job):
    """Write a job that is to run, and start it if there's a free slot."""
    job.update(status="queued", waiting=True)
    write_job(job, final=True)
    start_waiting()


# ---------- requests from the extension ----------

def valid_url(u):
    return isinstance(u, str) and re.match(r"https?://", u) and len(u) < 8192 and not any(c in u for c in "\r\n\0")


def valid_torrent(u):
    """A magnet link (with a BitTorrent info hash) or an http(s) link to a .torrent."""
    if isinstance(u, str) and re.match(r"magnet:\?", u, re.I):
        return bool(re.search(r"[?&]xt=urn:bt(ih|mh):", u, re.I)) and len(u) < 8192 \
            and not any(c in u for c in "\r\n\0")
    return bool(valid_url(u))


# request headers a detected stream may carry over from its player (signed
# stream links are often refused without them); nothing else is let through
STREAM_HEADERS = {"referer": "Referer", "origin": "Origin", "user-agent": "User-Agent"}


def stream_headers(h):
    """The allowed headers from a start request, with valid values only."""
    if not isinstance(h, dict):
        return {}
    out = {}
    for name, value in h.items():
        canon = STREAM_HEADERS.get(str(name).lower())
        if canon and isinstance(value, str) and value and len(value) < 2048 \
                and not any(c in value for c in "\r\n\0"):
            out[canon] = value
    return out


def torrent_title(url):
    """A name to show until aria2 reports the file: the magnet's dn=, or the .torrent's file name."""
    if url.lower().startswith("magnet:"):
        names = parse_qs(url.split("?", 1)[1]).get("dn")
        return names[0][:200] if names else ""
    name = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    return name[:-len(".torrent")] if name.lower().endswith(".torrent") else name


def cmd_ping(_msg):
    return {
        "ok": True,
        "version": VERSION,
        "ytdlp": bool(which("yt-dlp")),
        "aria2": bool(which("aria2c")),
        "ffmpeg": bool(which("ffmpeg")),
        "outDir": str(OUT_DIR),
        # default | custom (chosen in Settings) | missing (chosen, but gone) | env (GRAB_OUT_DIR)
        "outDirSource": OUT_DIR_SOURCE,
        "outDirChosen": read_settings().get("out_dir"),
        "platform": "windows" if WINDOWS else "linux",
    }


def login_setting(kind, msg):
    """The request's "Use my browser login" choice, or None if it's not one we know."""
    cookies = msg.get("cookies") or ""
    if cookies and cookies not in COOKIE_BROWSERS and cookies != THIS_BROWSER:
        return None
    if kind != "video" and cookies != THIS_BROWSER:
        return ""  # aria2 can't read a browser's cookie file
    return cookies


def cmd_start(msg):
    kind = msg.get("kind")
    url = msg.get("url")
    if kind not in ("video", "file", "torrent"):
        return {"ok": False, "error": "unknown kind"}
    if kind == "torrent":
        if not valid_torrent(url):
            return {"ok": False, "error": "not a magnet link or an http(s) link to a .torrent"}
    elif not valid_url(url):
        return {"ok": False, "error": "not an http(s) URL"}
    page = msg.get("page") if valid_url(msg.get("page")) else None
    quality = msg.get("quality", "best")
    if quality not in QUALITY_SORT and quality != "audio":
        return {"ok": False, "error": "unknown quality"}
    cookies = login_setting(kind, msg)
    if cookies is None:
        return {"ok": False, "error": "unknown cookie browser"}

    tool = "yt-dlp" if kind == "video" else "aria2c"
    if not which(tool):
        return {"ok": False, "error": f"{tool} is not installed ({INSTALL_HINT[tool]})"}

    job = {
        "id": uuid.uuid4().hex[:12],
        "kind": kind,
        # the folder chosen now: a paused download resumes where it started,
        # even if the setting changes in between
        "out_dir": str(OUT_DIR),
        "url": url,
        "page": page,
        "title": str(msg.get("title") or (torrent_title(url) if kind == "torrent" else ""))[:200],
        # the page's own title; yt-dlp may replace "title" with something worse
        "page_title": str(msg.get("title") or "")[:200],
        "quality": quality,
        "cookies": cookies,
        "stream": bool(msg.get("stream")),
        "headers": stream_headers(msg.get("headers")) if kind == "video" else {},
        # torrents only: the cloud service that downloads it first, if one is set up
        "cloud": cloud_for(kind, url),
        "status": "queued",
        "percent": None,
        "speed": "",
        "eta": "",
        "file": None,
        "error": None,
        "pid": None,
        "started": time.time(),
        "queued_at": time.time(),
        "ended": None,
    }
    if kind == "file" and isinstance(msg.get("out"), str) and msg["out"].strip():
        # a name the extension chose (a full-size image's); a name, never a path
        job["out"] = safe_name(msg["out"], "download")
    if cookies == THIS_BROWSER:
        write_cookie_file(job["id"], msg.get("cookieJar"))
    enqueue(job)
    return {"ok": True, "id": job["id"]}


def cmd_list(_msg):
    jobs = []
    if JOBS_DIR.is_dir():
        for p in JOBS_DIR.glob("*.json"):
            job = read_job(p)
            if not job:
                continue
            queued_at = job.get("queued_at") or job.get("started", 0)
            # generous: a first Python start on Windows (with antivirus) can be slow
            if job.get("status") in ACTIVE and not job.get("waiting") and not worker_alive(job) \
                    and time.time() - queued_at > STARTING_GRACE:
                job["status"] = "error"
                job["error"] = job.get("error") or "worker stopped unexpectedly"
            jobs.append(job)
    if any(j.get("status") == "queued" and j.get("waiting") for j in jobs):
        # a worker that crashed never started the next one. Polled every
        # second, so it needn't wait for a busy lock: the next poll retries.
        start_waiting(wait=1)
    jobs.sort(key=lambda j: j.get("started", 0), reverse=True)
    return {"ok": True, "jobs": jobs[:MAX_LISTED]}


def load_job(msg):
    try:
        path = job_path(msg.get("id"))
    except ValueError as e:
        return None, {"ok": False, "error": str(e)}
    job = read_job(path)
    if not job:
        return None, {"ok": False, "error": "no such job"}
    return job, None


def cmd_cancel(msg):
    job, err = load_job(msg)
    if err:
        return err
    if job.get("status") in FINISHED:
        return {"ok": True}
    if worker_alive(job):
        request_stop(job, "cancel")
        return {"ok": True}
    with queue_lock():
        # paused or waiting (no worker running): just mark it, and free the
        # cloud's copy. Read again: start_waiting() may have started it since.
        job = read_job(job_path(job["id"])) or job
        if worker_alive(job):
            request_stop(job, "cancel")
            return {"ok": True}
        if job.get("status") in FINISHED:
            return {"ok": True}
        forget_later([job])
        job["cloud_ref"], job["cloud_added"] = None, False
        job["status"] = "cancelled"
        job["waiting"] = False
        job["ended"] = time.time()
        write_job(job, final=True)
    return {"ok": True}


def cmd_pause(msg):
    """Stop the worker but keep the partial download; resume continues it."""
    job, err = load_job(msg)
    if err:
        return err
    if job.get("status") != "running" or not worker_alive(job):
        return {"ok": False, "error": "not running"}
    request_stop(job, "pause")
    return {"ok": True}


def cmd_resume(msg):
    """Restart a paused, failed or cancelled job under the same id, so it
    reuses its temp dir / partial file and carries on where it stopped."""
    job, err = load_job(msg)
    if err:
        return err
    if job.get("status") in ACTIVE and (worker_alive(job) or job.get("waiting")):
        return {"ok": True}  # running, or already waiting its turn
    if job.get("status") == "done":
        return {"ok": False, "error": "already finished"}
    # the extension sends the login setting as it is now, so changing it in
    # Settings and pressing Retry uses the new choice
    if "cookies" in msg:
        cookies = login_setting(job["kind"], msg)
        if cookies is None:
            return {"ok": False, "error": "unknown cookie browser"}
        job["cookies"] = cookies
        if cookies == THIS_BROWSER:
            write_cookie_file(job["id"], msg.get("cookieJar"))
        else:
            remove_cookie_file(job["id"])
    job.update(error=None, speed="", eta="", pid=None, ended=None, queued_at=time.time())
    enqueue(job)
    return {"ok": True}


def cmd_clear(_msg):
    """Forget finished jobs. Only the job records go; downloaded files stay."""
    n, gone = 0, []
    if JOBS_DIR.is_dir():
        for p in JOBS_DIR.glob("*.json"):
            job = read_job(p)
            if job and job.get("status") in FINISHED:
                gone.append(job)  # a failed fetch kept its cloud copy for Retry
                p.unlink(missing_ok=True)
                remove_cookie_file(job["id"])
                n += 1
    forget_later(gone)
    return {"ok": True, "cleared": n}


def show_in_file_manager(method, uri):
    """Linux: ask the desktop's file manager over D-Bus (org.freedesktop.FileManager1).

    Unlike `xdg-open DIR`, this doesn't depend on the inode/directory default,
    which code editors often take over.
    """
    busctl = which("busctl")
    if not busctl:
        return False
    try:
        r = subprocess.run(
            [busctl, "--user", "call", "org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
             "org.freedesktop.FileManager1", method, "ass", "1", uri, ""],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if r.returncode != 0:
        log(f"FileManager1.{method} failed: {r.stderr.decode(errors='replace').strip()}")
    return r.returncode == 0


def cmd_open(msg):
    """{} -> downloads folder; {id} -> folder with that file selected; {id, file: true} -> the file."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    file = None
    if msg.get("id"):
        try:
            job = read_job(job_path(msg["id"]))
        except ValueError:
            job = None
        if job and job.get("file") and Path(job["file"]).exists():
            file = Path(job["file"])
    want_file = bool(file and msg.get("file"))

    if WINDOWS:
        if want_file:
            os.startfile(str(file))
        elif file:
            # explorer wants the quotes around the path only, after "/select,"
            subprocess.Popen(f'explorer /select,"{file}"')
        else:
            os.startfile(str(OUT_DIR))
        return {"ok": True}

    if not want_file:
        if file and show_in_file_manager("ShowItems", file.as_uri()):
            return {"ok": True}
        if show_in_file_manager("ShowFolders", OUT_DIR.as_uri()):
            return {"ok": True}
    target = file if want_file else OUT_DIR
    opener = which("xdg-open")
    if not opener:
        return {"ok": False, "error": "no file manager found (xdg-open missing)"}
    subprocess.Popen([opener, str(target)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return {"ok": True}


# ---------- the download folder ----------

def writable_dir(path):
    """An existing absolute folder this user can create files in (tried for
    real: os.access can't see Windows' access rules)."""
    import tempfile
    p = Path(path)
    if not p.is_absolute() or not p.is_dir():
        return False
    try:
        with tempfile.NamedTemporaryFile(dir=p, prefix=".grab-write-test-"):
            pass
        return True
    except OSError:
        return False


def save_out_dir(path):
    """Remember `path` as the download folder (None: back to the default).
    False when it couldn't be saved."""
    return update_settings(out_dir=None if path is None else str(Path(path)))


def cmd_set_out_dir(msg):
    path = msg.get("path")
    if path is None:
        if not save_out_dir(None):
            return {"ok": False, "error": "Couldn't save the setting, try again."}
        return {"ok": True, "outDir": str(DEFAULT_OUT_DIR)}
    if not isinstance(path, str) or not path.strip() or len(path) > 1000 or "\0" in path:
        return {"ok": False, "error": "That isn't a folder path."}
    path = os.path.expanduser(path.strip())
    if not Path(path).is_absolute():
        return {"ok": False, "error": "Use a full path, like D:\\Videos." if WINDOWS else "Use a full path, like ~/Videos."}
    if not Path(path).is_dir():
        return {"ok": False, "error": "That folder doesn't exist."}
    if not writable_dir(path):
        return {"ok": False, "error": "Grab can't save files in that folder."}
    if not save_out_dir(path):
        return {"ok": False, "error": "Couldn't save the setting, try again."}
    return {"ok": True, "outDir": str(Path(path))}


WINDOWS_FOLDER_PICKER = r"""
Add-Type -AssemblyName System.Windows.Forms
$d = New-Object System.Windows.Forms.FolderBrowserDialog
$d.Description = 'Where should Grab save downloads?'
$d.ShowNewFolderButton = $true
if ($env:GRAB_CURRENT -and (Test-Path -LiteralPath $env:GRAB_CURRENT)) { $d.SelectedPath = $env:GRAB_CURRENT }
$owner = New-Object System.Windows.Forms.Form -Property @{ TopMost = $true; ShowInTaskbar = $false }
[Console]::OutputEncoding = [Text.Encoding]::UTF8
if ($d.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { $d.SelectedPath }
"""


def pick_folder():
    """Ask with the system's folder dialog. The chosen path, "" if cancelled,
    None if there's no dialog to show (Linux without zenity or kdialog)."""
    env = dict(os.environ, GRAB_CURRENT=str(OUT_DIR))
    if WINDOWS:
        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-STA", "-Command", WINDOWS_FOLDER_PICKER]
    elif shutil.which("zenity"):
        cmd = ["zenity", "--file-selection", "--directory", "--title=Where should Grab save downloads?",
               f"--filename={OUT_DIR}/"]
    elif shutil.which("kdialog"):
        cmd = ["kdialog", "--getexistingdirectory", str(OUT_DIR), "--title", "Where should Grab save downloads?"]
    else:
        return None
    r = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       text=True, encoding="utf-8", errors="replace", timeout=900, creationflags=NO_WINDOW)
    return r.stdout.strip().splitlines()[-1] if r.returncode == 0 and r.stdout.strip() else ""


def cmd_pick_out_dir(_msg):
    """The folder dialog, then the same checks as typing a path. Saves the
    choice itself: the popup may have closed while the dialog was open."""
    try:
        path = pick_folder()
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ok": False, "error": f"Couldn't open a folder dialog ({type(e).__name__}); type the folder instead."}
    if path is None:
        return {"ok": False, "error": "No folder dialog here (install zenity or kdialog); type the folder instead."}
    if not path:
        return {"ok": True, "cancelled": True, "outDir": str(OUT_DIR)}
    return cmd_set_out_dir({"path": path})


# ---------- updating Grab itself ----------
#
# The popup asks whether a newer release is out (GitHub's "latest release",
# at most every 6 hours) and offers to install it. The helper downloads that
# release's package for this kind of install, checks it against the
# release's SHA256SUMS, and installs it: on Windows by starting the new
# Grab-Setup silently (detached: it replaces this helper), on Linux by
# unpacking the tarball over the folder install.sh was run from and running
# install.sh again. A git checkout is never overwritten.

UPDATE_REPO = "persistentkeepalive/grab"
UPDATE_API = os.environ.get("GRAB_UPDATE_API") or f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
UPDATE_CHECK = STATE_DIR / "update-check.json"   # the last answer, so the popup doesn't ask every time
UPDATE_STATUS = STATE_DIR / "update.json"        # what an update is doing
UPDATE_DIR = STATE_DIR / "updates"
UPDATE_LOG = STATE_DIR / "update-setup.log"      # Grab-Setup's log, read to tell when it's done
UPDATE_EVERY = 6 * 3600
INSTALL_INFO = HOME / ".local" / "share" / "grab" / "install.json"  # Linux: written by install.sh
VERSION_RE = re.compile(r"^v?(\d{1,4})\.(\d{1,4})\.(\d{1,6})$")


def parse_version(s):
    m = VERSION_RE.match(s or "") if isinstance(s, str) else None
    return tuple(int(x) for x in m.groups()) if m else None


def linux_source_dir():
    """The folder install.sh was run from, if it's an unpacked release (it
    has install.sh and isn't a git checkout, which `git pull` updates)."""
    try:
        src = Path(json.loads(INSTALL_INFO.read_text(encoding="utf-8"))["source"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return src if (src / "install.sh").is_file() and not (src / ".git").exists() else None


def update_package(version):
    """The release file that updates this kind of install, or None when it
    can't update itself (Windows install.cmd, a Linux git checkout...)."""
    if WINDOWS:
        return f"Grab-Setup-{version}.exe" if BUNDLED_BIN and BUNDLED_BIN.is_dir() else None
    return f"grab-{version}-linux.tar.gz" if linux_source_dir() else None


def update_url_ok(url):
    """Only https from GitHub (tests point GRAB_UPDATE_API at a local server)."""
    if not isinstance(url, str):
        return False
    if os.environ.get("GRAB_UPDATE_API"):
        return url.startswith(("http://127.0.0.1:", "http://localhost:", "https://"))
    host = urlsplit(url).hostname or ""
    return url.startswith("https://") and (host == "github.com" or host.endswith(".github.com"))


def fetch_url(url, limit, timeout=20):
    from urllib.request import Request, urlopen
    req = Request(url, headers={"User-Agent": f"Grab/{VERSION}", "Accept": "application/vnd.github+json"})
    with urlopen(req, timeout=timeout) as r:
        return r.read(limit)


def latest_release(force=False):
    """{"version", "notes", "assets": {name: url}} of the latest release,
    from the last answer when it's under 6 hours old."""
    if not force:
        try:
            seen = json.loads(UPDATE_CHECK.read_text(encoding="utf-8"))
            if time.time() - seen["checked"] < UPDATE_EVERY:
                return seen["release"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    data = json.loads(fetch_url(UPDATE_API, 2 * 1024 * 1024))
    version = data.get("tag_name", "").lstrip("v")
    if not parse_version(version) or data.get("draft") or data.get("prerelease"):
        raise ValueError(f"not a release version: {data.get('tag_name')!r}")
    assets = {a["name"]: a["browser_download_url"] for a in data.get("assets") or []
              if isinstance(a, dict) and isinstance(a.get("name"), str) and update_url_ok(a.get("browser_download_url"))}
    notes = data.get("html_url") if update_url_ok(data.get("html_url")) else None
    release = {"version": version, "notes": notes, "assets": assets}
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    UPDATE_CHECK.write_text(json.dumps({"checked": time.time(), "release": release}), encoding="utf-8")
    return release


def write_update_status(**status):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    status["at"] = time.time()
    tmp = UPDATE_STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(status), encoding="utf-8")
    os.replace(tmp, UPDATE_STATUS)


def read_update_status():
    """What an update is doing: {"state": downloading|installing|done|error, ...}.
    Grab-Setup reports only through its log, so "installing" turns into done
    or error from that."""
    try:
        status = json.loads(UPDATE_STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if status.get("state") == "installing" and WINDOWS:
        try:
            setup_log = UPDATE_LOG.read_text(encoding="utf-8", errors="replace")
        except OSError:
            setup_log = ""
        if "Installation process succeeded" in setup_log:
            status = {**status, "state": "done"}
        elif time.time() - status.get("at", 0) > 600:
            status = {**status, "state": "error", "error": "The new Grab-Setup didn't finish. Run it from the release page."}
    return status


def downloads_running():
    return any(job.get("status") in ACTIVE and worker_alive(job) for job in cmd_list({})["jobs"])


def cmd_update_check(msg):
    current = {"ok": True, "current": VERSION, "status": read_update_status()}
    try:
        release = latest_release(force=bool(msg.get("force")))
    except (OSError, ValueError, KeyError, TypeError) as e:
        # offline, rate-limited, or a private repository (GitHub answers 404)
        return {**current, "error": f"couldn't check for updates ({type(e).__name__})"}
    package = update_package(release["version"])
    return {**current, "latest": release["version"], "notes": release["notes"],
            "newer": parse_version(release["version"]) > parse_version(VERSION),
            # this install can update itself from this release
            "auto": bool(package and package in release["assets"] and "SHA256SUMS" in release["assets"])}


def cmd_update_status(_msg):
    return {"ok": True, "current": VERSION, "status": read_update_status()}


def cmd_update_install(_msg):
    status = read_update_status() or {}
    if status.get("state") in ("downloading", "installing") and time.time() - status.get("at", 0) < 600:
        return {"ok": False, "error": "An update is already running."}
    try:
        release = latest_release()
    except (OSError, ValueError, KeyError, TypeError) as e:
        return {"ok": False, "error": f"Couldn't reach GitHub ({type(e).__name__})."}
    if parse_version(release["version"]) <= parse_version(VERSION):
        return {"ok": False, "error": "Grab is up to date."}
    package = update_package(release["version"])
    if not (package and package in release["assets"] and "SHA256SUMS" in release["assets"]):
        return {"ok": False, "error": "This install can't update itself; download the new version from the release page."}
    if downloads_running():
        # the setup closes Grab's programs, which would stop them
        return {"ok": False, "error": "Downloads are running. Pause them or let them finish, then update."}
    write_update_status(state="downloading", version=release["version"], percent=0)
    spawn_detached([worker_python(), os.path.abspath(__file__), "--update"])
    return {"ok": True, "version": release["version"]}


def spawn_detached(args):
    """Start a program that outlives this one: on Windows it leaves Chrome's
    job object, if there is one, so closing Chrome doesn't end it."""
    common = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    if not WINDOWS:
        return subprocess.Popen(args, start_new_session=True, **common)
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        return subprocess.Popen(args, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **common)
    except OSError:
        return subprocess.Popen(args, creationflags=flags, **common)


def expected_sha256(sums, name):
    """The SHA-256 SHA256SUMS lists for `name` ("<hex>  <name>" lines)."""
    for line in sums.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and parts[1].lstrip("*") == name and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            return parts[0].lower()
    return None


def download_verified(url, dest, sha256, version):
    """Download url to dest, with progress in the update status, and keep it
    only if its SHA-256 is the one expected."""
    import hashlib
    from urllib.request import Request, urlopen
    part = dest.with_name(dest.name + ".part")
    digest = hashlib.sha256()
    req = Request(url, headers={"User-Agent": f"Grab/{VERSION}"})
    with urlopen(req, timeout=30) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done, last = 0, 0.0
        while chunk := r.read(256 * 1024):
            f.write(chunk)
            digest.update(chunk)
            done += len(chunk)
            if total and time.time() - last > 0.5:
                write_update_status(state="downloading", version=version, percent=round(done * 100 / total, 1))
                last = time.time()
    if digest.hexdigest() != sha256:
        part.unlink(missing_ok=True)
        raise ValueError("the download didn't match the release's checksum, so it wasn't installed")
    os.replace(part, dest)


def safe_extract(tar_path, dest):
    """Unpack a release tarball: plain files and folders under one top
    folder only, nothing that would land outside dest."""
    import tarfile
    with tarfile.open(tar_path, "r:gz") as tar:
        members = tar.getmembers()
        tops = {m.name.split("/", 1)[0] for m in members}
        for m in members:
            target = (dest / m.name).resolve()
            if len(tops) != 1 or not (m.isfile() or m.isdir()) or m.name.startswith(("/", "\\")) \
                    or ".." in Path(m.name).parts or dest.resolve() not in target.parents:
                raise ValueError(f"unexpected entry in the package: {m.name}")
        try:
            tar.extractall(dest, filter="data")  # Python's own checks too, where it has them
        except TypeError:
            tar.extractall(dest)
    return dest / tops.pop()


def run_update():
    """The --update worker: download, verify, install. Writes its progress to
    UPDATE_STATUS for the popup."""
    version = "?"
    try:
        release = latest_release()
        version = release["version"]
        package = update_package(version)
        sums = fetch_url(release["assets"]["SHA256SUMS"], 64 * 1024).decode("utf-8", "replace")
        sha256 = expected_sha256(sums, package)
        if not sha256:
            raise ValueError(f"SHA256SUMS doesn't list {package}")
        UPDATE_DIR.mkdir(parents=True, exist_ok=True)
        for old in UPDATE_DIR.iterdir():  # earlier updates' files
            shutil.rmtree(old, ignore_errors=True) if old.is_dir() else old.unlink(missing_ok=True)
        path = UPDATE_DIR / package
        download_verified(release["assets"][package], path, sha256, version)
        log(f"update: {package} downloaded and verified")
        if WINDOWS:
            UPDATE_LOG.unlink(missing_ok=True)
            write_update_status(state="installing", version=version)
            # detached: the setup closes this program, then replaces it
            spawn_detached([str(path), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/LOG={UPDATE_LOG}"])
            return 0
        src = linux_source_dir()
        write_update_status(state="installing", version=version)
        new = safe_extract(path, UPDATE_DIR / "unpacked")
        shutil.copytree(new, src, dirs_exist_ok=True)
        (src / "install.sh").chmod(0o755)
        r = subprocess.run(["bash", str(src / "install.sh")], cwd=src, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=300)
        log("update: install.sh: " + " | ".join(l for l in r.stdout.splitlines() if l.strip())[-400:])
        if r.returncode:
            raise ValueError(f"install.sh failed (exit code {r.returncode})")
        write_update_status(state="done", version=version)
    except Exception as e:  # always leave a status the popup can show
        log(f"update to {version} failed: {e!r}")
        write_update_status(state="error", version=version, error=f"Update failed: {e}")
    return 0


COMMANDS = {"ping": cmd_ping, "start": cmd_start, "list": cmd_list, "cancel": cmd_cancel,
            "pause": cmd_pause, "resume": cmd_resume, "clear": cmd_clear, "open": cmd_open,
            "queue": cmd_queue, "update_check": cmd_update_check, "update_status": cmd_update_status,
            "update_install": cmd_update_install,
            "set_out_dir": cmd_set_out_dir, "pick_out_dir": cmd_pick_out_dir}


def read_message():
    raw = sys.stdin.buffer.read(4)
    if len(raw) < 4:
        return None
    (length,) = struct.unpack("=I", raw)
    if length > 8 * 1024 * 1024:  # room for a cookie list
        raise ValueError("message too large")
    return json.loads(sys.stdin.buffer.read(length))


def send_message(obj):
    data = json.dumps(obj).encode()
    sys.stdout.buffer.write(struct.pack("=I", len(data)) + data)
    sys.stdout.buffer.flush()


def serve():
    if WINDOWS:
        # the length prefix is binary; text mode would turn 0x0A into 0x0D 0x0A
        import msvcrt
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    try:
        msg = read_message()
        if msg is None:
            return
        handler = COMMANDS.get(msg.get("cmd"))
        reply = handler(msg) if handler else {"ok": False, "error": "unknown command"}
    except Exception as e:  # always answer, or the extension just sees "native host exited"
        log(f"host error: {e!r}")
        reply = {"ok": False, "error": str(e)}
    send_message(reply)


# ---------- worker ----------

YTDLP_PROGRESS = re.compile(r"^GRABPROG\s+(\S+)\s+(\S+)\s+(\S+)")
YTDLP_FILE = re.compile(r"^GRABFILE\s+(.+)$")
YTDLP_TITLE = re.compile(r"^GRABTITLE\s+(.+)$")
ARIA_PROGRESS = re.compile(r"\((\d+)%\).*?DL:(\S+?)(?:\s+ETA:(\S+?))?\]")
ARIA_DONE = re.compile(r"Download complete:\s*(.+)$")


def job_out_dir(job):
    """The folder this job was started with, while it's still there (an
    unplugged drive: the current one instead)."""
    d = job.get("out_dir")
    if isinstance(d, str) and d and Path(d).is_absolute() and Path(d).is_dir():
        return Path(d)
    return OUT_DIR


def job_temp_dir(job):
    return OUT_DIR / ".grab-tmp" / job["id"]


def safe_name(title, fallback="video"):
    """A title made safe as a file name: no characters Windows forbids, no
    path separators, no leading or trailing dots and spaces."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title or "").strip(" .")[:150] or fallback


def output_template(job):
    """The file is named after the video. Sniffed streams are named after the
    page (yt-dlp would say "master" or "index"). A name that's already taken
    gets a number when the file is moved into place (deliver_file)."""
    if not job.get("stream") or not job.get("title"):
        return "%(title).150B.%(ext)s"
    return safe_name(job["title"]).replace("%", "%%") + ".%(ext)s"


def job_done_dir(job):
    # yt-dlp finishes into the job's own folder, never the download folder:
    # it skips a video whose name is already there ("has already been
    # downloaded") and reports the old file as if it were this download
    return job_temp_dir(job) / "done"


def free_path(folder, name):
    """folder/name, or "name (2)", "name (3)"… if that's taken. The file is
    created empty to claim the name, so two jobs can't pick the same one."""
    p = Path(name)
    stem, suffix = p.stem, p.suffix
    for n in range(1, 10000):
        dest = Path(folder) / (name if n == 1 else f"{stem} ({n}){suffix}")
        try:
            with open(dest, "xb"):
                return dest
        except FileExistsError:
            continue
    raise OSError(f"no free name for {name} in {folder}")


def deliver_file(job):
    """Move a finished video from the job's folder into the download folder
    under a name nothing else has."""
    src = Path(job["file"])
    try:
        src.relative_to(job_done_dir(job))
    except ValueError:
        return  # already in place (an older job)
    dest = free_path(OUT_DIR, src.name)
    try:
        os.replace(src, dest)
    except OSError:
        dest.unlink(missing_ok=True)
        raise
    job["file"] = str(dest)


# ---------- videos a site serves through a script ----------
#
# Some sites hand out a video through a script (".../get_file/...mp4/" -> 302
# -> "remote_control.php"). yt-dlp names the file after the script and then
# refuses the ".php" extension for safety. The server says what it really is
# (Content-Type: video/mp4, a filename ending in .mp4), so for media, and only
# media, Grab downloads it directly instead.

MEDIA_TYPES = {
    "video/mp4": "mp4", "video/webm": "webm", "video/x-matroska": "mkv", "video/quicktime": "mov",
    "video/mp2t": "ts", "video/ogg": "ogv", "video/x-flv": "flv", "video/3gpp": "3gp", "video/x-msvideo": "avi",
    "audio/mpeg": "mp3", "audio/mp4": "m4a", "audio/x-m4a": "m4a", "audio/aac": "aac", "audio/ogg": "ogg",
    "audio/opus": "opus", "audio/webm": "weba", "audio/flac": "flac", "audio/x-flac": "flac",
    "audio/wav": "wav", "audio/x-wav": "wav",
}
MEDIA_EXTS = set(MEDIA_TYPES.values())
UNSAFE_EXT_ERROR = "is unusual and will be skipped for safety reasons"
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"


def media_ext(content_type, content_disposition):
    """The file extension a response is served as, if it's a video or audio
    file: from its Content-Disposition filename, else its Content-Type.
    None for anything else (a page, a script, an archive...)."""
    mime = (content_type or "").split(";")[0].strip().lower()
    m = re.search(r"filename\*\s*=\s*[^']*''([^;]+)|filename\s*=\s*\"?([^\";]+)", content_disposition or "", re.I)
    named = unquote((m.group(1) or m.group(2)).strip()) if m else ""
    named_ext = named.rsplit(".", 1)[-1].lower() if "." in named else ""
    if named_ext in MEDIA_EXTS and (mime in MEDIA_TYPES or mime in ("application/octet-stream", "")):
        return named_ext
    return MEDIA_TYPES.get(mime)


def probe_media_ext(job):
    """Ask the server for the first byte of the job's URL (following
    redirects, as the browser would send it) and return media_ext() of it."""
    from urllib.request import Request, urlopen
    headers = job.get("headers") or {}
    req = Request(job["url"], headers={
        "User-Agent": headers.get("User-Agent", BROWSER_UA),
        "Referer": headers.get("Referer") or job.get("page") or job["url"],
        "Range": "bytes=0-0",
    })
    try:
        with urlopen(req, timeout=15) as r:
            return media_ext(r.headers.get("Content-Type"), r.headers.get("Content-Disposition"))
    except (OSError, ValueError) as e:
        log(f"job {job['id']}: couldn't check what the server sends: {e!r}")
        return None


def retry_as_direct_file(job, tail):
    """After yt-dlp refused a script's extension: if the server says it's
    media, turn the job into a direct download named after the page, and
    start it. True if it did."""
    if job["kind"] != "video" or job.get("direct_retry") or not any(UNSAFE_EXT_ERROR in l for l in tail):
        return False
    ext = probe_media_ext(job)
    if not ext:
        return False
    name = f"{safe_name(job.get('page_title') or job.get('title'))}.{ext}"
    log(f"job {job['id']}: yt-dlp refused the script's extension; the server sends .{ext}, downloading it directly")
    job.update({
        "kind": "file", "out": name, "title": name, "direct_retry": True,
        # aria2 can only use cookies handed over in a file
        "cookies": job.get("cookies") if job.get("cookies") == THIS_BROWSER else "",
        "error": None, "percent": None, "speed": "", "eta": "",
        "file": None, "pid": None, "queued_at": time.time(), "ended": None,
    })
    enqueue(job)  # this worker is about to end, freeing its slot for it
    return True


IPV6_CHECK = STATE_DIR / "ipv6.json"
IPV6_CHECK_TTL = 600  # the answer belongs to the network, which can change (laptops)


def can_connect(family, host, port, timeout=3):
    try:
        addrs = socket.getaddrinfo(host, port, family, socket.SOCK_STREAM)
    except OSError:
        return None  # no address of this kind
    try:
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(addrs[0][4])
            return True
    except OSError:
        return False


def ipv6_broken(url):
    """True when IPv6 doesn't answer here but IPv4 does.

    Some networks hand out IPv6 without a working route. Browsers and curl
    quietly fall back to IPv4; yt-dlp tries IPv6 and hangs on "Downloading
    webpage", aria2 stalls the same way. Checked against the download's own
    site, and remembered for a while so most downloads don't wait for it.
    """
    try:
        seen = json.loads(IPV6_CHECK.read_text(encoding="utf-8"))
        if time.time() - seen["checked"] < IPV6_CHECK_TTL:
            return seen["broken"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    m = re.match(r"https?://(\[[^\]]+\]|[^/:?#]+)(?::(\d+))?", url)
    if not m or m.group(1).startswith("["):
        return False
    host = m.group(1)
    port = int(m.group(2) or (443 if url.startswith("https") else 80))
    v6 = can_connect(socket.AF_INET6, host, port)
    if v6 is None:
        return False  # the site has no IPv6 address: nothing learned about the network
    broken = not v6 and bool(can_connect(socket.AF_INET, host, port))
    if v6 or broken:  # a clear answer either way (a site that's just down isn't one)
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            IPV6_CHECK.write_text(json.dumps({"broken": broken, "checked": time.time()}), encoding="utf-8")
        except OSError:
            pass
    return broken


def ytdlp_cmd(job):
    # -N: parallel fragments for HLS/DASH sites (X, Reddit, Vimeo…). YouTube's
    # plain https formats ignore it; there one connection measured fastest
    # (aria2 -x16 halved the speed), so no external downloader here.
    cmd = [which("yt-dlp"), "--no-playlist", "--playlist-items", "1", "--no-mtime", "-N", "8",
           "--newline", "--progress", "--no-simulate", "--no-colors",
           # titles and paths come back through a pipe; without this Windows
           # would use the ANSI code page and mangle non-English names
           "--encoding", "utf-8",
           "--progress-template", "download:GRABPROG %(progress._percent_str)s %(progress._speed_str)s %(progress._eta_str)s",
           "--print", "before_dl:GRABTITLE %(title)s",
           "--print", "after_move:GRABFILE %(filepath)s",
           # per-job temp dir: two jobs for the same video (e.g. video + audio)
           # must not share intermediate files, or one deletes the other's
           "-P", str(job_done_dir(job)), "-P", f"temp:{job_temp_dir(job)}",
           "-o", output_template(job)]
    if job["quality"] == "audio":
        cmd += ["-f", "ba/b", "-x", "--audio-format", "mp3"]
    else:
        cmd += ["-S", QUALITY_SORT[job["quality"]], "--merge-output-format", "mp4/mkv"]
    if job.get("cookies") == THIS_BROWSER:
        if cookie_path(job["id"]).exists():
            cmd += ["--cookies", str(cookie_path(job["id"]))]
    elif job.get("cookies"):
        cmd += ["--cookies-from-browser", job["cookies"]]
    headers = job.get("headers") or {}
    # the Referer the player really sent beats the page's address
    if "Referer" not in headers and job.get("page") and job["page"] != job["url"]:
        cmd += ["--referer", job["page"]]
    for name, value in headers.items():
        cmd += ["--add-header", f"{name}:{value}"]
    # a detected stream: some hosts also refuse connections that don't look
    # like a browser's at the TLS level, even with the right headers
    if headers and can_impersonate():
        cmd += ["--impersonate", "chrome"]
    return cmd + ["--", job["url"]]


IMPERSONATE_CHECK = STATE_DIR / "impersonate.json"


def can_impersonate():
    """Whether this yt-dlp can look like Chrome on the wire (it needs curl_cffi,
    which the official builds and Grab-Setup's copy have; distro packages may not).
    Asking yt-dlp takes a second or more, so the answer is kept until that
    yt-dlp file changes (an update), or for a week."""
    exe = which("yt-dlp")
    if not exe:
        return False
    try:
        st = Path(exe).stat()
        key = [str(Path(exe).resolve()), st.st_size, st.st_mtime]
    except OSError:
        return False
    try:
        seen = json.loads(IMPERSONATE_CHECK.read_text(encoding="utf-8"))
        if seen["key"] == key and time.time() - seen["checked"] < 7 * 86400:
            return seen["ok"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        r = subprocess.run([exe, "--list-impersonate-targets"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                           errors="replace", timeout=60, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False  # not kept: try again next time
    ok = any(l.lstrip().lower().startswith("chrome") and "unavailable" not in l.lower()
             for l in r.stdout.splitlines())
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        IMPERSONATE_CHECK.write_text(json.dumps({"key": key, "ok": ok, "checked": time.time()}), encoding="utf-8")
    except OSError:
        pass
    return ok


# Public trackers added to every torrent: a magnet often names none, or ones
# that have died, and then aria2 finds no one. Refreshed once a day from
# ngosang/trackerslist ("best": the most reliable); this copy is the fallback.
TRACKER_LIST_URL = "https://raw.githubusercontent.com/ngosang/trackerslist/master/trackers_best.txt"
BUILTIN_TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce", "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce", "udp://open.demonii.com:1337/announce",
    "udp://exodus.desync.com:6969/announce", "udp://tracker.skynetcloud.site:6969/announce",
    "udp://tracker.qu.ax:6969/announce", "udp://tracker.ducks.party:1984/announce",
    "udp://tracker.bittor.pw:1337/announce", "udp://tracker.corpscorp.online:80/announce",
    "udp://tracker.tryhackx.org:6969/announce", "udp://tracker.nyaa.vc:6969/announce",
    "udp://tracker-udp.gbitt.info:80/announce", "udp://explodie.org:6969/announce",
    "udp://tracker.gmi.gd:6969/announce", "http://tracker2.dler.org:80/announce",
    "udp://tracker.dler.org:6969/announce", "http://tracker.dler.com:6969/announce",
    "http://tracker.renfei.net:8080/announce", "udp://retracker01-msk-virt.corbina.net:80/announce",
]
TRACKER_RE = re.compile(r"^(udp|https?|wss?)://[^\s,]+$")


def public_trackers():
    """Today's tracker list: the cached download, refreshed when a day old."""
    cache = STATE_DIR / "trackers.txt"
    try:
        fresh = time.time() - cache.stat().st_mtime < 86400
    except OSError:
        fresh = False
    if not fresh:
        try:
            from urllib.request import urlopen
            with urlopen(TRACKER_LIST_URL, timeout=8) as r:
                got = [t.strip() for t in r.read(65536).decode("utf-8", "replace").splitlines()]
            got = [t for t in got if TRACKER_RE.match(t)]
            if len(got) >= 5:
                STATE_DIR.mkdir(parents=True, exist_ok=True)
                cache.write_text("\n".join(got) + "\n", encoding="utf-8")
        except (OSError, ValueError) as e:
            log(f"tracker list: couldn't refresh ({e}); using the last one")
    try:
        cached = [t for t in cache.read_text(encoding="utf-8").splitlines() if TRACKER_RE.match(t)]
    except OSError:
        cached = []
    return cached if len(cached) >= 5 else BUILTIN_TRACKERS


def aria2_cmd(job, url=None):
    # no -c: it makes aria2 treat ANY same-named file as a partial download
    # of this one (corrupting it). A paused download still resumes, because
    # aria2 continues automatically when its .aria2 control file is present;
    # a genuine name clash gets renamed (file.1.ext) instead.
    cmd = [which("aria2c"), "-x", "16", "-s", "16", "-k", "1M",
           "--dir", str(OUT_DIR), "--auto-file-renaming=true", "--allow-overwrite=false",
           # Windows stops aria2 hard (taskkill /F); save resume state often
           "--auto-save-interval=5",
           "--show-console-readout=false", "--summary-interval=1",
           "--console-log-level=notice", "--download-result=hide"]
    if job.get("cookies") == THIS_BROWSER and cookie_path(job["id"]).exists():
        cmd += ["--load-cookies", str(cookie_path(job["id"]))]
    if job.get("page"):
        cmd += ["--referer", job["page"]]
    if job.get("out"):
        # a name Grab chose (a video served by a script); aria2 would use the
        # server's, often a hash
        cmd += ["--out", job["out"]]
    if job["kind"] == "torrent":
        # stop as soon as it's downloaded (no seeding afterwards), give up when
        # no peer has sent anything for 10 minutes, keep the .torrent itself
        # out of the downloads folder, and DHT's peer cache with Grab's state
        cmd += ["--follow-torrent=mem", "--seed-time=0", "--bt-stop-timeout=600",
                f"--dht-file-path={STATE_DIR / 'dht.dat'}", f"--dht-file-path6={STATE_DIR / 'dht6.dat'}"]
        # Finding peers. Without an entry point aria2's DHT stays empty until a
        # tracker answers, so a magnet whose trackers are dead never starts.
        # More peers, and looking for more until it's fast (default: stop at
        # 50 KB/s). Measured on a hash-only magnet: never started -> 7 MiB/s.
        # (aria2 leaves DHT alone for a torrent marked private by itself.)
        cmd += ["--dht-entry-point=router.bittorrent.com:6881", "--enable-dht6=true",
                "--dht-entry-point6=dht.transmissionbt.com:6881",
                "--bt-max-peers=200", "--bt-request-peer-speed-limit=10M",
                # data from the first seconds, instead of writing out the
                # whole file first (Windows' default)
                "--file-allocation=none"]
        # The public trackers cover a magnet's dead or missing ones; magnets
        # only. A .torrent file names its own trackers, and aria2 would
        # announce a private torrent to these whenever its own tracker
        # doesn't answer, which private trackers ban accounts for.
        if job["url"].lower().startswith("magnet:"):
            cmd += ["--bt-tracker=" + ",".join(public_trackers())]
    else:
        # a link to a .torrent (or a metalink) is saved as that file; only a
        # torrent download, started on purpose, joins a swarm
        cmd += ["--follow-torrent=false", "--follow-metalink=false"]
    return cmd + [url or job["url"]]


# ---------- links to a site's page rather than the file ----------
#
# A Google Drive or MediaFire link opens the site's page about the file, and
# aria2 would save that page under the file's name. Grab asks the site for
# the file's own address first (again on every start, since MediaFire's
# expire within hours), and checks every finished download for a web page
# sent in place of the file. Pages are recognised by their structure (a
# form's id, a link's id), never by their words, which the sites translate.

class SiteError(Exception):
    """The site won't give the file; the message says what to do instead."""


GOOGLE_FILE_HOST = "drive.usercontent.google.com"
DRIVE_ID = re.compile(r"[A-Za-z0-9_-]{10,}")
DOC_EXPORTS = {"document": "docx", "spreadsheets": "xlsx", "presentation": "pptx"}
DRIVE_FOLDER = ("That's a Google Drive folder, not a file. Open it and download the files from it, "
                "or use Drive's own Download, which makes a zip.")
MEDIAFIRE_KEY = re.compile(r"[A-Za-z0-9]{6,32}")
MEDIAFIRE_FILE_HOST = re.compile(r"download\d*\.mediafire\.com")
PAGE_PEEK = 512 * 1024  # enough of a site's page to find its form or button


def site_host(url):
    try:
        parts = urlsplit(url)
        return parts, (parts.hostname or "").lower()
    except ValueError:
        return None, ""


def drive_target(url):
    """The address of the file behind a Google Drive or Docs link, or None
    if `url` isn't one (or already is the file's address). A Doc becomes its
    Office export. Raises SiteError for a folder."""
    parts, host = site_host(url)
    if host not in ("drive.google.com", "docs.google.com", GOOGLE_FILE_HOST):
        return None
    q = parse_qs(parts.query)
    first = lambda k: (q.get(k) or [""])[0]  # noqa: E731
    segs = [s for s in parts.path.split("/") if s]
    # an account in the path: /file/u/1/d/ID, /drive/u/0/folders/ID
    user = None
    for i in range(len(segs) - 2):
        if segs[i + 1] == "u" and segs[i + 2].isdigit():
            user = segs[i + 2]
            segs = segs[:i + 1] + segs[i + 3:]
            break
    key = [("resourcekey", first("resourcekey"))] if first("resourcekey") else []
    extra = key + ([("authuser", first("authuser") or user)] if first("authuser") or user else [])

    if host == "drive.google.com" and (segs[:1] == ["drive"] and "folders" in segs
                                       or segs[:1] in (["folderview"], ["embeddedfolderview"])):
        raise SiteError(DRIVE_FOLDER)
    if host == "docs.google.com" and len(segs) >= 3 and segs[1] == "d" and DRIVE_ID.fullmatch(segs[2]):
        if segs[0] in DOC_EXPORTS:
            return (f"https://docs.google.com/{segs[0]}/d/{segs[2]}/export?"
                    + urlencode([("format", DOC_EXPORTS[segs[0]])] + key))
        if segs[0] == "drawings":
            return f"https://docs.google.com/drawings/d/{segs[2]}/export/png" + ("?" + urlencode(key) if key else "")
    file_id = None
    if len(segs) >= 3 and segs[:2] == ["file", "d"]:
        file_id = segs[2]
    elif segs in (["uc"], ["open"], ["download"]):
        if host == GOOGLE_FILE_HOST and first("confirm"):
            return None  # the browser's own "Download anyway" link: the file already
        file_id = first("id")
    if not (file_id and DRIVE_ID.fullmatch(file_id)):
        return None
    # confirm= skips the "can't scan this file for viruses" page of big files
    return f"https://{GOOGLE_FILE_HOST}/download?" + urlencode(
        [("id", file_id), ("export", "download"), ("confirm", "t")] + extra)


def mediafire_page(url):
    """The file's page for a MediaFire link (its page, or an expiring file
    address), or None if `url` isn't one. Raises SiteError for a folder."""
    parts, host = site_host(url)
    segs = [s for s in parts.path.split("/") if s] if parts else []
    if MEDIAFIRE_FILE_HOST.fullmatch(host):
        # /<ticket>/<key>/<name>: the ticket expires, the key doesn't
        key = segs[1] if len(segs) >= 3 else None
    elif host in ("mediafire.com", "www.mediafire.com"):
        if segs[:1] == ["folder"]:
            raise SiteError("That's a MediaFire folder, not a file. Open it and download the files from it.")
        if len(segs) >= 2 and segs[0] in ("file", "file_premium", "download", "view"):
            key = segs[1]
        elif not segs and MEDIAFIRE_KEY.fullmatch(parts.query or ""):
            key = parts.query  # mediafire.com/?<key>
        else:
            return None
    else:
        return None
    return f"https://www.mediafire.com/file/{key}" if key and MEDIAFIRE_KEY.fullmatch(key) else None


class PageReader(HTMLParser):
    """The bits of a site's page Grab looks for: Drive's download form, with
    its hidden inputs; MediaFire's download button; Drive's error text."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.form = None        # (action, method) of form#download-form
        self.inputs = []        # its hidden inputs, in order
        self.button = None      # href of a#downloadButton
        self.error = []         # text of .uc-error-caption / .uc-error-subcaption
        self._in_form = False
        self._err_depth = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and a.get("id") == "download-form":
            self.form = (a.get("action") or "", (a.get("method") or "get").lower())
            self._in_form = True
        elif tag == "input" and self._in_form and (a.get("type") or "").lower() == "hidden" and a.get("name"):
            self.inputs.append((a["name"], a.get("value") or ""))
        elif tag == "a" and a.get("id") == "downloadButton" and a.get("href"):
            self.button = self.button or a["href"]
        if self._err_depth:
            self._err_depth += 1
        elif {"uc-error-caption", "uc-error-subcaption"} & set((a.get("class") or "").split()):
            self._err_depth = 1

    def handle_endtag(self, tag):
        if tag == "form":
            self._in_form = False
        if self._err_depth:
            self._err_depth -= 1

    def handle_data(self, data):
        if self._err_depth and data.strip():
            self.error.append(data.strip())


def job_cookie_jar(job):
    """The cookies handed over for the job, for Python's own requests (the
    same file aria2 reads; http.cookiejar's reader skips HttpOnly ones)."""
    from http.cookiejar import Cookie, CookieJar
    jar = CookieJar()
    path = cookie_path(job["id"])
    if job.get("cookies") != THIS_BROWSER or not path.exists():
        return jar
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return jar
    for line in lines:
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif line.startswith("#") or not line.strip():
            continue
        f = line.split("\t")
        if len(f) != 7:
            continue
        domain, sub, path_, secure, expires, name, value = f
        jar.set_cookie(Cookie(
            0, name, value, None, False, domain, sub == "TRUE", domain.startswith("."),
            path_, True, secure == "TRUE", int(expires) if expires.isdigit() and expires != "0" else None,
            expires == "0", None, None, {}))
    return jar


def site_get(job, url, page=False):
    """GET `url` as aria2 would (the job's cookies and referer), following
    redirects. Returns (status, final url, content type, start of the body
    if it's a web page). A file's body isn't read: its first byte is asked
    for, so this costs the site next to nothing."""
    from http.client import HTTPException
    from urllib.error import HTTPError
    from urllib.request import HTTPCookieProcessor, Request, build_opener
    headers = {"User-Agent": "aria2/1.37.0"}
    if job.get("page"):
        headers["Referer"] = job["page"]
    if not page:
        headers["Range"] = "bytes=0-0"
    opener = build_opener(HTTPCookieProcessor(job_cookie_jar(job)))
    try:
        r = opener.open(Request(url, headers=headers), timeout=20)
    except HTTPError as e:
        r = e
    except (OSError, ValueError, HTTPException) as e:
        host = site_host(url)[1]
        raise SiteError(f"Couldn't reach {host}: {getattr(e, 'reason', e)}") from e
    with r:
        ctype = (r.headers.get("Content-Type") or "").lower()
        try:
            body = r.read(PAGE_PEEK).decode("utf-8", "replace") if "html" in ctype else ""
        except (OSError, ValueError, AttributeError, HTTPException):  # cut off, or no body
            body = ""
        return getattr(r, "status", None) or r.code, r.geturl(), ctype, body


def resolve_drive(job, target):
    """The address aria2 gets for a Drive file: `target` itself, once Drive
    answers it with the file; through the "Download anyway" form if Drive
    still shows it."""
    login_hint = ("Turn on Settings → Use my browser login → This browser, sign in to Google "
                  "in this browser, and press Retry.")
    for _ in range(2):
        status, final, ctype, body = site_get(job, target)
        fhost = site_host(final)[1]
        if fhost == "accounts.google.com" or fhost.endswith(".accounts.google.com"):
            raise SiteError("This Google Drive file isn't shared with everyone. " + login_hint)
        # 416: an empty file has no byte 0
        if (status < 400 or status == 416) and "html" not in ctype:
            return target
        page = PageReader()
        page.feed(body)
        if page.form and page.form[1] == "get":
            nxt = page.form[0]
            if site_host(nxt)[1] == GOOGLE_FILE_HOST and nxt.startswith("https://") and page.inputs:
                target = nxt.split("?")[0] + "?" + urlencode(page.inputs)
                continue
        # the page's lines and its link's text, as one sentence
        said = re.sub(r"\s+([.,])", r"\1", re.sub(r"\s+", " ", " ".join(page.error)))[:300]
        if said:
            raise SiteError(f"Google Drive said: {said}")
        if status in (401, 403, 404):
            raise SiteError("Google Drive won't give this file: it doesn't exist, or isn't shared "
                            "with you. " + login_hint)
        raise SiteError("Google Drive sent a web page instead of the file. Open the link in the "
                        "browser and download it from there.")
    raise SiteError("Google Drive kept asking to confirm the download. Open the link in the "
                    "browser and download it from there.")


def resolve_mediafire(job, page_url):
    """Today's address of the file on a MediaFire page."""
    status, final, ctype, body = site_get(job, page_url, page=True)
    if status == 404:
        raise SiteError("MediaFire says this file doesn't exist (any more).")
    page = PageReader()
    page.feed(body)
    href = page.button or ""
    if href and MEDIAFIRE_FILE_HOST.fullmatch(site_host(href)[1]) and href.startswith("https://"):
        return href
    raise SiteError("MediaFire didn't show a download button (the file may be gone, or the site "
                    "wants a browser check). Open the link in the browser and download it from there.")


def site_url(job):
    """The address aria2 should download for a file job: the site's file
    address for a Drive or MediaFire link, else the job's own URL."""
    url = job["url"]
    if (target := drive_target(url)) is not None:
        return resolve_drive(job, target)
    if (page := mediafire_page(url)) is not None:
        return resolve_mediafire(job, page)
    return url


WEB_PAGE_COMMENT = re.compile(rb"<!--.*?-->", re.S)
WEB_PAGE_START = re.compile(rb"\s*<(!doctype\s+html|html[\s>])", re.I)
WEB_PAGE_EXTS = {".htm", ".html", ".xhtml", ".shtml", ".mht", ".mhtml"}


def site_of(url):
    """The site name for a link site_url() asks about first, else None."""
    try:
        if drive_target(url) is not None:
            return "Google Drive"
        if mediafire_page(url) is not None:
            return "MediaFire"
    except SiteError:
        return "Google Drive" if site_host(url)[1].endswith("google.com") else "MediaFire"
    return None


def set_aside_page(path):
    """Rename a web page saved under a file's name to <name>.html (never over
    an existing file), so it isn't mistaken for the file. The new path, or
    None if it couldn't be renamed."""
    for n in range(100):
        new = path.with_name(path.name + (f".{n}" if n else "") + ".html")
        if new.exists():
            continue
        try:
            # exists() above; os.rename refuses an existing target on
            # Windows, and on Linux only a name taken in this instant is lost
            os.rename(path, new)
            return new
        except FileExistsError:
            continue
        except OSError:
            return None
    return None


def is_web_page(path):
    """A finished download that is a web page, though its name says it isn't
    one: the site's login, error or "click to download" page."""
    p = Path(path)
    if p.suffix.lower() in WEB_PAGE_EXTS:
        return False
    try:
        with open(p, "rb") as f:
            head = f.read(4096)
    except OSError:
        return False
    # comments first, separately: one pattern for both backtracks badly
    head = WEB_PAGE_COMMENT.sub(b"", head.lstrip(b"\xef\xbb\xbf"))
    return bool(WEB_PAGE_START.match(head))


# ---------- cloud torrents ----------
#
# A magnet can go to a cloud service (TorBox) or to the user's own rqbit
# server instead of the swarm. That downloads it on a well-connected machine
# (often at once: popular torrents are already in TorBox's cache), and Grab
# then fetches the finished files over HTTPS with aria2, like any other link.
# If the cloud refuses the torrent or makes no progress, the job falls back to
# the normal peer-to-peer download. Magnets only: a .torrent file may come
# from a private tracker, which bans accounts whose torrents end up elsewhere.
#
# The settings, API key and password included, live in cloud.json, readable
# by this user only. The extension can set them but never reads them back.

CLOUD_PATH = STATE_DIR / "cloud.json"
CLOUD_PROVIDERS = ("torbox", "rqbit")
CLOUD_POLL = 4         # seconds between status checks
CLOUD_STALL = 600      # no progress in the cloud for this long: peer-to-peer instead
CLOUD_UNREACHABLE = 120  # status checks failing for this long: peer-to-peer instead
TORBOX_API = "https://api.torbox.app/v1/api"


class CloudError(Exception):
    """The cloud refused or failed; the message is shown to the user."""


def read_cloud():
    try:
        with open(CLOUD_PATH, encoding="utf-8") as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def write_cloud(c):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CLOUD_PATH.with_suffix(f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(c, f)
    for _ in range(40):
        try:
            os.replace(tmp, CLOUD_PATH)
            return
        except PermissionError:  # Windows: a worker is reading it right now
            time.sleep(0.05)
    tmp.unlink(missing_ok=True)
    raise OSError("couldn't save the cloud settings (file in use)")


def cloud_public(c):
    """The settings the popup may see: never the API key or the password."""
    return {"provider": c.get("provider") or "", "rqbit_url": c.get("rqbit_url") or "",
            "rqbit_user": c.get("rqbit_user") or "",
            "torbox_key_set": bool(c.get("torbox_key")), "rqbit_pass_set": bool(c.get("rqbit_pass"))}


def cloud_value(v):
    return isinstance(v, str) and len(v) <= 1024 and not any(ord(ch) < 32 for ch in v)


def cmd_cloud(msg):
    action = msg.get("action")
    c = read_cloud()
    if action == "get":
        return dict(cloud_public(c), ok=True)
    if action == "set":
        new = dict(c)
        provider = msg.get("provider", c.get("provider") or "")
        if provider not in ("",) + CLOUD_PROVIDERS:
            return {"ok": False, "error": "unknown cloud service"}
        new["provider"] = provider
        # a field left out (or null) keeps what's saved; "" clears it
        for k in ("torbox_key", "rqbit_url", "rqbit_user", "rqbit_pass"):
            if msg.get(k) is None:
                continue
            if not cloud_value(msg[k]):
                return {"ok": False, "error": f"{k.replace('_', ' ')}: too long or has control characters"}
            # a password may start or end with a space; nothing else may
            new[k] = msg[k] if k == "rqbit_pass" else msg[k].strip()
        new["rqbit_url"] = (new.get("rqbit_url") or "").rstrip("/")
        if new["rqbit_url"] and not (valid_url(new["rqbit_url"]) and urlsplit(new["rqbit_url"]).hostname):
            return {"ok": False, "error": "the server address must start with https:// (or http://)"}
        if ":" in (new.get("rqbit_user") or ""):
            return {"ok": False, "error": "the username can't contain a colon"}
        write_cloud(new)
        return dict(cloud_public(new), ok=True)
    if action == "test":
        client = cloud_client(c)
        if not client:
            return {"ok": False, "error": "Choose a service and fill in its details first."}
        try:
            client.check()
        except CloudError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "info": f"Connected to {client.name}."}
    return {"ok": False, "error": "unknown cloud action"}


COMMANDS["cloud"] = cmd_cloud


def http_json(method, url, headers=None, data=None, timeout=20):
    """(status, parsed JSON or None, raw body). Raises CloudError when the
    server can't be reached at all."""
    import http.client
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen
    if method == "POST" and data is None:
        data = b""  # some proxies refuse a POST without a Content-Length
    req = Request(url, data=data, method=method,
                  headers=dict({"User-Agent": f"Grab/{VERSION}", "Accept": "application/json"}, **(headers or {})))
    try:
        with urlopen(req, timeout=timeout) as r:
            status, body = r.status, r.read(8 * 1024 * 1024)
    except HTTPError as e:
        status = e.code
        try:
            body = e.read(64 * 1024)
        except (OSError, http.client.HTTPException):
            body = b""
    except (URLError, OSError, ValueError, http.client.HTTPException) as e:
        raise CloudError(f"couldn't reach {urlsplit(url).hostname} ({getattr(e, 'reason', e)})") from e
    try:
        parsed = json.loads(body.decode("utf-8", "replace")) if body.strip() else None
    except ValueError:
        parsed = None
    return status, parsed, body


def multipart(fields):
    boundary = "grab" + uuid.uuid4().hex
    body = "".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
                   for k, v in fields.items()) + f"--{boundary}--\r\n"
    return body.encode("utf-8"), f"multipart/form-data; boundary={boundary}"


def human_rate(bps):
    try:
        bps = float(bps)
    except (TypeError, ValueError):
        return ""
    for unit in ("B", "KiB", "MiB", "GiB"):
        if bps < 1024 or unit == "GiB":
            return f"{bps:.0f}{unit}/s" if unit == "B" else f"{bps:.1f}{unit}/s"
        bps /= 1024
    return ""


def human_eta(seconds):
    try:
        s = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    if s <= 0 or s > 30 * 86400:
        return ""
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h{m:02d}m" if h else (f"{m}m{s:02d}s" if m else f"{s}s")


class CloudGone(CloudError):
    """The cloud has given up on this torrent: no point asking again."""


def magnet_hash(magnet):
    """The magnet's BitTorrent v1 info hash as 40 hex digits, or None."""
    m = re.search(r"[?&]xt=urn:btih:([0-9a-z]+)", magnet or "", re.I)
    h = m.group(1) if m else ""
    if re.fullmatch(r"[0-9a-fA-F]{40}", h):
        return h.lower()
    if len(h) == 32:  # the older base32 form
        import base64
        try:
            return base64.b32decode(h.upper()).hex()
        except ValueError:
            return None
    return None


def call_until_stopped(stop, fn, *args):
    """fn(*args) in a thread, so a pause or cancel needn't wait for a slow
    answer. (True, result) when it finished; (False, None) if stopped first."""
    box = {}

    def run():
        try:
            box["result"] = fn(*args)
        except Exception as e:
            box["error"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    while t.is_alive():
        if stop.paused or stop.cancelled:
            return False, None
        t.join(0.25)
    if "error" in box:
        raise box["error"]
    return True, box.get("result")


class TorBox:
    """TorBox's API (api.torbox.app/v1/api), with the user's API key."""
    name = "TorBox"

    def __init__(self, key):
        self.key = key

    def ref_for(self, magnet):
        return None  # TorBox's id comes back from the (quick) add

    def find(self, magnet):
        """The account's own copy of this torrent, if it has one already: used,
        but left there afterwards (it isn't Grab's to remove)."""
        h = magnet_hash(magnet)
        if not h:
            return None
        page = 1000
        for offset in range(0, 50 * page, page):
            data = self.call("GET", "/torrents/mylist", {"bypass_cache": "true", "offset": offset, "limit": page})
            data = data if isinstance(data, list) else []
            for d in data:
                if isinstance(d, dict) and str(d.get("hash") or "").lower() == h and d.get("id") is not None:
                    return {"id": int(d["id"]), "ours": False}
            if len(data) < page:
                return None
        return None

    def call(self, method, path, query=None, form=None, body=None):
        url = TORBOX_API + path + ("?" + urlencode(query) if query else "")
        headers, data = {"Authorization": "Bearer " + self.key}, None
        if form is not None:
            data, headers["Content-Type"] = multipart(form)
        elif body is not None:
            data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
        status, j, _ = http_json(method, url, headers, data)
        j = j if isinstance(j, dict) else {}
        if status == 401:
            raise CloudError("TorBox didn't accept the API key. Check it in Grab's Settings.")
        if status >= 400 or not j.get("success"):
            detail = str(j.get("detail") or j.get("error") or f"HTTP {status}")[:300]
            if status == 404 or re.search(r"not.?found|doesn.?t exist|does not exist|no such", detail, re.I):
                raise CloudGone(f"TorBox: {detail}")
            raise CloudError(f"TorBox: {detail}")
        return j.get("data")

    def check(self):
        self.call("GET", "/user/me")

    def add(self, magnet):
        data = self.call("POST", "/torrents/createtorrent", form={"magnet": magnet, "allow_zip": "false"})
        data = data if isinstance(data, dict) else {}
        if data.get("torrent_id") is not None:
            return {"id": int(data["torrent_id"])}
        if data.get("queued_id") is not None:
            # every download slot of the plan is busy; don't leave it waiting there
            try:
                self.call("POST", "/queued/controlqueued",
                          body={"queued_id": int(data["queued_id"]), "operation": "delete"})
            except CloudError:
                pass
            raise CloudError("TorBox: all your download slots are busy")
        raise CloudError("TorBox didn't say which torrent it added")

    def _item(self, ref):
        data = self.call("GET", "/torrents/mylist", {"id": ref["id"], "bypass_cache": "true"})
        if isinstance(data, list):
            data = next((d for d in data if isinstance(d, dict) and d.get("id") == ref["id"]), None)
        if not isinstance(data, dict):
            raise CloudGone("TorBox no longer has this torrent")
        return data

    def status(self, ref):
        d = self._item(ref)
        try:
            p = float(d.get("progress") or 0)
        except (TypeError, ValueError):
            p = 0.0
        state = str(d.get("download_state") or "")
        if re.search(r"error|fail", state, re.I):
            raise CloudGone(f"TorBox: {state}")
        return {"percent": min(p * 100 if p <= 1 else p, 100.0),
                "done": bool(d.get("download_finished") and d.get("download_present")),
                "speed": human_rate(d.get("download_speed")), "eta": human_eta(d.get("eta")),
                "state": state, "name": d.get("name") or ""}

    def files(self, ref):
        d = self._item(ref)
        files = [(int(f["id"]), str(f.get("name") or f.get("short_name") or ""), int(f.get("size") or 0))
                 for f in d.get("files") or [] if isinstance(f, dict) and f.get("id") is not None]
        return str(d.get("name") or ""), files

    def link(self, ref, file_id):
        # the key goes in the query string here: TorBox's own rule for this one call
        url = self.call("GET", "/torrents/requestdl", {"token": self.key, "torrent_id": ref["id"],
                                                       "file_id": file_id, "zip_link": "false"})
        if not valid_url(url) or re.search(r"\s", url):
            raise CloudError("TorBox didn't send a download link")
        return url, {}

    def delete(self, ref):
        self.call("POST", "/torrents/controltorrent", body={"torrent_id": ref["id"], "operation": "delete"})


class Rqbit:
    """The user's own rqbit server (github.com/ikatson/rqbit), its HTTP API."""
    name = "your server"

    def __init__(self, url, user, password):
        self.base = url.rstrip("/")
        self.auth = {}
        if user or password:
            import base64
            token = base64.b64encode(f"{user}:{password}".encode()).decode()
            self.auth = {"Authorization": "Basic " + token}

    def call(self, method, path, data=None, ctype=None, timeout=20):
        headers = dict(self.auth)
        if ctype:
            headers["Content-Type"] = ctype
        status, j, body = http_json(method, self.base + path, headers, data, timeout)
        if status == 401:
            raise CloudError("Your server didn't accept the username or password.")
        if status == 404:
            raise CloudGone("your server no longer has this torrent")
        if status >= 400:
            text = (j.get("human_readable") if isinstance(j, dict) else None) or \
                body.decode("utf-8", "replace").strip()
            raise CloudError(f"your server: HTTP {status} {str(text)[:300]}".strip())
        return j

    def check(self):
        try:
            ok = isinstance(self.call("GET", "/torrents"), dict)
        except CloudGone:
            ok = False
        if not ok:
            raise CloudError("That address answers, but it isn't an rqbit server. Check the address.")

    def find(self, magnet):
        ref = self.ref_for(magnet)
        if not ref:
            return None
        try:
            self.call("GET", f"/torrents/{ref['id']}")
        except CloudGone:
            return None
        return dict(ref, ours=False)

    def ref_for(self, magnet):
        """rqbit takes the info hash in place of its own id: known before the
        (slow) add answers, and the same after a restart of the server."""
        h = magnet_hash(magnet)
        return {"id": h} if h else None

    def add(self, magnet):
        # rqbit answers only once it has the torrent's metadata from peers,
        # which can take minutes; it gives up after timeout_ms
        j = self.call("POST", f"/torrents?overwrite=true&timeout_ms={CLOUD_STALL * 1000}",
                      magnet.encode(), "text/plain", timeout=CLOUD_STALL + 60)
        if not isinstance(j, dict) or j.get("id") is None:
            raise CloudError("your server didn't say which torrent it added")
        return self.ref_for(magnet) or {"id": int(j["id"])}

    def status(self, ref):
        s = self.call("GET", f"/torrents/{ref['id']}/stats/v1")
        if not isinstance(s, dict):
            raise CloudError("your server sent no status")
        if s.get("state") == "error":
            raise CloudGone(f"your server: {s.get('error') or 'error'}")
        try:
            pct = 100.0 * float(s.get("progress_bytes") or 0) / float(s.get("total_bytes") or 0)
        except (TypeError, ValueError, ZeroDivisionError):
            pct = 0.0
        live = s.get("live") if isinstance(s.get("live"), dict) else {}
        speed = (live.get("download_speed") or {}).get("human_readable") or ""
        eta = (live.get("time_remaining") or {}).get("human_readable") or ""
        return {"percent": min(pct, 100.0), "done": bool(s.get("finished")), "speed": str(speed),
                "eta": str(eta), "state": str(s.get("state") or ""), "name": ""}

    def files(self, ref):
        d = self.call("GET", f"/torrents/{ref['id']}")
        d = d.get("details", d) if isinstance(d, dict) else {}
        out = []
        for i, f in enumerate(d.get("files") or []):
            if not isinstance(f, dict) or f.get("included") is False:
                continue
            parts = f.get("components") or [f.get("name") or f"file{i}"]
            out.append((i, "/".join(str(p) for p in parts), int(f.get("length") or 0)))
        return str(d.get("name") or ""), out

    def link(self, ref, file_id):
        return f"{self.base}/torrents/{ref['id']}/stream/{file_id}", self.auth

    def delete(self, ref):
        # removes it from the server, files included: Grab has them now
        self.call("POST", f"/torrents/{ref['id']}/delete")


def cloud_client(c, provider=None):
    provider = provider or c.get("provider")
    if provider == "torbox" and c.get("torbox_key"):
        return TorBox(c["torbox_key"])
    if provider == "rqbit" and c.get("rqbit_url"):
        return Rqbit(c["rqbit_url"], c.get("rqbit_user") or "", c.get("rqbit_pass") or "")
    return None


def cloud_for(kind, url):
    """The cloud service a new torrent job should use, or None for peer-to-peer."""
    if kind != "torrent" or not url.lower().startswith("magnet:"):
        return None
    c = read_cloud()
    return c["provider"] if cloud_client(c) else None


def cloud_forget(job, client=None):
    """Remove the job's torrent from the cloud, if Grab put it there. False
    if the service couldn't be reached: the reference stays for another try."""
    ref = job.get("cloud_ref")
    if not ref:
        return True
    if ref.get("ours") is not False:
        client = client or cloud_client(read_cloud(), ref.get("via") or job.get("cloud"))
        if client:
            try:
                client.delete(ref)
            except CloudGone:
                pass  # not there any more: fine
            except Exception as e:
                log(f"job {job['id']}: couldn't remove it from {client.name}: {e}")
                return False
    job["cloud_ref"] = None
    job["cloud_added"] = False
    return True


def forget_path(job_id):
    """One queued removal from the cloud, for one job."""
    return COOKIES_DIR / f"forget-{job_path(job_id).stem}-{uuid.uuid4().hex[:8]}.json"


def forget_pending(job_id):
    return any(COOKIES_DIR.glob(f"forget-{job_path(job_id).stem}-*.json"))


def forget_later(jobs):
    """Remove these jobs' torrents from the cloud in a background process, so
    the popup doesn't wait for a slow or unreachable service. Each waits in
    its own file until the service confirms; failures are tried again the
    next time (Cancel, Clear)."""
    jobs = [j for j in jobs if j.get("cloud_ref")]
    COOKIES_DIR.mkdir(parents=True, exist_ok=True)
    if not WINDOWS:
        os.chmod(COOKIES_DIR, 0o700)
    for j in jobs:
        entry = {"id": j["id"], "cloud": j.get("cloud"), "cloud_ref": j["cloud_ref"],
                 "queued": time.time(), "tries": 0}
        fd = os.open(forget_path(j["id"]), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(entry, f)
    if jobs or any(COOKIES_DIR.glob("forget-*.json")):
        spawn_detached([worker_python(), os.path.abspath(__file__), "--forget-cloud"])


def run_forget():
    """The background half of forget_later(): every queued removal. Two of
    these at once are harmless: removing a torrent twice finds it gone."""
    for path in sorted(COOKIES_DIR.glob("forget-*.json")):
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # being written, or taken by another run
        if not (isinstance(job, dict) and isinstance(job.get("cloud_ref"), dict) and job.get("id")):
            drop(path)
            continue
        if cloud_forget(job):
            drop(path)
            continue
        # stays queued for the next try, but not for ever: a key that was
        # changed, or a service that's gone, would keep it there otherwise
        job["tries"] = int(job.get("tries") or 0) + 1
        if job["tries"] >= FORGET_TRIES or time.time() - float(job.get("queued") or 0) > FORGET_DAYS * 86400:
            log(f"job {job['id']}: gave up removing it from the cloud ({job['cloud_ref']}); remove it there by hand")
            drop(path)
            continue
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(job, f)
            os.replace(tmp, path)
        except OSError:
            drop(tmp)
    return 0


FORGET_TRIES = 20
FORGET_DAYS = 7


def drop(path):
    """Remove a file if it can be: on Windows another process may have it open."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


WINDOWS_RESERVED = re.compile(r"(con|prn|aux|nul|conin\$|conout\$|(com|lpt)[0-9\u00b9\u00b2\u00b3])(\..*)?$", re.I)


def safe_part(name, fallback="file"):
    """One file or folder name from a torrent, safe on Windows and Linux:
    safe_name(), plus no reserved device names, and a long name keeps its
    extension when shortened."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").strip(" .")
    if len(name) > 150:
        stem, dot, ext = name.rpartition(".")
        if dot and stem and 0 < len(ext) <= 8:
            name = stem[:140].rstrip(" .") + "." + ext
        else:
            name = name[:150].rstrip(" .")
    if WINDOWS_RESERVED.match(name):
        name = "_" + name
    return name or fallback


def safe_relpath(path):
    """A file path from a torrent, made safe to put under the downloads folder:
    no absolute paths, no "..", every part a safe file name."""
    parts = [p for p in re.split(r"[/\\]+", path or "") if p not in ("", ".", "..")]
    return [safe_part(p) for p in parts]


def cloud_targets(job, name, files):
    """Where each cloud file goes: [(file id, directory, file name, size)].
    One file goes straight into the downloads folder; several go into a
    folder named after the torrent, chosen once so a resume finds it again."""
    if len(files) == 1:
        fid, path, size = files[0]
        parts = safe_relpath(path) or [safe_part(name, "download")]
        return [(fid, OUT_DIR, parts[-1], size)]
    if not job.get("cloud_dir"):
        base = safe_part(name or job.get("title"), "torrent")
        folder, n = OUT_DIR / base, 2
        while folder.exists():
            folder, n = OUT_DIR / f"{base} ({n})", n + 1
        job["cloud_dir"] = str(folder)
    folder = Path(job["cloud_dir"])
    rels = [safe_relpath(p) or [f"file{fid}"] for fid, p, _ in files]
    # TorBox names files "Torrent name/file"; that folder is ours already
    firsts = {r[0] for r in rels}
    if len(firsts) == 1 and all(len(r) > 1 for r in rels):
        rels = [r[1:] for r in rels]
    return [(fid, folder.joinpath(*rel[:-1]), rel[-1], size)
            for (fid, _, size), rel in zip(files, rels)]


def cloud_fallback(job, client, why):
    """Give the job to the normal peer-to-peer download, and say why."""
    cloud_forget(job, client)  # if that fails, Clear tries again later
    job["cloud"] = None
    job["note"] = f"{why.rstrip('.')}. Downloading peer-to-peer instead."
    job.update(percent=None, speed="Finding peers…", eta="")
    log(f"job {job['id']}: cloud failed ({why}); peer-to-peer instead")
    write_job(job, final=True)
    return None


def no_links(text):
    """A message without web addresses in it: a download link can carry a key."""
    return re.sub(r"\S+://\S+", "<link>", str(text))


def run_cloud(job, stop):
    """The cloud part of a torrent job. (rc, tail) when the job ended here
    (done, failed, paused or cancelled); None to download it peer-to-peer."""
    try:
        return cloud_steps(job, stop)
    except Exception as e:
        # an answer shaped like nothing seen before, a file name the disk
        # refuses...: an error the user can Retry, not a dead worker
        log(f"job {job['id']}: cloud download failed: {no_links(repr(e))}")
        job["cloud_error"] = no_links(f"Cloud download failed: {e or type(e).__name__}")[:300]
        return 1, []


def cloud_file_size(path):
    """The size of a file aria2 has finished (no control file left), or None."""
    try:
        p = Path(path)
        if p.is_file() and not Path(f"{p}.aria2").exists():
            return p.stat().st_size
    except (OSError, TypeError, ValueError):
        pass
    return None


def cloud_steps(job, stop):
    via = job.get("cloud")
    client = cloud_client(read_cloud(), via)
    if not client:
        return cloud_fallback(job, None, "The cloud service isn't set up any more")
    # Retry right after Cancel: let the removal of the old copy land first, or
    # the lookup below would find that copy just before it disappears
    waited = time.time()
    while forget_pending(job["id"]) and time.time() - waited < 60:
        job["speed"] = f"Waiting for {client.name} to remove the old copy…"
        write_job(job)
        if wait_or_stop(stop, 1):
            return 1, []

    # 1. hand the magnet over (unless the service has it already)
    if not job.get("cloud_added"):
        job["speed"] = f"Sending to {client.name}…"
        write_job(job)
        try:
            # a job paused during its own add has a ref already: that copy is
            # Grab's, not one the user had before
            ref = None if job.get("cloud_ref") else client.find(job["url"])
            finished = True
            if ref is None:
                # rqbit: known before its slow add answers, so a pause or
                # cancel meanwhile can still find it. Adding again is harmless.
                early = job.get("cloud_ref") or client.ref_for(job["url"])
                job["cloud_ref"] = dict(early, via=via) if early else None
                write_job(job, final=True)
                if early:
                    finished, ref = call_until_stopped(stop, client.add, job["url"])
                else:
                    ref = client.add(job["url"])  # TorBox answers at once
        except CloudError as e:
            return cloud_fallback(job, client, str(e))
        if finished:
            job.update(cloud_ref=dict(ref, via=via), cloud_added=True)
            write_job(job, final=True)

    # 2. wait until the cloud has all of it
    ref = job.get("cloud_ref")
    best, best_at, failing_since = -1.0, time.time(), None
    while not (stop.paused or stop.cancelled):
        try:
            st = client.status(ref)
        except CloudGone as e:
            return cloud_fallback(job, client, str(e))
        except CloudError as e:
            # a moment without network shouldn't throw away what the cloud has
            failing_since = failing_since or time.time()
            if time.time() - failing_since > CLOUD_UNREACHABLE:
                return cloud_fallback(job, client, str(e))
        else:
            failing_since = None
            if st["done"]:
                break
            job["percent"], job["eta"] = st["percent"], st["eta"]
            job["speed"] = " ".join(filter(None, [f"In {client.name}", st["speed"]]))
            write_job(job)
            # at 100% it's only moving the files into place: give that longer
            limit = CLOUD_STALL * (3 if st["percent"] >= 99.9 else 1)
            if st["percent"] > best + 0.01:
                best, best_at = st["percent"], time.time()
            elif time.time() - best_at > limit:
                return cloud_fallback(job, client, f"No progress in {client.name} for {int(limit // 60)} minutes")
        wait_or_stop(stop, CLOUD_POLL)
    if stop.cancelled:
        cloud_forget(job, client)
    if stop.paused or stop.cancelled:
        return 1, []

    # 3. fetch the finished files over HTTPS
    def failed(msg):
        job["cloud_error"] = no_links(msg)[:300]
        return 1, []
    try:
        name, files = client.files(ref)
    except CloudError as e:
        return failed(str(e))
    if not files:
        return failed(f"{client.name} has no files for this torrent")
    targets = cloud_targets(job, name or job.get("title"), files)
    total = sum(t[3] for t in targets)
    # what earlier runs fetched, if it's still there as it was: [path, size]
    fetched = {k: v for k, v in (job.get("cloud_files") or {}).items()
               if isinstance(v, list) and len(v) == 2 and cloud_file_size(v[0]) == v[1]}
    done_bytes = sum(t[3] for t in targets if str(t[0]) in fetched)
    job.update(cloud_files=fetched, percent=100.0 * done_bytes / total if total else 0.0,
               speed=f"Fetching from {client.name}…", eta="")
    write_job(job, final=True)
    for fid, folder, fname, size in targets:
        if str(fid) in fetched:
            continue
        try:
            url, headers = client.link(ref, fid)
        except CloudError as e:
            return failed(str(e))
        rc, tail, path = cloud_fetch_file(job, stop, url, headers, folder, fname, size,
                                          done_bytes, total, f"from {client.name}")
        # only "Download complete" counts: aria2 closed from outside (an
        # update, Task Manager) also exits with 0. aria2 checks the length the
        # server sent; the service's own figure can differ (rounding), so it
        # only goes in the log.
        got = cloud_file_size(path) if rc == 0 and path else None
        if got is not None:
            if size and got != size:
                log(f"job {job['id']}: {client.name} said {size} bytes, the server sent {got}")
            fetched[str(fid)] = [path, got]
            done_bytes += size
            job["cloud_files"] = fetched
            write_job(job, final=True)
        elif not (stop.paused or stop.cancelled):
            return failed(f"Fetching from {client.name} failed: {aria2_reason(tail, rc)}")
        if stop.paused or stop.cancelled:
            if stop.cancelled:
                cloud_forget(job, client)
            return 1, []
    job["file"] = job["cloud_dir"] if len(targets) > 1 else fetched[str(targets[0][0])][0]
    # Grab has it all now: free the cloud slot (TorBox) or the server's disk (rqbit)
    cloud_forget(job, client)
    return 0, []


def aria2_reason(tail, rc):
    """Why a cloud file didn't arrive, in aria2's words but without the link."""
    if rc == 0:
        return "aria2 stopped before the file was complete"
    for line in reversed(tail):
        m = re.search(r"errorCode=\d+\s+(.*)", line)
        if m:
            return no_links(re.sub(r"\s*URI=\S+", "", m.group(1))).strip()[:300] or f"exit code {rc}"
    return f"exit code {rc}"


def wait_or_stop(stop, seconds):
    """Sleep, but wake for a pause or cancel. True if one came."""
    end = time.time() + seconds
    while time.time() < end and not (stop.paused or stop.cancelled):
        time.sleep(0.25)
    return stop.paused or stop.cancelled


def cloud_spec_path(job_id):
    return COOKIES_DIR / f"{job_path(job_id).stem}.cloud"


def cloud_fetch_file(job, stop, url, headers, folder, name, size, done_bytes, total, label):
    """One finished file from the cloud, with aria2. Returns (rc, tail, path):
    path is set only if aria2 said "Download complete"."""
    folder.mkdir(parents=True, exist_ok=True)
    COOKIES_DIR.mkdir(parents=True, exist_ok=True)
    if not WINDOWS:
        os.chmod(COOKIES_DIR, 0o700)
    # the link, and a password if there is one, go to aria2 in a file only this
    # user can read, not on its command line (which every user can see)
    spec = cloud_spec_path(job["id"])
    lines = [url, f"  dir={folder}", f"  out={name}"]
    lines += [f"  header={k}: {v}" for k, v in headers.items()]
    if any(c in "".join(lines) for c in "\r\0") or any("\n" in l for l in lines):
        raise CloudError("a link or name with a line break in it")
    tail, path, last_write = [], None, 0.0
    try:
        fd = os.open(spec, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")
        cmd = [which("aria2c"), "-x", "16", "-s", "16", "-k", "1M",
               "--auto-file-renaming=true", "--allow-overwrite=false", "--auto-save-interval=5",
               "--file-allocation=none", "--show-console-readout=false", "--summary-interval=1",
               "--console-log-level=notice", "--download-result=hide", "--enable-color=false",
               "--follow-torrent=false", "--follow-metalink=false", "-i", str(spec)]
        stop.proc = proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=NO_WINDOW)
        if stop.paused or stop.cancelled:
            if WINDOWS:
                kill_tree(proc)
            else:
                proc.terminate()
        for line in proc.stdout:
            line = line.rstrip("\r\n")
            if m := ARIA_PROGRESS.search(line):
                part = float(m.group(1)) / 100
                job["percent"] = min(100.0 * (done_bytes + part * size) / total, 100.0) \
                    if total else float(m.group(1))
                job["speed"], job["eta"] = f"{label} {m.group(2)}/s", m.group(3) or ""
                if time.time() - last_write > 0.5:
                    write_job(job)
                    last_write = time.time()
            elif m := ARIA_DONE.search(line):
                # aria2 on Windows says C:/Users/...: the system's own form
                path = os.path.normpath(m.group(1).strip())
            elif line.strip():
                tail = (tail + [line])[-15:]
        rc = proc.wait()
    except OSError as e:
        rc = -1
        tail.append(repr(e))
    finally:
        stop.proc = None
        spec.unlink(missing_ok=True)
    return rc, tail, path


def strip(s):
    s = s.strip()
    return "" if s in ("NA", "N/A", "Unknown") else s


class Stop:
    """Pause/cancel requests for the running worker."""
    def __init__(self):
        self.paused = False
        self.cancelled = False
        self.proc = None
        self.finished = threading.Event()


def install_stop_handlers(job, stop):
    if WINDOWS:
        ctl = control_path(job["id"])
        try:
            ctl.unlink(missing_ok=True)  # a stale request from an earlier run
        except OSError:
            pass

        def watch():
            while not stop.finished.wait(0.5):
                try:
                    what = ctl.read_text(encoding="utf-8").strip()
                    ctl.unlink()
                except OSError:  # not there, or locked for a moment: next round
                    continue
                if what in ("pause", "cancel"):
                    if what == "pause":
                        stop.paused = True
                    else:
                        stop.cancelled = True
                    kill_tree(stop.proc)
        threading.Thread(target=watch, daemon=True).start()
        return

    def on_term(_sig, _frm):
        if stop.paused:
            return  # our own killpg from on_pause
        stop.cancelled = True
        if stop.proc and stop.proc.poll() is None:
            stop.proc.terminate()

    def on_pause(_sig, _frm):
        stop.paused = True
        # stop the whole group (yt-dlp and any ffmpeg it started); partial
        # files stay where they are for the resume
        os.killpg(os.getpid(), signal.SIGTERM)

    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)
    signal.signal(signal.SIGUSR1, on_pause)


COOKIE_FAILURE = re.compile(r"cookie database|decrypt|app.?bound|cookies from browser|could not find .* cookies", re.I)


def cookie_error_hint(job, errs):
    """yt-dlp couldn't read a browser's cookie file: say what to pick instead."""
    browser = job.get("cookies")
    if browser not in COOKIE_BROWSERS or not any(COOKIE_FAILURE.search(l) for l in errs):
        return None
    if WINDOWS and browser != "firefox":
        why = f"{browser.capitalize()} locks and encrypts its saved logins on Windows, so they can't be read from disk."
    else:
        why = f"Couldn't read {browser.capitalize()}'s saved logins (is it installed and signed in to this site?)."
    return why + ' In Grab\'s settings, set "Use my browser login" to "This browser", then press Retry.'


def unsupported_hint(job, errs):
    """yt-dlp doesn't know the site and got the page, not the video: say how
    to get the video's own stream instead."""
    if job["kind"] != "video" or job.get("stream") or not any("Unsupported URL" in l for l in errs):
        return None
    return ("Grab couldn't find the video on this page. Play it for a few seconds, then press Download "
            "and pick it under Detected streams.")


def aria2_hint(tail):
    """aria2's own words for these two say little; put them plainly."""
    for l in tail:
        if m := re.search(r"File (.+) exists, but a control file", l):
            # aria2 won't overwrite a file it didn't start (a torrent can't be
            # renamed); name it as seen from the downloads folder
            path = Path(m.group(1))
            try:
                path = path.relative_to(OUT_DIR)
            except ValueError:
                path = Path(path.name)
            return f"{path} is already in {OUT_DIR.name}. Move or rename it, then press Retry."
        if "--bt-stop-timeout" in l:
            return ("No one sharing this torrent sent anything for 10 minutes. "
                    "Press Retry to try again later, or use another link.")
    return None


YTDLP_UPDATE_STAMP = STATE_DIR / "ytdlp-update"
YTDLP_UPDATE_EVERY = 24 * 3600
YTDLP_UPDATE_LOCK = STATE_DIR / "ytdlp-updating"
YTDLP_UPDATE_WAIT = 150  # longer than the update's own 120 s timeout


def take_update_lock():
    """Create the update lock, atomically. False if another update holds it
    (a lock left by an update that died stops counting after a while)."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(YTDLP_UPDATE_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - YTDLP_UPDATE_LOCK.stat().st_mtime <= YTDLP_UPDATE_WAIT:
                    return False
                YTDLP_UPDATE_LOCK.unlink()
            except OSError:
                pass
            continue
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        return True
    return False


def other_video_running(me):
    """Whether a video download other than job `me` has a live worker."""
    for p in JOBS_DIR.glob("*.json") if JOBS_DIR.is_dir() else []:
        job = read_job(p)
        if job and job.get("id") != me and job.get("kind") == "video" and job.get("status") in ACTIVE \
                and worker_alive(job):
            return True
    return False


def maybe_update_ytdlp(me=None):
    """Sites change and an old yt-dlp stops working (YouTube within weeks).
    The copy Grab-Setup.exe ships has no package manager to update it, so
    let it update itself, at most once a day. Runs after a download, so it
    never holds one up. Copies from winget or a distro are left to those.

    yt-dlp.exe reads parts of itself from its own file as it runs, so it must
    not be replaced while another download's yt-dlp is running. A download
    marks itself running, then waits while the lock exists
    (wait_for_ytdlp_update); this takes the lock, then backs off if any other
    video download is running. Whichever comes second sees the other."""
    exe = which("yt-dlp")
    if not (BUNDLED_BIN and exe and Path(exe).resolve().parent == BUNDLED_BIN):
        return
    try:
        if time.time() - YTDLP_UPDATE_STAMP.stat().st_mtime < YTDLP_UPDATE_EVERY:
            return
    except OSError:
        pass  # never checked (setup removes the stamp, so a reinstall checks again)
    try:
        if not take_update_lock():
            return  # another download is updating it
        try:
            if other_video_running(me):
                log("yt-dlp -U: another download is running; after the next one then")
                return
            YTDLP_UPDATE_STAMP.write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
            cmd = [exe, "-U"] + (["--force-ipv4"] if ipv6_broken("https://github.com/") else [])
            r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, encoding="utf-8", errors="replace", timeout=120, creationflags=NO_WINDOW)
        finally:
            YTDLP_UPDATE_LOCK.unlink(missing_ok=True)
        log("yt-dlp -U: " + " | ".join(l for l in r.stdout.splitlines() if l.strip())[-300:])
    except (OSError, subprocess.TimeoutExpired) as e:
        # e.g. offline; tomorrow then
        log(f"yt-dlp -U failed: {e!r}")


def wait_for_ytdlp_update(job, stop):
    """Hold a video download back while yt-dlp updates itself. yt-dlp.exe is a
    PyInstaller program that re-opens its own file by name as it starts, so
    one started while -U swaps the file reads the new file against the old
    one's layout and fails ("Failed to extract script from archive")."""
    shown = False
    while not (stop.paused or stop.cancelled):
        try:
            age = time.time() - YTDLP_UPDATE_LOCK.stat().st_mtime
        except OSError:
            return  # no update running
        if age > YTDLP_UPDATE_WAIT:
            return  # left behind by an update that died
        if not shown:
            job["speed"] = "Waiting for yt-dlp to update…"
            write_job(job)
            shown = True
        time.sleep(0.5)


def run_worker(path):
    path = Path(path)
    job = read_job(path)
    if not job:
        return 1
    # children (yt-dlp -> ffmpeg/deno) need the same tool search path
    os.environ["PATH"] = search_path()
    # handlers first: pause/cancel can arrive as soon as we're marked running
    stop = Stop()
    install_stop_handlers(job, stop)

    with queue_lock() as lock:
        # claimed under the lock, so a Cancel or a second start_waiting() in
        # between can't be overwritten, and two workers never run one job
        if not lock.held:
            log(f"job {job['id']}: queue lock busy, not starting")
            return 0
        job = read_job(path)
        if not job or job.get("status") != "queued" or job.get("waiting") or worker_alive(job):
            return 0  # cancelled before it started, not its turn yet, or taken
        job["pid"] = os.getpid()
        job["status"] = "running"
        write_job(job, final=True)
    # one job per worker process: everything below saves into its folder
    global OUT_DIR
    OUT_DIR = job_out_dir(job)
    # yt-dlp spends a few seconds on extraction (and YouTube's JS challenge)
    # before the first progress line; say so instead of a bare "Working…"
    job["speed"] = {"video": "Fetching video info…", "torrent": "Finding peers…"}.get(job["kind"], "Connecting…")
    if job.get("cloud"):
        job["speed"] = "Contacting the cloud…"
    write_job(job, final=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    rc = tail = None
    if job.get("cloud"):
        got = run_cloud(job, stop)
        if got is not None:
            rc, tail = got
    if rc is None:  # not a cloud job, or the cloud gave it back
        rc, tail = run_downloader(job, stop)
    stop.finished.set()
    return finish_job(job, stop, rc, tail)


def run_downloader(job, stop):
    """yt-dlp or aria2 for the job, until it ends. Returns (rc, tail)."""
    if job["kind"] == "video":
        wait_for_ytdlp_update(job, stop)
    url = job["url"]
    site = site_of(url) if job["kind"] == "file" else None
    if site:
        job["speed"] = f"Asking {site} for the file…"
        write_job(job)
        try:
            done, url = call_until_stopped(stop, site_url, job)
        except SiteError as e:
            job["site_error"] = str(e)
            return 1, [str(e)]
        except Exception as e:  # never die without finish_job()
            log(f"job {job['id']}: asking {site} failed: {e!r}")
            job["site_error"] = f"Couldn't get the file's address from {site}. Press Retry."
            return 1, [repr(e)]
        if not done:
            return 1, []  # paused or cancelled; finish_job says which
    cmd = ytdlp_cmd(job) if job["kind"] == "video" else aria2_cmd(job, url)
    if ipv6_broken(url):
        log(f"job {job['id']}: IPv6 doesn't answer for this site, using IPv4")
        # yt-dlp's command ends "-- URL", aria2's ends "URL": options go before those
        if job["kind"] == "video":
            cmd[-2:-2] = ["--force-ipv4"]
        else:
            cmd[-1:-1] = ["--disable-ipv6=true"]
    tail = []
    last_write = 0.0
    pending = None  # torrent: a progress line, until the FILE: line after it says whose
    try:
        stop.proc = proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=NO_WINDOW)
        if stop.paused or stop.cancelled:  # requested before the downloader existed
            if WINDOWS:
                kill_tree(proc)
            else:
                proc.terminate()
        for line in proc.stdout:
            line = line.rstrip("\r\n")
            changed = False
            if job["kind"] == "video":
                if m := YTDLP_PROGRESS.match(line):
                    pct = strip(m.group(1)).rstrip("%")
                    try:
                        job["percent"] = float(pct)
                    except ValueError:
                        pass
                    job["speed"], job["eta"] = strip(m.group(2)), strip(m.group(3))
                    changed = True
                elif m := YTDLP_TITLE.match(line):
                    if not (job.get("stream") and job["title"]):
                        job["title"] = m.group(1).strip()[:200]
                        changed = True
                elif m := YTDLP_FILE.match(line):
                    job["file"] = m.group(1).strip()
                    changed = True
                elif line.startswith("[Merger]") or line.startswith("[ExtractAudio]"):
                    job["speed"], job["eta"] = "merging…", ""
                    changed = True
            else:
                if m := ARIA_PROGRESS.search(line):
                    if job["kind"] == "torrent":
                        pending = m
                    else:
                        job["percent"] = float(m.group(1))
                        job["speed"], job["eta"] = m.group(2) + "/s", m.group(3) or ""
                        changed = True
                elif line.startswith("FILE: ") and pending:
                    # a magnet's metadata and the .torrent itself are fetched
                    # first ([MEMORY]/[METADATA]): not the download's progress
                    if not line[6:].startswith("[MEMORY]"):
                        job["percent"] = float(pending.group(1))
                        job["speed"], job["eta"] = pending.group(2) + "/s", pending.group(3) or ""
                        changed = True
                    pending = None
                elif (m := ARIA_DONE.search(line)) and not m.group(1).startswith("[MEMORY]"):
                    job["file"] = m.group(1).strip()
                    if not job["title"]:
                        job["title"] = Path(job["file"]).name
                    changed = True
            if line.strip() and not YTDLP_PROGRESS.match(line):
                tail = (tail + [line])[-15:]
            if changed and (time.time() - last_write > 0.5):
                write_job(job)
                last_write = time.time()
        rc = proc.wait()
    except Exception as e:
        rc = -1
        tail.append(repr(e))
    if rc == 0 and job["kind"] == "file" and job.get("file") and is_web_page(job["file"]):
        # the site's login, error or "click to download" page, not the file
        page = set_aside_page(Path(job["file"]))
        log(f"job {job['id']}: got a web page instead of the file, kept as {page}")
        kept = (f"Grab kept it as {page.name}. " if page else
                f"It's still saved as {Path(job['file']).name}, which is that page, not the file. ")
        job["site_error"] = (
            f"{site or 'The site'} sent a web page instead of the file (a login, an error or a "
            f"\"click to download\" page). {kept}Download it in the browser instead, or turn on "
            "Settings → Use my browser login → This browser and press Retry.")
        job["file"] = None
        rc = 1
    return rc, tail


def finish_job(job, stop, rc, tail):
    """Record how the job ended, tidy up, and tell the user."""
    site_error = job.pop("site_error", None)
    cloud_error = job.pop("cloud_error", None) or site_error
    job["ended"] = time.time()
    job["speed"] = job["eta"] = ""
    if job["kind"] == "video":
        # only removes the dirs if empty: a paused or cancelled job's partial
        # files stay, so resume/retry can continue from them
        if rc == 0 and not (stop.paused or stop.cancelled) and job.get("file"):
            try:
                deliver_file(job)
            except OSError as e:
                log(f"job {job['id']}: couldn't move {job['file']} into place: {e}")
                rc = 1
                tail = tail + [f"ERROR: couldn't move the finished file into {OUT_DIR}: {e}"]
        for d in (job_done_dir(job), job_temp_dir(job), job_temp_dir(job).parent):
            try:
                d.rmdir()
            except OSError:
                pass
    if stop.paused:
        job["status"] = "paused"
    elif stop.cancelled:
        job["status"] = "cancelled"
    elif rc == 0 and job["kind"] != "video" and not job.get("file"):
        # aria2 always says "Download complete" when it finishes. Without
        # that it was stopped from outside: a program closed by the setup
        # during an update (or by Task Manager) also ends with exit code 0
        job["status"] = "error"
        job["error"] = "The download stopped before it finished. Press Retry to carry on."
    elif rc == 0 and job.get("file") and not Path(job["file"]).exists():
        job["status"] = "error"
        job["error"] = "finished, but the file isn't there any more"
    elif rc == 0:
        job["status"] = "done"
        job["percent"] = 100.0
    elif retry_as_direct_file(job, tail):
        return 0  # a new worker downloads it now
    else:
        job["status"] = "error"
        errs = [l for l in tail if "ERROR" in l or "error" in l.lower()]
        job["error"] = cloud_error or cookie_error_hint(job, errs) or unsupported_hint(job, errs) or aria2_hint(tail) or \
            (errs[-1] if errs else (tail[-1] if tail else f"exit code {rc}"))[:400]
        log(f"job {job['id']} failed rc={rc}: " + " | ".join(tail[-5:]))
    if job["status"] == "done":
        # a paused or failed job keeps them, so Resume/Retry is still logged in
        remove_cookie_file(job["id"])
    # this job has no worker any more, even while this process goes on to
    # update yt-dlp: Cancel on a paused job must not wait for us
    job["pid"] = None
    write_job(job, final=True)
    start_waiting()
    notify(job)
    if job["kind"] == "video":
        maybe_update_ytdlp(job["id"])
    return 0


WINDOWS_TOAST = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$x = $t.GetElementsByTagName('text')
$x.Item(0).AppendChild($t.CreateTextNode($env:GRAB_TITLE)) > $null
$x.Item(1).AppendChild($t.CreateTextNode($env:GRAB_BODY)) > $null
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($t))
"""


def notify(job):
    if job["status"] in ("cancelled", "paused"):
        return
    name = Path(job["file"]).name if job.get("file") else (job.get("title") or job["url"])
    ok = job["status"] == "done"
    title = "Download finished" if ok else "Download failed"
    body = name if ok else f"{name}\n{job.get('error') or ''}"
    if WINDOWS:
        # text goes in through the environment, never into the script itself
        env = dict(os.environ, GRAB_TITLE=title, GRAB_BODY=body)
        try:
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", WINDOWS_TOAST],
                           env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            pass
        return
    sender = which("notify-send")
    if not sender:
        return
    if ok:
        args = [sender, "-a", "Grab", "-i", "folder-download", title, body]
    else:
        args = [sender, "-a", "Grab", "-u", "critical", "-i", "dialog-error", title, body]
    subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        try:
            sys.exit(run_worker(sys.argv[2]))
        finally:
            try:
                start_waiting()  # also after a crash: the next download still starts
            except Exception as e:
                log(f"couldn't start the next download: {e!r}")
    if len(sys.argv) == 2 and sys.argv[1] == "--forget-cloud":
        sys.exit(run_forget())
    if len(sys.argv) == 2 and sys.argv[1] == "--update":
        sys.exit(run_update())
    serve()
