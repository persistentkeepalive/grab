# Installing Grab

Grab adds a **Download** button to videos in Chrome, plus right-click options
to save full-size images and to download big files quickly. Everything runs
on your own computer: there are no accounts, servers or tracking.

**You need:** Windows 10/11 or Linux, Google Chrome (Brave, Edge and Chromium
work too), and about 5 minutes.

There are two parts: a small helper program that does the downloading, and
the Chrome extension. Set up the helper first (step 2), then the extension
(step 3).

---

## 1. Get the files

Use whichever of these applies:

- **You were sent a zip:** save it and unzip it somewhere permanent, such as
  `Documents\Grab` or `~/Apps/grab`. Not your Downloads folder, and not a
  temporary folder.
- **You have access to the GitHub repo:** open it, click **Code → Download
  ZIP**, then unzip it as above. If you use git: `git clone <repo URL>`.

**Windows:** before unzipping, right-click the zip → **Properties** → tick
**Unblock** → **OK**. Otherwise Windows warns about every script inside.

---

## 2a. Windows

1. Open the unzipped folder, then the `windows` folder.
2. Double-click **`install.cmd`**.
   - If you see "Windows protected your PC", click **More info → Run anyway**.
     It's a plain text script, and you can open it in Notepad to read it first.
   - It installs the tools Grab uses through Windows' own package manager
     (winget): **Python, yt-dlp, aria2, ffmpeg, deno**. Tools you already
     have are skipped. The first time, winget may ask you to accept its terms:
     type `Y`.
   - It needs no administrator rights. Everything goes into your own user
     folder (`%LOCALAPPDATA%\Grab`).
3. Wait for **"Helper is working."** in green. The window then shows the
   folder to use in step 3.

**Using Brave or Edge?** Run it from a terminal with an option. Open the
`windows` folder, click the address bar, type `cmd` and press Enter, then:

```
install.cmd -Brave
install.cmd -Edge
```

If Chrome was open during the install, **close and reopen it once**.

---

## 2b. Linux

Open a terminal in the unzipped folder.

**1. Install the tools** (needs your password):

Arch, Manjaro, EndeavourOS:
```sh
sudo pacman -S --needed yt-dlp aria2 ffmpeg deno
```

Ubuntu, Mint, Pop!_OS, Debian:
```sh
sudo apt install aria2 ffmpeg
# yt-dlp: use the official build; the apt package is usually too old for YouTube
mkdir -p ~/.local/bin && curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp -o ~/.local/bin/yt-dlp && chmod a+rx ~/.local/bin/yt-dlp
# deno (YouTube needs it)
curl -fsSL https://deno.land/install.sh | sh
```

Fedora:
```sh
sudo dnf install aria2 ffmpeg-free
# for the full ffmpeg, enable RPM Fusion and install "ffmpeg" instead
mkdir -p ~/.local/bin && curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp -o ~/.local/bin/yt-dlp && chmod a+rx ~/.local/bin/yt-dlp
curl -fsSL https://deno.land/install.sh | sh
```

**2. Install the helper** (no sudo):
```sh
./install.sh              # Google Chrome
./install.sh --brave      # or --chromium, --edge, --all
```
It finishes with a self-test; look for `helper OK` and `yt-dlp, aria2 and
ffmpeg found`. If tools are still missing, it prints the exact commands to
run. Run those, then run `./install.sh` again.

> **Snap and Flatpak browsers don't work.** They're sandboxed and can't start
> the helper. Ubuntu's default `chromium` is a Snap, so use **Google Chrome**
> (the `.deb` from google.com/chrome) or Brave instead.

---

## 3. Add the extension to Chrome (Windows and Linux)

1. In Chrome, go to **`chrome://extensions`** (Brave: `brave://extensions`,
   Edge: `edge://extensions`).
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked** and choose the extension folder:
   - **Windows:** `%LOCALAPPDATA%\Grab\extension`. Paste that into the folder
     picker's address bar.
   - **Linux:** the `extension` folder inside the unzipped folder.
4. Check that **Grab** appears with the ID **`jhjfefgonnnilmhedbifpgogjdeceebj`**.
5. Click the puzzle-piece icon in the toolbar and pin **Grab**.
6. **Reload any tabs that were already open.**

