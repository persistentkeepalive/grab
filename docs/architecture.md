# How Grab works

Grab has two parts: a browser extension and a small helper program that runs
on your computer. The extension finds what to download and shows progress;
the helper does the downloading, with yt-dlp for video and aria2 for files
and torrents.

## Components

```
extension/ (Manifest V3)                  host/grab_host.py (runs as your user)
  content.js   hover button, right-click   ┌─ ping / start / list / pause / resume
  background   menus, images, sniffer ───► │  cancel / clear / open
  popup        downloads, torrents,        │  native messaging host "local.grab"
               settings                    └─ one detached worker per download
                                                 ├─ yt-dlp  (+ ffmpeg)  video, audio
                                                 └─ aria2c              files, torrents
```

| Part | Where | What it does |
|---|---|---|
| Content script | `extension/content.js`, `torrent-scan.js`, `pick.js` | The Download button over videos; what was right-clicked; the torrents on a page; which detected stream is the video, not an ad (`pick.js` is shared with the background) |
| Background | `extension/background.js` | Context menus, full-size image saving, stream detection, talking to the helper |
| Popup | `extension/popup.html`, `popup.js` | Downloads, Torrents and Settings tabs |
| Helper | `host/grab_host.py` | Starts, tracks, pauses and resumes downloads; Python 3.8+, standard library only |
| Self-test | `host/selftest.py` | Talks to an installed helper the way the browser does |

