<div align="center">

# Grab

**A download manager that lives in your browser.**<br>
Videos, full-size images, big files and torrents, downloaded by a small
helper on your own computer.

![Windows 10/11](https://img.shields.io/badge/Windows-10%20%7C%2011-2563eb?style=flat-square)
![Linux](https://img.shields.io/badge/Linux-Arch%20%7C%20Ubuntu%20%7C%20Fedora-2563eb?style=flat-square)
![Browsers](https://img.shields.io/badge/Chrome%20%C2%B7%20Edge%20%C2%B7%20Brave%20%C2%B7%20Firefox-supported-4b5563?style=flat-square)
![License: MIT](https://img.shields.io/badge/license-MIT-4b5563?style=flat-square)

</div>

<p align="center">
  <img src="docs/images/download-button.png" alt="The Download button and quality menu over a video" width="490">
  &nbsp;&nbsp;
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/popup-downloads-dark.png">
    <img src="docs/images/popup-downloads-light.png" alt="The Grab popup with downloads in progress" width="300">
  </picture>
</p>

## Features

- **Videos.** Hover any video for a **Download** button: best quality,
  1080p, 720p, 480p or audio only (MP3). Works on the sites yt-dlp supports,
  and on other sites through the streams the player loads.
- **Logged-in downloads.** Private, members-only and age-restricted videos
  download with your browser's login, handed to the helper for that download
  only.
- **Full-size images.** Right-click an image to save the original, not the
  thumbnail.
- **Fast file downloads.** Right-click a link to download it over 16
  connections. Google Drive and MediaFire links give the file itself, not
  the site's page.
- **Torrents.** Right-click a magnet or `.torrent` link, paste one, or let
  Grab find every torrent on a page and tick the ones you want. Downloads
  stop when finished: no seeding. Slow at home? Let TorBox or your own
  server download magnet links and fetch them from there at full speed
  ([Cloud torrents](docs/cloud-torrents.md)).
- **A real download list.** Progress, pause, resume after a reboot, retry,
  and a notification when each download finishes. Three run at once (you
  can change that); the rest wait their turn.
- **Private by design.** No accounts, servers or tracking. Nothing leaves
  your computer except the download itself.

## Install

Download the newest version from the
**[Releases page](https://github.com/persistentkeepalive/grab/releases/latest)**.

- **Windows 10 / 11:** download `Grab-Setup-<version>.exe` and run it.
  Everything is included, and it needs no admin rights.
  ([Windows guide](docs/windows-setup.md))
- **Linux:** download `grab-<version>-linux.tar.gz`, unpack it somewhere
  permanent and run `./install.sh`. ([Install guide](docs/install.md))

Then add the extension to your browser, once:
[step 3 of the install guide](docs/install.md#3-add-the-extension-to-your-browser-windows-and-linux).

<details>
<summary>More screenshots</summary>
<br>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/popup-torrents-dark.png">
    <img src="docs/images/popup-torrents-light.png" alt="The Torrents tab listing the torrents found on a page" width="300">
  </picture>
  &nbsp;&nbsp;
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/popup-downloads-light.png">
    <img src="docs/images/popup-downloads-dark.png" alt="The Grab popup in the other colour theme" width="300">
  </picture>
</p>
</details>

## How it works

```
 browser extension  ──native messaging──►  helper on your computer  ──►  yt-dlp · aria2 · ffmpeg
 (button, menus, popup)                    (one worker per download)      (videos, files, torrents)
```

The extension finds what to download; the helper downloads it and keeps the
list. Downloads keep running when the browser closes.
→ [Architecture, privacy and permissions](docs/architecture.md)

## Documentation

| Guide | Covers |
|---|---|
| [Install guide](docs/install.md) | Windows and Linux, adding the extension, updating, uninstalling, troubleshooting |
| [Windows setup guide](docs/windows-setup.md) | `Grab-Setup.exe` step by step |
| [Privacy](docs/privacy.md) | What stays on your computer and what Grab connects to (it collects nothing) |
| [Architecture](docs/architecture.md) | How the parts fit, privacy and permissions, limits |
| [Known issues](docs/known-issues.md) | Problems found so far, their causes and fixes |
| [Changelog](CHANGELOG.md) | What changed in each release |
| [Contributing](CONTRIBUTING.md) | Development setup, tests, building and releasing |
| [Security](SECURITY.md) | Reporting a vulnerability, verifying a download |
| [Code of conduct](CODE_OF_CONDUCT.md) | How we treat each other here |

## License

Grab is released under the [MIT License](LICENSE). The Windows setup includes
Python, yt-dlp, aria2, FFmpeg and Deno unchanged, each under its own license;
see [THIRD-PARTY.txt](windows/installer/THIRD-PARTY.txt).
