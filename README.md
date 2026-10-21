# Grab

A personal IDM-style downloader for Chrome, Edge, Brave, Opera, Vivaldi,
Chromium and Firefox on Linux and Windows.

## Download

Get the newest version from the
**[Releases page](https://github.com/persistentkeepalive/grab/releases/latest)**:

| Your system | Download | Then |
|---|---|---|
| **Windows 10/11** (recommended) | `Grab-Setup-<version>.exe` | Double-click it. Everything is included. See [WINDOWS-SETUP.md](WINDOWS-SETUP.md). |
| Windows, script install | `grab-<version>-windows.zip` | Unzip somewhere permanent, double-click `windows\install.cmd` (gets the tools with winget). |
| **Linux** | `grab-<version>-linux.tar.gz` | Unpack somewhere permanent, run `./install.sh`. |

Then add the extension to your browser: [INSTALL.md, step 3](INSTALL.md#3-add-the-extension-to-your-browser-windows-and-linux).

**Installing it? See [INSTALL.md](INSTALL.md)** for step-by-step setup on
Windows and Linux. Problems already found and fixed are in
[ISSUES.md](ISSUES.md). The rest of this file covers how it works.

- **Hover a video** → a **Download** button appears in its top-right corner →
  pick Best / 1080p / 720p / 480p / Audio (MP3).
- **Right-click an image** → **Save full-size image** (uses the largest
  `srcset` candidate and known thumbnail→original rules for X, Reddit,
  Pinterest, Wikimedia, Unsplash, Google, YouTube thumbnails, WordPress).
- **Right-click a link** → **Download video from this link** or
  **Download link (fast, 16 connections)** via aria2.
- **Right-click a magnet or `.torrent` link** → **Download torrent**, or paste
  one into the popup. aria2 downloads it and stops when it's done (no
  seeding afterwards). An ordinary link download never follows a `.torrent`
  into a swarm: it saves the file.
- **Right-click a page** → **Download video on this page**.
- **Toolbar icon** → progress, pause/resume, cancel, retry, open file/folder, settings.

Files go to `~/Downloads/Grabbed/`. A desktop notification appears when a
download finishes or fails. Downloads keep running if the browser closes.

## How it fits together

```
extension/ (MV3, all)                    host/grab_host.py (your user)
  content.js  hover button, right-click   ┌─ ping / start / list / cancel / clear / open
  background  menus, images, sniffer ───► │  native messaging "local.grab"
  popup       list + settings             └─ spawns detached worker per job
                                                ├─ yt-dlp  (+ ffmpeg merge)  videos
                                                └─ aria2c  -x16              files, torrents
state: ~/.local/state/grab/jobs/*.json     log: ~/.local/state/grab/host.log
```

Images are saved by the extension itself (`chrome.downloads`), not the helper.

The content script runs on every http(s) page so the button can appear over
videos. It only reads the page: it looks for `<video>` elements and
remembers what you right-clicked. It doesn't hook the page's network
requests, and it sends nothing anywhere except to the local helper when you
click. Sites in the popup's blocklist never get the button.

**Use my browser login → This browser**: when you start a download, the
extension reads the cookies for that video's site (and the page's) from
the browser and hands them to the local helper. The helper writes them to
a file only your user can read (`state/cookies/<job id>.txt`), passes it to
yt-dlp (`--cookies`) or aria2 (`--load-cookies`), and deletes it when the
download finishes or you clear it from the list. A paused or failed
download keeps it so Resume and Retry stay logged in. Nothing leaves your
computer except the download request itself, which goes to the site.

**Stream sniffing** (`webRequest` permission): the background watches the
*addresses* of requests that tabs make, never their contents, and remembers
video playlists (`.m3u8` HLS, `.mpd` DASH) and large direct video files. It
fetches each playlist once to label it with quality and length. On unknown
sites whose player uses a `blob:` URL, the button menu lists these under
**Detected streams**. The list is per tab, held in memory only, cleared when
the tab navigates or closes, and skips blocklisted sites. Streams with DRM
(Widevine/FairPlay/PlayReady, `SAMPLE-AES`) are shown as
*DRM-protected — can't download* and can't be selected. Grab doesn't try to
get around DRM, so Netflix, Prime and similar services are out of scope.

## Install

```sh
sudo pacman -S yt-dlp aria2      # ffmpeg and deno (YouTube) are already installed
./install.sh                     # registers every browser it finds
```

