# Grab

A personal IDM-style downloader for Chrome on Linux and Windows.

**Installing it? See [INSTALL.md](INSTALL.md)** for step-by-step setup on
Windows and Linux. The rest of this file covers how it works.

- **Hover a video** → a **Download** button appears in its top-right corner →
  pick Best / 1080p / 720p / 480p / Audio (MP3).
- **Right-click an image** → **Save full-size image** (uses the largest
  `srcset` candidate and known thumbnail→original rules for X, Reddit,
  Pinterest, Wikimedia, Unsplash, Google, YouTube thumbnails, WordPress).
- **Right-click a link** → **Download video from this link** or
  **Download link (fast, 16 connections)** via aria2.
- **Right-click a page** → **Download video on this page**.
- **Toolbar icon** → progress, pause/resume, cancel, retry, open file/folder, settings.

Files go to `~/Downloads/Grabbed/`. A desktop notification appears when a
download finishes or fails. Downloads keep running if the browser closes.

## How it fits together

```
extension/ (Chrome, MV3)                 host/grab_host.py (your user)
  content.js  hover button, right-click   ┌─ ping / start / list / cancel / clear / open
  background  menus, images, sniffer ───► │  native messaging "local.grab"
  popup       list + settings             └─ spawns detached worker per job
                                                ├─ yt-dlp  (+ ffmpeg merge)  videos
                                                └─ aria2c  -x16              files
state: ~/.local/state/grab/jobs/*.json     log: ~/.local/state/grab/host.log
```

Images are saved by the extension itself (`chrome.downloads`), not the helper.

The content script runs on every http(s) page so the button can appear over
videos. It only reads the page: it looks for `<video>` elements and
remembers what you right-clicked. It doesn't hook the page's network
requests, and it sends nothing anywhere except to the local helper when you
click. Sites in the popup's blocklist never get the button.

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
./install.sh                     # Chrome; --brave / --chromium / --all
```

Then go to `chrome://extensions`, turn on **Developer mode**, click
**Load unpacked**, and select `extension/`. The ID should be
`jhjfefgonnnilmhedbifpgogjdeceebj`, which is fixed by the `key` in the
manifest. The helper only accepts this ID. Reload tabs that were already open.

After you edit `host/grab_host.py`, re-run `./install.sh`. After you edit the
extension, click its reload button in `chrome://extensions`.

## Install on Windows

1. Get the folder onto the PC: `git clone` it, or **Code → Download ZIP** on
   GitHub and unzip it.
2. Double-click `windows\install.cmd`. It installs Python, yt-dlp, aria2,
   ffmpeg and deno with winget (only the ones that are missing), copies the
   helper and extension to `%LOCALAPPDATA%\Grab\`, registers the helper for
   your user (HKCU, no admin), and runs a self-test. Add `-Edge` or `-Brave` to
   register those browsers too.
3. In Chrome: `chrome://extensions` → **Developer mode** → **Load unpacked** →
   `%LOCALAPPDATA%\Grab\extension`. Restart Chrome once if it was open
   during the install.

To update later: pull or download the new version, run `install.cmd` again,
then click ↻ on Grab in `chrome://extensions`. `windows\uninstall.cmd` shows
what it would remove and asks first. It never touches your downloads.

On Windows, files go to `Downloads\Grabbed`. The download list lives in
`%LOCALAPPDATA%\Grab\state`, and finish/fail notifications are Windows
toasts. Chrome encrypts its cookies on Windows in a way yt-dlp can't read, so
**Use my browser login → Chrome** generally won't work there; choose
**Firefox** if you're logged in to the site in Firefox.

## Limits

- The video button sends the post or page link to yt-dlp, so it works on
  sites yt-dlp supports (YouTube, X, Reddit, Instagram, Facebook, Vimeo and
  others). On other sites it works when the `<video>` has a plain file URL.
  On other sites with a `blob:` player, play the video first, then pick it
  from **Detected streams** in the button menu.
- Private or age-gated videos need **Settings → Use my browser login**. That
  makes yt-dlp read that browser's cookies on this machine.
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
  Brave/Chromium equivalents if you installed them, plus any `.bak-*` copies)
- `~/.local/state/grab/` (job list and log)

`~/Downloads/Grabbed/` holds your downloads. Keep it or delete it yourself.
