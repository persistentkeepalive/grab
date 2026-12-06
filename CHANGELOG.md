# Changelog

What changed in each release of Grab. The newest is at the top.

## 0.4.5 (2026-12-06)

### Ads
- **Grab no longer downloads an ad instead of the video.** On a player that
  hides its file, the Download button used the newest stream the page
  loaded, which was often an ad playing in the background. Streams from ad
  networks (and from their players' frames) are no longer picked up, and
  the button takes the stream as long as the video. When none matches, it
  asks which stream to download instead of guessing.
- With several videos on a page, the Download button now finds each one's
  stream by its length instead of always asking.

## 0.4.4 (2026-12-06)

0.4.3 was never published as a release, so 0.4.4 also brings everything
listed under 0.4.3 below.

### File names
- **Videos are named after their title**, without the id tag Grab used to
  add (`Title.mp4`, not `Title [dQw4w9WgXcQ].mp4`).
- **A download never reuses a file that's already there.** If the folder
  already has a file with that name, the new one is saved as
  `Title (2).mp4`. Before, Grab skipped the download and showed the old
  file as the finished one.

## 0.4.3 (2026-11-18)

### Audio, like voice messages in chats
- **Grab notices audio a page plays**, such as a voice message in a web
  chat or a podcast episode, when it's played through a media element
  (sound effects pages load from scripts are left out). Before, it only
  looked for videos.
- **"On this tab"** at the top of the popup's Downloads lists what the
  current tab played (audio, video files and streams), each with
  **Download**. Play the voice message, click Grab's icon, press Download.
  The file is named after the page, keeps its real type (OGG, MP3, WEBM...),
  and goes out with the player's headers, like other detected streams.
- **Right-click an audio player → Download this audio.**

### Choose where downloads go
- **Settings → Save downloads to:** pick a folder (**Choose…** opens the
  system's folder dialog, or type it and press **Save**), or go back to
  Downloads/Grabbed. Videos, files, torrents and full-size images all go
  there, and **Open folder** opens it. Full-size images are then saved by
  Grab's helper, since browsers only let extensions save inside the
  browser's own download folder.
- A chosen folder that isn't there (an unplugged drive) isn't forgotten:
  Grab uses Downloads/Grabbed until it's back, and Settings says so.

### Updates from the popup
- **Grab tells you when a new version is out** and installs it for you: a
  blue dot appears on its toolbar icon, a notification says so once per new
  version (clicking it opens the popup), and the popup shows *"Grab X.Y.Z is
  available"* with **What's new** and **Update**. Grab downloads the new release, checks it against the
  release's `SHA256SUMS` (a file that doesn't match is never installed),
  installs it (Windows: the new Grab-Setup, silently; Linux: the new tar.gz
  over your Grab folder, then `install.sh`) and restarts the extension.
- It checks GitHub about every 6 hours (Chrome's `alarms` permission, which
  shows no warning), and only while
  **Settings → Check for updates** is on (the default). It doesn't update
  while downloads are running, never goes to an older version, and leaves a
  `git clone` and `install.cmd` installs to you (it links the release page).
- `install.sh` remembers where Grab was unpacked, for the updater.

### New
- **Cloud torrents.** Torrents downloaded at home are often slow, because
  few peers can connect to a home connection. In **Settings → Torrents**,
  magnet links can now go to TorBox (a cloud service with a free plan; popular
  torrents are usually ready at once) or to your own
  [rqbit](https://github.com/ikatson/rqbit) server. Grab then fetches the
  finished files from there over 16 connections, and removes the torrent from
  the service afterwards. If the service refuses a torrent or makes no
  progress for 10 minutes, Grab downloads it peer-to-peer as before, and says
  why. Links to `.torrent` files always stay peer-to-peer.
  See [Cloud torrents](docs/cloud-torrents.md).
- **Downloads take turns.** Three run at once and the rest wait in the list
  as *Waiting for a free slot*, starting by themselves as others finish.
  Before, ten links meant 160 connections at once, and all ten crawled.
  Change the number (1 to 10, or no limit) in **Settings → Downloads at
  once**. After a restart, waiting downloads start once you open Grab's
  popup.
- **Google Drive and MediaFire links work with Download link.** Before, Grab
  saved the site's page under the file's name. Now it asks the site for the
  file: Drive's big files skip the "can't scan this file for viruses" page,
  Google Docs, Sheets and Slides come as Word, Excel and PowerPoint files,
  and a paused MediaFire download gets a fresh link on Resume (MediaFire's
  expire within hours). A private Drive file needs **Use my browser login →
  This browser**. A folder link says to open the folder instead.

### Fixes
- **A web page is no longer saved as the file.** When a site answers a
  download with its login, error or "click to download" page, Grab used to
  save that page under the file's name (a `.zip` that won't open). Now the
  download fails and says so, and the page is kept as `<name>.html`, so you
  can see what the site said.
- **No more "Unsafe attempt to load URL chrome-extension://…/fonts/…" errors**
  on pages like YouTube. The Download button's font now goes into the page
  through the FontFace API instead of a link to the extension's files, so
  the extension no longer exposes any files to websites (which also means
  sites can't use them to detect that Grab is installed).

## 0.4.2 (2026-10-25)

### Fixes
- **A video download starting just as another finished could fail** with
  *"Failed to extract ... decompression resulted in return code -3"*: the
  finished one was updating yt-dlp, replacing the file the new one was
  reading. The update now takes its lock first and waits until no other
  video download is running; a download that starts meanwhile waits for it.
- **The right video on pages with several.** Grab took a video's file only
  from what the browser had loaded, and pages with many videos often load
  none until they play, so it fell back to the newest stream in the tab:
  another video's. It now reads the video's own `<source>` and lazy-load
  addresses. Where it still can't tell which stream is whose (several
  players, several streams), it asks you to pick instead of guessing.
  Detected streams are kept per frame, so an embedded player only offers its
  own.
- **Downloads that didn't start:** clicking a quality before the stream list
  had loaded sent the page instead (*"Unsupported URL"*), and for 2.5 s after
  a download the button ignored clicks, even on another video. Both fixed;
  *"Unsupported URL"* now says to play the video and pick its stream.
- **The whole menu in small players:** it opens upward when there's more
  room above, and scrolls when neither fits, so every option can be reached.
- **Videos a site serves through a script** (an address that redirects to
  something like `remote_control.php`) no longer fail with *"The extracted
  extension ('php') is unusual"*. When the server says it's a video or audio
  file, Grab downloads it directly, named after the page with the right
  extension. Anything else is still refused.
- **The popup tells you when the helper and the extension don't match**,
  for example after updating one without the other, and what to run.
- **The helper's log no longer grows without limit:** past about 1 MB it
  starts again, keeping one older copy.

### Docs
- New [privacy page](docs/privacy.md): what stays on your computer and what
  Grab connects to. Grab collects nothing.
- A code of conduct (Contributor Covenant 2.1), and CODEOWNERS.

### Security
- **Verify your download:** each release lists the SHA-256 of its files in
  `SHA256SUMS`, and carries build provenance, a signed record that GitHub's
  CI built it from the tagged commit (`gh attestation verify`). See
  SECURITY.md.
- **Report problems privately** through GitHub's *Report a vulnerability*
  (linked from SECURITY.md).

### For maintainers
- CI runs with a read-only token; only the release job can write. Its
  actions are pinned to commits, kept current by Dependabot.
- CI runs on every pull request, forks included, so the checks `main`
  requires always report.
- New Security workflow: gitleaks over the whole history and CodeQL
  (JavaScript, Python, workflows), on every pull request and weekly.
- CI lints every language: ESLint and Mozilla's addons-linter for the
  extension, ruff for Python, shellcheck, PSScriptAnalyzer, actionlint.
- Unit tests for the helper (`tests/test_grab_host.py`), run on Python 3.8,
  3.12 and 3.13; the torrent scanner's test runs in headless Chrome.
- `install.sh` keeps LF line endings even in a Windows checkout.

## 0.4.1 (2026-10-22)

### Look
- **A cleaner, flat design** in the popup and on the Download button, set in
  IBM Plex Sans (bundled with the extension, so nothing loads from the web).
- The popup's **Downloads, Torrents and Settings** are tabs now, and it
  opens on the one you used last. Starting torrents switches to Downloads.
- The **Download button over videos** is smaller, and its menu more compact.

### Torrents
- Fixed: a torrent from a private tracker could be announced to the public
  trackers Grab adds whenever its own tracker didn't answer, which private
  trackers ban accounts for. The public trackers are now added to magnet
  links only; a `.torrent` file uses the trackers it names.
- The torrents found on a page stay listed, with your ticks, when the popup
  closes (for up to an hour, or until the browser closes).

### Windows setup
- Fixed: a video download that started while the bundled yt-dlp was
  updating itself could fail with *"Failed to extract script from
  archive"*. It now waits for the update to finish.

### Downloads
- Fixed: a file or torrent download that was stopped from outside (closed
  by the setup during an update, or in Task Manager) could show as
  **done at 100%** with only part of the file. It now shows as stopped,
  and **Retry** carries on from where it was.
- A detected stream starts about a second sooner: whether yt-dlp can
  connect like a browser is now checked again only after yt-dlp changes
  (or once a week), not before every download.

### Linux
- Fixed: the official yt-dlp build in `~/.local/bin` (as the install guide
  recommends) wasn't used when the browser was started from the desktop,
  whose PATH often lacks `~/.local/bin`; an older system yt-dlp that can't
  connect like a browser was used instead. `~/.local/bin` and
  `~/.deno/bin` now come first.
- Fixed: `install.sh` didn't register Firefox when its profile is in
  `~/.config/mozilla`, where newer Firefox versions keep it.

### Project
- Released under the MIT License.
- The README shows what Grab looks like; the guides moved to `docs/`, with
  a new architecture guide, and contributing and security guides.

## 0.4.0 (2026-10-21)

### Windows setup
- **`Grab-Setup.exe` now brings everything.** It ships its own copy of
  Python plus yt-dlp, aria2, ffmpeg and deno, so setup needs no internet and
  no winget. The tools go in `%LOCALAPPDATA%\Grab\bin\`, and Grab uses them
  before any other copies on the PC.
- **Looks like a standard installer**, with a Start menu folder (activation
  guide, extension folder, uninstall). The last page explains the one-time
  *Load unpacked* step and can open Chrome's, Edge's or Brave's extensions
  page.
- **Upgrades 0.3.0 in place.** There's still one "Grab" in Settings → Apps,
  and the download list is kept. The old `helper\` folder is removed.
- **Updating while a download runs:** setup closes Grab's programs. Press
  **Retry** on that download afterwards and it carries on from where it was.
- **Uninstalling keeps the download list** (`%LOCALAPPDATA%\Grab\state`).
  Downloaded files are never touched.
- If setup can't register the helper with the browsers, the last page says
  so, and a silent install returns a non-zero exit code.
- New guide: [WINDOWS-SETUP.md](docs/windows-setup.md).

### Torrents
- **Download torrents:** right-click a magnet or `.torrent` link → **Download
  torrent**, or paste one into the popup (**Add a torrent or magnet link**).
  Progress, pause, resume and cancel work as for other downloads.
- **Find the torrents on a page:** paste a page's link into **Torrents** in
  the popup, or open the page and press **Find torrents on this tab**. Grab
  lists its magnet and `.torrent` links with their names and sizes; tick the
  ones you want and press **Download selected**.
- **Torrents start reliably, and sooner.** A magnet whose trackers had died,
  or that named none, used to find no one and fail after 10 minutes: aria2's
  DHT had no way in. Grab now gives it DHT entry points (IPv4 and IPv6) and
  adds a list of public trackers, refreshed daily, to every torrent. It also
  connects to up to 200 peers and starts writing data at once. Measured: a
  hash-only magnet went from never starting to 7 MiB/s; a healthy torrent
  started in 6 s instead of 16 s.
- Grab **stops sharing as soon as a torrent is downloaded** (no seeding
  afterwards), and gives up when no one has sent anything for 10 minutes.
- Fixed: **Download link (fast)** on a `.torrent` link started the torrent
  itself, and kept uploading after it finished. It now just saves the
  `.torrent` file.

### Downloads
- The yt-dlp that comes with the setup **updates itself**, at most once a day,
  after a download finishes so it never holds one up. After you install the
  setup again, the next video download checks for an update.
- On sites yt-dlp doesn't support, the quality buttons now use the detected
  stream instead of failing with *"Unsupported URL"*.
- **Detected streams with signed links** no longer fail with *"HTTP Error
  403: Forbidden"*. Grab now sends the player's own Origin, Referer and
  User-Agent (some hosts tie the link to the User-Agent), and connects like
  Chrome does (`--impersonate chrome`), since some hosts refuse anything that
  doesn't look like a browser.
- A download whose name is already taken in **Downloads\Grabbed** now says
  so, instead of aria2's *"exists, but a control file does not exist"*.

### For maintainers
- `windows/installer/build.ps1` builds the setup. It downloads each tool at a
  pinned version and checks its SHA-256. ffmpeg is the gyan.dev 9.0.2 release
  build.
- The PyInstaller helper (`grab_host.exe`, `host/grab_setup.py`,
  `windows/grab.iss`) is gone. The browser starts `grab_host.bat`, which runs
  `grab_host.py` with the bundled Python.
- CI installs the new setup over the 0.3.0 release, runs real downloads
  through it, re-installs during a running download, and checks the
  uninstall.

## 0.3.0 (2026-10-20)

The first release.

- **Download button on videos**, with a quality menu and *Audio only (MP3)*;
  downloads through yt-dlp. Streams detected on unknown sites (HLS/DASH)
  are listed too, and DRM-protected ones are marked instead of tried.
- **Right-click menu:** save the full-size image, download a link fast (16
  connections through aria2), download the video on a page or behind a link.
- **Popup** with progress, pause, resume, cancel, retry, and open file or
  folder.
- **"Use my browser login → This browser":** the browser hands the site's
  cookies to the helper for one download, for private, members-only or
  age-restricted videos. This fixes *"Could not copy Chrome cookie database"*
  on Windows.
- **Browsers:** Chrome, Edge, Brave, Opera, Vivaldi, Chromium and Firefox
  128 or newer.
- **Windows setup program** (`Grab-Setup.exe`, PyInstaller-based, tools
  through winget) and a script install (`windows\install.cmd`). On Linux,
  `install.sh` handles Arch, Ubuntu and Fedora.
- Falls back to IPv4 when IPv6 doesn't answer, which used to hang on
  *"Fetching video info…"*.
- [ISSUES.md](docs/known-issues.md) lists the problems found so far, with their causes
  and fixes.