Then go to `chrome://extensions` (or your browser's equivalent), turn on
**Developer mode**, click **Load unpacked**, and select `extension/`. For
Firefox, see the Firefox section of INSTALL.md. The ID should be
`jhjfefgonnnilmhedbifpgogjdeceebj`, which is fixed by the `key` in the
manifest. The helper only accepts this ID. Reload tabs that were already open.

After you edit `host/grab_host.py`, re-run `./install.sh`. After you edit the
extension, click its reload button in `chrome://extensions`.

## Install on Windows

**Setup program:** `Grab-Setup-<version>.exe` (`windows/installer/`) brings
everything: an embeddable Python in `%LOCALAPPDATA%\Grab\python\`, yt-dlp,
aria2, ffmpeg and deno in `...\Grab\bin\` (found before any on PATH; the
bundled yt-dlp updates itself at most once a day), the helper
(`grab_host.py` started by `grab_host.bat`) and the extension. `register.py`
writes the manifests and the same HKCU registrations, then the self-test
runs. No internet or winget needed. Uninstalls from Settings → Apps, keeping
`state\` (the download list). See [WINDOWS-SETUP.md](WINDOWS-SETUP.md).

`windows/installer/build.ps1` builds it: it downloads each tool at a pinned
version and checks its SHA-256. `.github/workflows/windows.yml` runs it on
GitHub's Windows machines, then installs the setup over the previous
release, runs real downloads through it (`tests/e2e_helper.py`: cookies,
pause/resume, cancel, yt-dlp, a re-install during a running download) and
uninstalls it. A Linux job packs the script installs
(`grab-<version>-windows.zip`, `grab-<version>-linux.tar.gz`), installs from
the tarball and runs the same downloads there. Every push that touches the
code runs both; the files are under the run's **Artifacts**. To publish a
release: on `main`, bump `version` in `extension/manifest.json`, give
CHANGELOG.md a `## <version> (<date>)` section, then push a matching tag
(`git tag v0.4.1 && git push origin v0.4.1`). The release gets all three
files, with that changelog section as its notes.

**Script install:**

1. Get the folder onto the PC: `grab-<version>-windows.zip` from the
   Releases page, unzipped, or `git clone` the repo.
2. Double-click `windows\install.cmd`. It installs Python, yt-dlp, aria2,
   ffmpeg and deno with winget (only the ones that are missing), copies the
   helper and extension to `%LOCALAPPDATA%\Grab\`, registers the helper for
   your user (HKCU, no admin) for Chrome, Edge, Brave, Chromium and Firefox
   (Opera and Vivaldi read Chrome's), and runs a self-test.
3. In Chrome: `chrome://extensions` → **Developer mode** → **Load unpacked** →
   `%LOCALAPPDATA%\Grab\extension`. Restart Chrome once if it was open
   during the install.

To update later: pull or download the new version, run `install.cmd` again,
then click ↻ on Grab in `chrome://extensions`. `windows\uninstall.cmd` shows
what it would remove and asks first. It never touches your downloads.

On Windows, files go to `Downloads\Grabbed`. The download list lives in
`%LOCALAPPDATA%\Grab\state`, and finish/fail notifications are Windows
toasts. For logged-in downloads choose **Use my browser login → This
browser**. The other choices make yt-dlp read a browser's cookie file from
disk, and on Windows Chrome, Edge, Brave and the rest lock and encrypt that
file, so only **Firefox** works that way there.

## Limits

- The video button sends the post or page link to yt-dlp, so it works on
  sites yt-dlp supports (YouTube, X, Reddit, Instagram, Facebook, Vimeo and
  others). On other sites it works when the `<video>` has a plain file URL.
  On other sites with a `blob:` player, play the video first, then pick it
  from **Detected streams** in the button menu.
- Private or age-gated videos need **Settings → Use my browser login →
  This browser** (see above).
- A fullscreen `<video>` element can't host the button. Use right-click →
  **Download this video**, or leave fullscreen.
- **Pause** stops a download but keeps what it has. **Resume** continues
  from there, even after closing Chrome or rebooting; YouTube links are
  re-fetched, since they expire. **Retry** on a failed or cancelled download
  also continues from any partial data.
- **Cancel** stops for good but doesn't delete anything: partial videos stay in
  `~/Downloads/Grabbed/.grab-tmp/<job id>/`, partial files sit next to their
  `.aria2` file in `Grabbed/`. Delete those by hand when you don't need them.
- **Clear finished** only forgets list entries. Downloaded files stay.

## Uninstall (manual)

Remove the extension in `chrome://extensions`. Then remove the helper files
you no longer want:

- `~/.local/share/grab/grab_host.py`
- `~/.config/google-chrome/NativeMessagingHosts/local.grab.json` (and the
  same file in the Brave, Chromium, Edge, Opera and Vivaldi folders, and
  `~/.mozilla/native-messaging-hosts/local.grab.json` for Firefox, plus any
  `.bak-*` copies)
- `~/.local/state/grab/` (job list and log)

`~/Downloads/Grabbed/` holds your downloads. Keep it or delete it yourself.
