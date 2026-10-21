# Changelog

What changed in each release of Grab. The newest is at the top.

## Unreleased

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
- New guide: [WINDOWS-SETUP.md](WINDOWS-SETUP.md).

### Downloads
- The yt-dlp that comes with the setup **updates itself**, at most once a day,
  after a download finishes so it never holds one up. After you install the
  setup again, the next video download checks for an update.
- On sites yt-dlp doesn't support, the quality buttons now use the detected
  stream instead of failing with *"Unsupported URL"*.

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
- [ISSUES.md](ISSUES.md) lists the problems found so far, with their causes
  and fixes.
