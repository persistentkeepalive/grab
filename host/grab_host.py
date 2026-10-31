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
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

# the release this helper belongs to; matches extension/manifest.json (a unit
# test checks), so the popup can tell when one was updated without the other
VERSION = "0.4.2"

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
SETTINGS_FILE = STATE_DIR / "settings.json"   # the helper's own settings (the download folder)
DEFAULT_OUT_DIR = DOWNLOADS / "Grabbed"


def read_settings():
    try:
        s = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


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
    try:
        cookie_path(job_id).unlink(missing_ok=True)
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
        "url": url,
        "page": page,
        "title": str(msg.get("title") or (torrent_title(url) if kind == "torrent" else ""))[:200],
        # the page's own title; yt-dlp may replace "title" with something worse
        "page_title": str(msg.get("title") or "")[:200],
        "quality": quality,
        "cookies": cookies,
        "stream": bool(msg.get("stream")),
        "headers": stream_headers(msg.get("headers")) if kind == "video" else {},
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
    write_job(job, final=True)
    spawn_worker(job)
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
            if job.get("status") in ACTIVE and not worker_alive(job) and time.time() - queued_at > 30:
                job["status"] = "error"
                job["error"] = job.get("error") or "worker stopped unexpectedly"
            jobs.append(job)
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
    else:
        # paused (no worker running): just mark it
        job["status"] = "cancelled"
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
    if job.get("status") in ACTIVE and worker_alive(job):
        return {"ok": True}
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
    job.update(status="queued", error=None, speed="", eta="", pid=None, ended=None, queued_at=time.time())
    write_job(job, final=True)
    spawn_worker(job)
    return {"ok": True}


def cmd_clear(_msg):
    """Forget finished jobs. Only the job records go; downloaded files stay."""
    n = 0
    if JOBS_DIR.is_dir():
        for p in JOBS_DIR.glob("*.json"):
            job = read_job(p)
            if job and job.get("status") in FINISHED:
                p.unlink(missing_ok=True)
                remove_cookie_file(job["id"])
                n += 1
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
    """Remember `path` as the download folder (None: back to the default)."""
    settings = read_settings()
    if path is None:
        settings.pop("out_dir", None)
    else:
        settings["out_dir"] = str(Path(path))
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings), encoding="utf-8")
    os.replace(tmp, SETTINGS_FILE)


def cmd_set_out_dir(msg):
    path = msg.get("path")
    if path is None:
        save_out_dir(None)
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
    save_out_dir(path)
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
            "update_check": cmd_update_check, "update_status": cmd_update_status,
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


def job_temp_dir(job):
    return OUT_DIR / ".grab-tmp" / job["id"]


def safe_name(title, fallback="video"):
    """A title made safe as a file name: no characters Windows forbids, no
    path separators, no leading or trailing dots and spaces."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title or "").strip(" .")[:150] or fallback


def output_template(job):
    """Sniffed streams are named after the page (yt-dlp would say "master" or
    "index"); the job id keeps two streams from one page apart."""
    if not job.get("stream") or not job.get("title"):
        return "%(title).150B [%(id)s].%(ext)s"
    return safe_name(job["title"]).replace("%", "%%") + f" [{job['id'][:6]}].%(ext)s"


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
        "status": "queued", "error": None, "percent": None, "speed": "", "eta": "",
        "file": None, "pid": None, "queued_at": time.time(), "ended": None,
    })
    write_job(job, final=True)
    spawn_worker(job)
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
           "-P", str(OUT_DIR), "-P", f"temp:{job_temp_dir(job)}",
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


def aria2_cmd(job):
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
    return cmd + [job["url"]]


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

    job["pid"] = os.getpid()
    job["status"] = "running"
    # yt-dlp spends a few seconds on extraction (and YouTube's JS challenge)
    # before the first progress line; say so instead of a bare "Working…"
    job["speed"] = {"video": "Fetching video info…", "torrent": "Finding peers…"}.get(job["kind"], "Connecting…")
    write_job(job, final=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    if job["kind"] == "video":
        wait_for_ytdlp_update(job, stop)
    cmd = ytdlp_cmd(job) if job["kind"] == "video" else aria2_cmd(job)
    if ipv6_broken(job["url"]):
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
    stop.finished.set()

    job["ended"] = time.time()
    job["speed"] = job["eta"] = ""
    if job["kind"] == "video":
        # only removes the dirs if empty: a paused or cancelled job's partial
        # files stay, so resume/retry can continue from them
        for d in (job_temp_dir(job), job_temp_dir(job).parent):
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
        job["error"] = cookie_error_hint(job, errs) or unsupported_hint(job, errs) or aria2_hint(tail) or \
            (errs[-1] if errs else (tail[-1] if tail else f"exit code {rc}"))[:400]
        log(f"job {job['id']} failed rc={rc}: " + " | ".join(tail[-5:]))
    if job["status"] == "done":
        # a paused or failed job keeps them, so Resume/Retry is still logged in
        remove_cookie_file(job["id"])
    # this job has no worker any more, even while this process goes on to
    # update yt-dlp: Cancel on a paused job must not wait for us
    job["pid"] = None
    write_job(job, final=True)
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
        sys.exit(run_worker(sys.argv[2]))
    if len(sys.argv) == 2 and sys.argv[1] == "--update":
        sys.exit(run_update())
    serve()
