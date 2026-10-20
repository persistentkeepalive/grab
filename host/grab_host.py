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
import struct
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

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
    # winget's portable-app links; Chrome started before an install doesn't
    # have them on PATH yet
    EXTRA_PATH = [str(LOCAL / "Microsoft" / "WinGet" / "Links")]
    INSTALL_HINT = {"yt-dlp": "winget install yt-dlp.yt-dlp", "aria2c": "winget install aria2.aria2"}
else:
    STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", HOME / ".local/state")) / "grab"
    DOWNLOADS = HOME / "Downloads"
    # Chrome may start us with a minimal PATH; ~/.local/bin and ~/.deno/bin
    # are where the official yt-dlp and deno installers put them
    EXTRA_PATH = [str(HOME / ".local/bin"), str(HOME / ".deno/bin"), "/usr/local/bin", "/usr/bin"]
    INSTALL_HINT = {"yt-dlp": "see INSTALL.md, then run ./install.sh again",
                    "aria2c": "see INSTALL.md, then run ./install.sh again"}

JOBS_DIR = STATE_DIR / "jobs"
OUT_DIR = Path(os.environ.get("GRAB_OUT_DIR", DOWNLOADS / "Grabbed"))
LOG = STATE_DIR / "host.log"

QUALITY_SORT = {
    "best": "res,ext:mp4:m4a",
    "1080": "res:1080,ext:mp4:m4a",
    "720": "res:720,ext:mp4:m4a",
    "480": "res:480,ext:mp4:m4a",
}
COOKIE_BROWSERS = {"chrome", "chromium", "brave", "firefox"}
FINISHED = {"done", "error", "cancelled"}
ACTIVE = {"queued", "running"}
MAX_LISTED = 30

# Windows: keep console programs (yt-dlp.exe, aria2c.exe, taskkill) from
# flashing a console window
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def search_path():
    return os.pathsep.join([os.environ.get("PATH", "")] + EXTRA_PATH)


def which(name):
    return shutil.which(name, path=search_path())


def log(msg):
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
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


def read_job(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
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
        return windows_pid_is_python(pid)
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            cmd = f.read().split(b"\0")
    except OSError:
        return False
    return b"--worker" in cmd and any(job["id"].encode() in c for c in cmd)


def windows_pid_is_python(pid):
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
            return os.path.basename(buf.value).lower().startswith("python")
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
    args = [worker_python(), os.path.abspath(__file__), "--worker", str(job_path(job["id"]))]
    common = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    if not WINDOWS:
        subprocess.Popen(args, start_new_session=True, **common)
        return
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        # leave Chrome's job object, if it has one, so closing Chrome doesn't
        # take running downloads with it
        subprocess.Popen(args, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **common)
    except OSError:
        subprocess.Popen(args, creationflags=flags, **common)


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


def cmd_ping(_msg):
    return {
        "ok": True,
        "ytdlp": bool(which("yt-dlp")),
        "aria2": bool(which("aria2c")),
        "ffmpeg": bool(which("ffmpeg")),
        "outDir": str(OUT_DIR),
        "platform": "windows" if WINDOWS else "linux",
    }


def cmd_start(msg):
    kind = msg.get("kind")
    url = msg.get("url")
    if kind not in ("video", "file"):
        return {"ok": False, "error": "unknown kind"}
    if not valid_url(url):
        return {"ok": False, "error": "not an http(s) URL"}
    page = msg.get("page") if valid_url(msg.get("page")) else None
    quality = msg.get("quality", "best")
    if quality not in QUALITY_SORT and quality != "audio":
        return {"ok": False, "error": "unknown quality"}
    cookies = msg.get("cookies") or ""
    if cookies and cookies not in COOKIE_BROWSERS:
        return {"ok": False, "error": "unknown cookie browser"}

    tool = "yt-dlp" if kind == "video" else "aria2c"
    if not which(tool):
        return {"ok": False, "error": f"{tool} is not installed ({INSTALL_HINT[tool]})"}

    job = {
        "id": uuid.uuid4().hex[:12],
        "kind": kind,
        "url": url,
        "page": page,
        "title": str(msg.get("title") or "")[:200],
        "quality": quality,
        "cookies": cookies,
        "stream": bool(msg.get("stream")),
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


COMMANDS = {"ping": cmd_ping, "start": cmd_start, "list": cmd_list, "cancel": cmd_cancel,
            "pause": cmd_pause, "resume": cmd_resume, "clear": cmd_clear, "open": cmd_open}


def read_message():
    raw = sys.stdin.buffer.read(4)
    if len(raw) < 4:
        return None
    (length,) = struct.unpack("=I", raw)
    if length > 1024 * 1024:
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


def output_template(job):
    """Sniffed streams are named after the page (yt-dlp would say "master" or
    "index"); the job id keeps two streams from one page apart."""
    if not job.get("stream") or not job.get("title"):
        return "%(title).150B [%(id)s].%(ext)s"
    # characters Windows forbids in file names, plus path separators
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", job["title"]).strip(" .")[:150] or "video"
    return name.replace("%", "%%") + f" [{job['id'][:6]}].%(ext)s"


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
    if job.get("cookies"):
        cmd += ["--cookies-from-browser", job["cookies"]]
    if job.get("page") and job["page"] != job["url"]:
        cmd += ["--referer", job["page"]]
    return cmd + ["--", job["url"]]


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
    if job.get("page"):
        cmd += ["--referer", job["page"]]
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
    job["speed"] = "Fetching video info…" if job["kind"] == "video" else "Connecting…"
    write_job(job, final=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    cmd = ytdlp_cmd(job) if job["kind"] == "video" else aria2_cmd(job)
    tail = []
    last_write = 0.0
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
                    job["percent"] = float(m.group(1))
                    job["speed"], job["eta"] = m.group(2) + "/s", m.group(3) or ""
                    changed = True
                elif m := ARIA_DONE.search(line):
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
    elif rc == 0 and job.get("file") and not Path(job["file"]).exists():
        job["status"] = "error"
        job["error"] = "finished, but the file isn't there any more"
    elif rc == 0:
        job["status"] = "done"
        job["percent"] = 100.0
    else:
        job["status"] = "error"
        errs = [l for l in tail if "ERROR" in l or "error" in l.lower()]
        job["error"] = (errs[-1] if errs else (tail[-1] if tail else f"exit code {rc}"))[:400]
        log(f"job {job['id']} failed rc={rc}: " + " | ".join(tail[-5:]))
    write_job(job, final=True)
    notify(job)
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
    serve()