Click the Grab icon. The top line should read *"Saving to …/Downloads/Grabbed"*.
If it shows a red message instead, see Troubleshooting below.

Chrome may sometimes remind you that developer-mode extensions are on. That's
expected for extensions that aren't from the Chrome Web Store, and it's safe
to keep them on.

---

## 4. Using it

| To… | Do this |
|---|---|
| Download a video | Hover over it → **Download** (top-right corner) → pick a quality, or **Audio only (MP3)** |
| Save a full-size image | Right-click it → **Save full-size image** |
| Download a big file fast | Right-click the link → **Download link (fast, 16 connections)** |
| Download the video on a page | Right-click the page → **Download video on this page** |
| See progress, pause, resume, cancel | Click the Grab icon in the toolbar |

- Files go to **Downloads/Grabbed**. You get a notification when each one
  finishes.
- Downloads keep going if you close Chrome. **Pause** keeps what's already
  downloaded, and **Resume** carries on from there, even after a restart.
- **Video on a site Grab doesn't know?** Play it for a few seconds, then click
  **Download**. A **Detected streams** section appears in the menu; pick the
  one with the right quality or length.
- **Private or members-only videos** (Instagram, Facebook…): in the Grab popup
  open **Settings → Use my browser login** and choose the browser you're
  logged in with. **On Windows choose Firefox**: Chrome encrypts its logins
  there in a way the downloader can't read.
- **Settings → Never show the button on** lists sites where the Download
  button stays hidden.

**What it can't do:** Netflix, Prime Video, Disney+, Hotstar, Spotify and
similar services use DRM copy protection. Grab marks those streams
*"DRM-protected — can't download"* and doesn't try.

---

## Updating

Get the new version (new zip, or `git pull`), then:

- **Windows:** run `windows\install.cmd` again.
- **Linux:** run `./install.sh` again.

Then click **↻** on Grab in `chrome://extensions` and reload your open tabs.

Keep yt-dlp current; sites change often and old versions stop working:
- **Windows:** `winget upgrade yt-dlp.yt-dlp`
- **Arch:** normal system updates
- **Ubuntu, Fedora (official build):** `yt-dlp -U`

---

## Uninstalling

1. Remove Grab in `chrome://extensions`.
2. Then:
   - **Windows:** double-click `windows\uninstall.cmd`. It lists exactly what it
     will remove and waits for you to type `YES`. Your downloads are never
     touched.
   - **Linux:** delete these yourself:
     - `~/.local/share/grab/`
     - `~/.local/state/grab/` (the download list)
     - `local.grab.json` in `~/.config/google-chrome/NativeMessagingHosts/`
       (or the Brave, Chromium or Edge equivalent)

The tools (yt-dlp, aria2, ffmpeg, deno, Python) stay installed; remove them
with your package manager or `winget uninstall` if nothing else uses them.

---

## Troubleshooting

| What you see | Fix |
|---|---|
| Popup: *"Grab helper is not installed"* | The install step didn't finish, or Chrome was open during it. Run the installer again, then restart Chrome. |
| Popup: *"Missing: yt-dlp…"* | Install the missing tool (step 2), run the installer again, restart Chrome. |
| No Download button on videos | Reload the tab. Check the site isn't in **Settings → Never show the button on**. Very small videos (under ~200×110) don't get the button. |
| Button says **Failed** | Hover over it to see why. *"Unsupported URL"* on an unknown site: play the video, then use **Detected streams**. |
| YouTube fails or only offers low quality | Update yt-dlp (see Updating) and make sure **deno** is installed. |
| Windows: *"Windows protected your PC"* | **More info → Run anyway**, or Unblock the zip before unzipping (step 1). |
| Linux: nothing happens at all | Snap/Flatpak browser? Use the `.deb`/`.rpm` Chrome or Brave. |

Still stuck? Send a screenshot of the installer window or the popup, plus the
log file:
- **Windows:** `%LOCALAPPDATA%\Grab\state\host.log`
- **Linux:** `~/.local/state/grab/host.log`
