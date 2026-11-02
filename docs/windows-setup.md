# Grab for Windows: install and activate

Grab adds a **Download** button to videos in your browser, plus right-click
options to save full-size images and to download big files fast. Everything
runs on your own computer.

**You need:** Windows 10 or 11 (64-bit) and one of: Chrome, Edge, Brave,
Opera, Vivaldi, or Firefox 128 or newer. No admin rights, and nothing else to
install: the installer brings everything Grab uses.

There are two steps:

1. **Install:** run `Grab-Setup.exe` (about 2 minutes).
2. **Activate:** turn the extension on in your browser (once, about 1 minute).

---

## 1. Install

1. Download **`Grab-Setup-<version>.exe`**.
2. Double-click it.
   - **"Windows protected your PC"?** Click **More info → Run anyway**. Windows
     shows this for any program that isn't signed with a paid certificate.
3. Click **Install**. It installs for your user only, into
   `%LOCALAPPDATA%\Grab`, and sets the helper up for all supported browsers.
4. At the end it checks that the helper works. If you don't see an error
   message, it does.
5. On the last page, leave **Open Chrome's extensions page** ticked (or tick
   Edge or Brave) and **Show the extension folder**, then click **Finish**.

**Already installed with `install.cmd` or an earlier `Grab-Setup`?** The
installer replaces that install in place and keeps your download list.
Nothing needs removing first.

### What it installs

All of it goes into `%LOCALAPPDATA%\Grab`:

| Part | What it's for |
|---|---|
| `python\` | A private copy of Python, used only by Grab's helper |
| `bin\yt-dlp.exe` | Downloads videos. It updates itself once a day, because sites change often. |
| `bin\aria2c.exe` | Fast 16-connection file downloads |
| `bin\ffmpeg.exe`, `bin\ffprobe.exe` | Joins video and audio, and makes MP3s |
| `bin\deno.exe` | Needed by yt-dlp for YouTube |
| `grab_host.py`, `grab_host.bat` | The helper the browser talks to |
| `extension\` | The extension for Chrome, Edge, Brave, Opera, Vivaldi |
| `extension-firefox\` | The same extension, packaged for Firefox |
| `licenses\` | License texts of the programs above |

The installer also adds one registry key per browser under
`HKEY_CURRENT_USER\Software\…\NativeMessagingHosts\local.grab`, so the browser
can find the helper. It doesn't change anything outside your user, and it
doesn't touch other copies of Python, yt-dlp or ffmpeg you may have.

---

## 2. Activate the extension

Browsers don't let an installer turn an extension on by itself, so you do it
once.

### Chrome, Edge, Brave, Opera, Vivaldi

1. Open the extensions page. The installer can open it for you; otherwise
   type it into the address bar:

   | Browser | Address |
   |---|---|
   | Chrome | `chrome://extensions` |
   | Edge | `edge://extensions` |
   | Brave | `brave://extensions` |
   | Opera | `opera://extensions` |
   | Vivaldi | `vivaldi://extensions` |

2. Turn on **Developer mode**. It's top right in most browsers, and in the
   left sidebar in Edge.
3. Click **Load unpacked**.
4. Choose the folder **`%LOCALAPPDATA%\Grab\extension`**. Paste that into the
   folder picker's address bar and press Enter, then click **Select Folder**.
   If you ticked **Show the extension folder**, it's also open in Explorer.
5. **Grab** appears in the list. In Chrome, Edge and Brave its ID reads
   **`jhjfefgonnnilmhedbifpgogjdeceebj`**.
6. Click the puzzle-piece icon in the toolbar and **pin** Grab.
7. **Reload any tabs that were already open** (F5).

The browser may sometimes remind you that developer-mode extensions are on.
That's normal for extensions that aren't from a web store, and it's safe to
keep it on.

### Firefox

Firefox keeps only add-ons that Mozilla has signed, so pick one of these.