The browser starts the helper for each message (Chrome's native messaging).
Downloads run in a separate worker process, so they carry on when the
browser closes, and the job list survives restarts.

| | Linux | Windows |
|---|---|---|
| Downloads | `~/Downloads/Grabbed/` | `Downloads\Grabbed\` |
| Job list, log | `~/.local/state/grab/` | `%LOCALAPPDATA%\Grab\state\` |
| Helper | `~/.local/share/grab/` | `%LOCALAPPDATA%\Grab\` |

Full-size images are saved by the extension itself (`chrome.downloads`), not
by the helper.

## Privacy and permissions

Grab has no servers, accounts or tracking. Everything runs on your computer;
the only network traffic is the download itself, to the site it comes from.

**Content script.** It runs on every http(s) page so the button can appear
over videos. It only reads the page: it looks for `<video>` elements, the
torrent links on a page when you ask for them, and what you right-clicked.
It doesn't hook the page's network requests, and it sends nothing anywhere
except to the local helper when you click. Sites in the popup's blocklist
never get the button.

**The helper only answers Grab.** It is registered as native messaging host
`local.grab`, allowed for one extension ID, `jhjfefgonnnilmhedbifpgogjdeceebj`,
which is fixed by the `key` in the manifest. Every request is validated:
http(s) or magnet links only, no line breaks in values, known options only.

**Use my browser login → This browser.** When you start a download, the
extension reads the cookies for that site (and the page's) from the browser
and hands them to the local helper. The helper writes them to a file only
your user can read (`state/cookies/<job id>.txt`), passes it to yt-dlp
(`--cookies`) or aria2 (`--load-cookies`), and deletes it when the download
finishes or you clear it from the list. A paused or failed download keeps it
so Resume and Retry stay logged in. Cookies are never looked up for magnet
links.

**Stream detection** (`webRequest` permission). The background watches the
*addresses* of requests that tabs make, never their contents, and remembers
video playlists (`.m3u8` HLS, `.mpd` DASH) and large direct video files,
with the Origin, Referer and User-Agent the browser sent for them (some hosts
refuse signed stream links without those). It fetches each playlist once to
label it with quality and length. On sites yt-dlp doesn't know, the button's
menu lists these under **Detected streams**. The list is per tab, in memory
only, cleared when the tab navigates or closes, and skips blocklisted sites.

**DRM.** Streams protected with Widevine, FairPlay, PlayReady or
`SAMPLE-AES` are shown as *DRM-protected — can't download* and can't be
selected. Grab doesn't try to get around DRM, so Netflix, Prime Video,
Disney+ and similar services are out of scope.

**Torrents.** A torrent downloads from other people's computers, which see
your IP address, and pieces are shared with them while it downloads. Grab
stops as soon as the download is done (no seeding afterwards) and gives up
when no one has sent anything for 10 minutes. Public trackers are added to
magnet links only, never to a `.torrent` file, so a private tracker's torrent
is never announced elsewhere. A plain **Download link** on a `.torrent` link
saves the file and never joins a swarm.

**Cloud torrents.** With a service set up in Settings, a magnet goes to TorBox
or the user's own rqbit server first (`run_cloud` in the helper). The worker
adds it, polls its progress, then fetches each finished file with aria2,
handing the link and any password over in a file only the user can read,
not on the command line. It then removes the torrent from the service. A
refusal, a torrent that makes no progress for 10 minutes, or a service that
can't be reached for 2 minutes turns the job back into a normal
peer-to-peer one, with a note saying why. `.torrent` links never go to the
cloud. See [Cloud torrents](cloud-torrents.md).

**The queue.** At most `parallel` downloads (3 by default, in the helper's
`settings.json`) run at once. A new, resumed or retried job is written as
`queued` with `"waiting": true`, and `start_waiting()` starts waiting jobs,
oldest first, while fewer than that hold a slot. It runs whenever a slot may
have freed or a job was added: a worker ending (before yt-dlp's update),
start, resume, the setting changing, and the popup's list as a safety net
for a worker that crashed. Those are separate processes, so it runs under a
lock file (`state/queue.lock`); a lock left by a killed process is taken over
after 15 seconds, and nothing is started while someone else holds it. A
worker claims its job under the same lock, and only one that is `queued`, no
longer waiting and without a live worker, so a job cancelled while it waited
never starts and two workers never run one job. After a restart nothing runs
the queue until the popup lists the jobs.

**Sites whose links aren't the file.** A Google Drive or MediaFire link opens
the site's page about the file. For those, the worker asks the site first
(`site_url`, again on every start) and gives aria2 the file's own address:
Drive's file host with the virus-scan confirmation (following Drive's
"Download anyway" form if it still shows one), a Doc's Office export, or the
link behind MediaFire's download button (it expires within hours, so a
resumed download gets a fresh one; aria2 carries on with the partial file).
Those requests carry the job's cookies, to their own site only. Any finished
file download that turns out to be a web page, though its name says it isn't
one, is renamed to `<name>.html` (never over another file) and the job
fails, saying why.

## The Windows setup

`Grab-Setup-<version>.exe` (built from `windows/installer/`) installs for the
current user, with no admin rights and no internet needed:

- an embeddable Python in `%LOCALAPPDATA%\Grab\python\`;
- yt-dlp, aria2, ffmpeg and deno in `...\Grab\bin\`, found before any other
  copies on the PC. The bundled yt-dlp updates itself at most once a day,
  after a download, and downloads that start meanwhile wait for it;
- the helper (`grab_host.py`, started by `grab_host.bat`) and the extension.

`register.py` writes the native messaging manifests and the HKCU
registrations for Chrome, Edge, Brave, Chromium and Firefox (Opera and
Vivaldi read Chrome's), then the self-test runs. A failure shows on the
setup's last page, and a silent install exits non-zero. Updating while a
download runs closes Grab's programs; Retry continues the download.
Uninstalling (Settings → Apps) keeps `state\`, the download list.

`windows/installer/build.ps1` builds it: it downloads each tool at a pinned
version and checks its SHA-256 before packing it. See
[Contributing](../CONTRIBUTING.md) for building and releasing.

## On Linux

`install.sh` copies the helper to `~/.local/share/grab/` and registers it for
every browser it finds. Tools come from the system, except that
`~/.local/bin` and `~/.deno/bin` are searched first: that's where the
official yt-dlp and deno installers put them, and a desktop session's PATH
often doesn't include them.

Snap and Flatpak browsers are sandboxed and can't start a helper program, so
use the browser's normal package.

## Limits

- The video button sends the post or page link to yt-dlp, so it works on the
  sites yt-dlp supports (YouTube, X, Reddit, Instagram, Facebook, Vimeo and
  many more). Elsewhere it works when the `<video>` has a plain file URL; for
  a `blob:` player, play the video first, then pick it from
  **Detected streams**.
- Private or age-restricted videos need **Settings → Use my browser login →
  This browser**. On Windows, reading another browser's cookie file only
  works for Firefox: Chrome, Edge, Brave and the rest lock and encrypt theirs.
- A fullscreen `<video>` can't host the button. Use right-click →
  **Download this video**, or leave fullscreen.
- **Pause** keeps what's downloaded and **Resume** continues from there, even
  after a reboot; YouTube links are fetched again, since they expire.
  **Retry** on a failed or cancelled download also continues.
- **Cancel** stops for good but deletes nothing: partial videos stay in
  `Grabbed/.grab-tmp/<job id>/`, partial files next to their `.aria2` file.
- **Clear finished** only forgets list entries; downloaded files stay.