**Quick try (until Firefox closes):**
1. Open **`about:debugging#/runtime/this-firefox`**.
2. Click **Load Temporary Add-on…**.
3. Pick **`manifest.json`** in **`%LOCALAPPDATA%\Grab\extension-firefox`**.
   Use this folder, not the plain `extension` one.

**Keep it installed:** first make a zip of the folder's contents. Open
PowerShell and run:

```powershell
Compress-Archive -Path "$env:LOCALAPPDATA\Grab\extension-firefox\*" -DestinationPath "$env:USERPROFILE\Desktop\grab.zip" -Force
```

Then either:
- **Get it signed (free, any Firefox):** sign in at
  [addons.mozilla.org/developers](https://addons.mozilla.org/developers/),
  choose **Submit a New Add-on → On your own**, upload `grab.zip`, and download
  the signed `.xpi`. In Firefox go to `about:addons`, click the gear icon →
  **Install Add-on From File…** and pick the `.xpi`. "On your own" doesn't
  publish it; only you get the file.
- **Or, in Firefox Developer Edition, Nightly or ESR only:** open
  `about:config`, set `xpinstall.signatures.required` to `false`, rename
  `grab.zip` to `grab.xpi`, and install it from `about:addons` as above.

If the Grab popup says it isn't allowed on websites, click **Allow** there,
then reload your tabs.

### Check that it works

Click the Grab icon in the toolbar. The top line should read
**"Saving to C:\Users\<you>\Downloads\Grabbed"**. If it shows a red message
instead, see Troubleshooting below.

---

## 3. Using it

| To… | Do this |
|---|---|
| Download a video | Hover over it → **Download** (top-right corner) → pick a quality, or **Audio only (MP3)** |
| Download a voice message or other audio (a web chat, a podcast) | Play it, click the Grab icon → **On this tab** → **Download**. Or right-click an audio player → **Download this audio** |
| Save a full-size image | Right-click it → **Save full-size image** |
| Download a big file fast | Right-click the link → **Download link (fast, 16 connections)** |
| Download the video on a page | Right-click the page → **Download video on this page** |
| Download a torrent | Right-click a magnet or `.torrent` link → **Download torrent**, or paste the link under **Torrents** in the Grab popup |
| Pick torrents from a page | In the popup's **Torrents**, paste the page's link and press **Go**, or open the page and press **Find torrents on this tab**. Tick the ones you want → **Download selected** |
| See progress, pause, resume, cancel | Click the Grab icon in the toolbar |

- Files go to **Downloads\Grabbed**, and you get a notification when each one
  finishes. To use another folder: **Settings → Save downloads to → Choose…**.
  Videos, files, torrents and full-size images all go there; if it isn't
  available (an unplugged drive), Grab uses Downloads\Grabbed until it's back.
- **Private, members-only or age-restricted videos:** log in to the site in
  your browser, then in the Grab popup open **Settings → Use my browser
  login → This browser**.
- **A site Grab doesn't know?** Play the video for a few seconds, then click
  **Download** and pick from **Detected streams**.
- **Torrents** download from other people's computers, which see your IP
  address, and pieces are shared with them while it downloads. Grab stops
  sharing as soon as the download is done, and gives up if no one has sent
  anything for 10 minutes. A plain **Download link** on a `.torrent` link just
  saves the `.torrent` file.
- **Netflix, Prime Video, Disney+, Spotify** and similar services use DRM copy
  protection. Grab marks those streams *"DRM-protected — can't download"* and
  doesn't try.

---

## Updating

**From the popup (from 0.4.3 on):** when a new version is out, a blue dot
appears on Grab's icon and a notification says so (once); the popup
shows *"Grab X.Y.Z is available"*. Press **Update**: Grab downloads the new
setup, checks it against the release's checksums, installs it silently and
restarts the extension. Let running downloads finish, or pause them, first.
**Settings → Check for updates** turns the check off.

**By hand:** run the new `Grab-Setup.exe`. Then click **↻** on Grab in your
browser's extensions page (Firefox: load or install the new
`extension-firefox` again), and reload your open tabs.

You don't need to update yt-dlp: it updates itself once a day.

If a download is running, the installer lists Grab's programs as in use and
closes them. The download stops; press **Retry** on it in the popup and it
carries on where it stopped.

## Uninstalling

1. Remove Grab from your browser's extensions page (Firefox: `about:addons`).
2. Open **Settings → Apps → Installed apps**, find **Grab** and click
   **Uninstall**. Or use **Start menu → Grab → Uninstall Grab**.

This removes the helper, the tools and the extension files from
`%LOCALAPPDATA%\Grab`, and the browser registrations. It keeps your
downloaded files in **Downloads\Grabbed**, and the download list in
`%LOCALAPPDATA%\Grab\state`, so a later install still shows it. That folder
can also hold login cookies of paused or failed downloads; delete
`%LOCALAPPDATA%\Grab` after uninstalling to remove those as well.

---

## Troubleshooting

| What you see | Fix |
|---|---|
| Popup: *"Grab helper is not installed"* | Run `Grab-Setup.exe` again, then close and reopen the browser. |
| Popup: *"Missing: yt-dlp…"* | Run `Grab-Setup.exe` again. |
| No **Download** button on videos | Reload the tab. Check the site isn't in **Settings → Never show the button on**. Very small videos don't get the button. |
| Button says **Failed** right after you reloaded Grab | Refresh the tab (F5). Open tabs keep the old copy until you do. |
| No quality menu, it just downloads | Tick **Settings → Show quality menu** in the popup. |
| *"Unsupported URL"* | The site isn't one yt-dlp knows. Play the video, then pick from **Detected streams**. |
| *"Could not copy Chrome cookie database"* | **Settings → Use my browser login → This browser**, then **Retry**. |
| Stuck on *"Fetching video info…"* | Usually a network problem. Grab switches to IPv4 by itself when IPv6 doesn't connect. Check `host.log` (below). |
| *"Windows protected your PC"* | **More info → Run anyway**. |
| First torrent: *"Windows Defender Firewall has blocked some features of aria2c"* | aria2 asks to accept connections from other peers. **Allow** on private networks gives more peers; **Cancel** still works, just with fewer. |
| Torrent fails with *"…is already in Grabbed"* | A file or folder with that name is already there. Move or rename it, then press **Retry**. |
| Torrent stays at 0% and then fails | No one sharing it answered for 10 minutes. Try another link for the same thing. |
| Firefox: no button | `about:addons` → Grab → **Permissions** → turn on access to all websites, then reload the tab. |

Still stuck? Send a screenshot of the popup and the log file:
**`%LOCALAPPDATA%\Grab\state\host.log`**.

[Known issues](known-issues.md) lists problems already found, with their causes.

---

## For maintainers: building Grab-Setup.exe

1. Install Inno Setup 6: `winget install JRSoftware.InnoSetup`.
2. From the repo folder, run:
   ```powershell
   powershell -ExecutionPolicy Bypass -File windows\installer\build.ps1
   ```
3. The result is `dist\Grab-Setup-<version>.exe`. The version comes from
   `extension\manifest.json`, and the script prints the file's SHA-256.

The script downloads Python (embeddable), yt-dlp, aria2, ffmpeg and deno from
their official releases and checks each against a SHA-256. yt-dlp and deno
are checked against the checksum file their release publishes; Python, aria2
and ffmpeg against hashes pinned in `build.ps1`. Downloads are cached in
`windows\installer\build\downloads`. To change a version, edit the variables
at the top of `build.ps1`. It then runs the helper's self-test against the
staged files before compiling. `-NoCompile` stops after staging.

Don't commit `dist\` or `windows\installer\build\`; they're in `.gitignore`.
CI (`.github/workflows/ci.yml`) builds and tests the setup on every push,
and pushing a tag `vX.Y.Z` publishes it as a GitHub release.
