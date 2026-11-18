# Installing Grab

Grab adds a **Download** button to videos in your browser, plus right-click options
to save full-size images and to download big files quickly. Everything runs
on your own computer: there are no accounts, servers or tracking.

**You need:** Windows 10/11 or Linux, a browser (Chrome, Edge, Brave, Opera,
Vivaldi, Chromium, or Firefox 128 or newer), and about 5 minutes.

There are two parts: a small helper program that does the downloading, and
the browser extension. Set up the helper first (step 2), then the extension
(step 3).

---

## 1. Get the files

Open the **[Releases page](https://github.com/persistentkeepalive/grab/releases/latest)**
and download the file for your system:

| Your system | File |
|---|---|
| **Windows** | `Grab-Setup-<version>.exe`. Nothing to unpack: go straight to step 2a. |
| **Linux** | `grab-<version>-linux.tar.gz` |

**Linux:** unpack it somewhere permanent, such as `~/Apps`, not your
Downloads folder or a temporary folder: the browser loads the extension from
there. `tar -xzf grab-<version>-linux.tar.gz -C ~/Apps`

Developers can `git clone` the repo instead; it has the same files, plus
`windows\install.cmd`, a script install for Windows.

---

## 2a. Windows

**The easy way: `Grab-Setup-<version>.exe`**

1. Double-click it. Windows says **"Windows protected your PC"** because the
   program isn't signed (signing costs money every year): click
   **More info → Run anyway**.
2. Click **Install**. The setup brings everything Grab uses (its own copy of
   Python, plus **yt-dlp, ffmpeg, aria2, deno**), so it needs no internet and
   no winget, and checks at the end that the helper works.
3. On the last page, leave **Show the extension folder** ticked (and **Open
   Chrome's extensions page**, if offered) and click **Finish**. That folder
   is the one to pick in step 3.

It needs no administrator rights. Everything goes into your own user folder
(`%LOCALAPPDATA%\Grab`), and it shows up in **Settings → Apps** like any other
program. [Windows setup guide](windows-setup.md) is the step-by-step guide.

**Or, from a clone of the repo: `install.cmd`** (for developers)

1. Open the repo folder, then the `windows` folder.
2. Double-click **`install.cmd`**.
   - If you see "Windows protected your PC", click **More info → Run anyway**.
     It's a plain text script, and you can open it in Notepad to read it first.
   - It installs the tools through winget (the setup brings its own),
     plus **Python**, which the script version runs on.
3. Wait for **"Helper is working."** in green. The window then shows the
   folder to use in step 3.

It sets the helper up for Chrome, Edge, Brave, Opera, Vivaldi, Chromium and
Firefox all at once, so it doesn't matter which one you use.

If your browser was open during the install, **close and reopen it once**.

---

## 2b. Linux

Open a terminal in the unpacked `grab-<version>` folder.

**1. Install the tools** (needs your password):

Arch, Manjaro, EndeavourOS:
```sh
sudo pacman -S --needed yt-dlp aria2 ffmpeg deno
```
Some sites only allow downloads that connect like a browser, which needs
yt-dlp with `curl_cffi`. `yt-dlp --list-impersonate-targets` shows whether
yours can (targets not marked "unavailable"). If it can't, use the
standalone build from the Ubuntu steps below instead of the package.

Ubuntu, Mint, Pop!_OS, Debian:
```sh
sudo apt install aria2 ffmpeg
# yt-dlp: the official standalone build. The apt package is usually too old for
# YouTube, and only this build can connect like a browser (some sites need that).
# On an ARM machine use yt-dlp_linux_aarch64 instead of yt-dlp_linux.
mkdir -p ~/.local/bin && curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux -o ~/.local/bin/yt-dlp && chmod a+rx ~/.local/bin/yt-dlp
# deno (YouTube needs it)
curl -fsSL https://deno.land/install.sh | sh
```

Fedora:
```sh
sudo dnf install aria2 ffmpeg-free
# for the full ffmpeg, enable RPM Fusion and install "ffmpeg" instead
mkdir -p ~/.local/bin && curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux -o ~/.local/bin/yt-dlp && chmod a+rx ~/.local/bin/yt-dlp
curl -fsSL https://deno.land/install.sh | sh
```

**2. Install the helper** (no sudo):
```sh
./install.sh              # every browser it finds, plus Chrome
./install.sh --brave      # also a browser you haven't opened yet
                          # (--edge, --opera, --vivaldi, --chromium, --firefox, --all)
```
It finishes with a self-test; look for `helper OK` and `yt-dlp, aria2 and
ffmpeg found`. If tools are still missing, it prints the exact commands to
run. Run those, then run `./install.sh` again.

> **Snap and Flatpak browsers usually don't work.** They're sandboxed and
> can't start the helper. Ubuntu's default `chromium` is a Snap, so use
> **Google Chrome** (the `.deb` from google.com/chrome) or Brave instead. The
> Snap Firefox on recent Ubuntu can run helpers; if Grab says the helper isn't
> installed there, use Mozilla's `.deb` Firefox.

---

## 3. Add the extension to your browser (Windows and Linux)

### Chrome, Edge, Brave, Opera, Vivaldi, Chromium

1. Go to the extensions page: **`chrome://extensions`** (Edge:
   `edge://extensions`, Brave: `brave://extensions`, Opera:
   `opera://extensions`, Vivaldi: `vivaldi://extensions`).
2. Turn on **Developer mode** (top right; on the left in Edge).
3. Click **Load unpacked** and choose the extension folder:
   - **Windows:** `%LOCALAPPDATA%\Grab\extension`. Paste that into the folder
     picker's address bar.
   - **Linux:** the `extension` folder inside the unpacked `grab-<version>` folder.
4. Check that **Grab** appears with the ID **`jhjfefgonnnilmhedbifpgogjdeceebj`**.
5. Click the puzzle-piece icon in the toolbar and pin **Grab**.
6. **Reload any tabs that were already open.**

Click the Grab icon. The top line should read *"Saving to …/Downloads/Grabbed"*.
If it shows a red message instead, see Troubleshooting below.

The browser may sometimes remind you that developer-mode extensions are on.
That's expected for extensions that aren't from a web store, and it's safe to
keep them on.

### Firefox

Firefox only keeps add-ons that Mozilla has signed, so there are two ways:

**Quick try (until Firefox closes):**
1. Go to **`about:debugging#/runtime/this-firefox`**.
2. Click **Load Temporary Add-on…** and pick **`manifest.json`** inside the
   Firefox copy the installer made: `%LOCALAPPDATA%\Grab\extension-firefox` on
   Windows, `~/.local/share/grab/extension-firefox` on Linux. (Not the plain
   `extension` folder: that one is for Chrome and the others.)

**Keep it installed:** make a zip of the `extension-firefox` folder's *contents*:
- **Windows** (PowerShell):
  `Compress-Archive -Path "$env:LOCALAPPDATA\Grab\extension-firefox\*" -DestinationPath "$env:USERPROFILE\Desktop\grab.zip" -Force`
- **Linux:** `cd ~/.local/share/grab/extension-firefox && zip -r ~/grab.zip .`

Then either:
- **Get it signed (any Firefox, free):** sign in at
  [addons.mozilla.org/developers](https://addons.mozilla.org/developers/),
  choose **Submit a New Add-on → On your own**, upload `grab.zip`, and download
  the signed `.xpi` it gives back. In Firefox: `about:addons` → gear icon →
  **Install Add-on From File…** → pick the `.xpi`. Signing "on your own" doesn't
  publish it; only you get the file.
- **Or skip signing (Firefox Developer Edition, Nightly or ESR only):** open
  `about:config`, set `xpinstall.signatures.required` to `false`, rename
  `grab.zip` to `grab.xpi`, and install it from `about:addons` as above.

If the Grab popup says it isn't allowed on websites, click **Allow** there (or
`about:addons` → Grab → **Permissions** → turn on access to all websites), then
reload your tabs. Firefox doesn't show an extension ID; it uses
`grab@local.grab`, which the helper is registered for.

---

## 4. Using it

| To… | Do this |
|---|---|
| Download a video | Hover over it → **Download** (top-right corner) → pick a quality, or **Audio only (MP3)** |
| Download a voice message or other audio (a web chat, a podcast) | Play it, click the Grab icon → **On this tab** → **Download**. Or right-click an audio player → **Download this audio** |
| Save a full-size image | Right-click it → **Save full-size image** |
| Download a big file fast | Right-click the link → **Download link (fast, 16 connections)** |
| Download the video on a page | Right-click the page → **Download video on this page** |
| Download a torrent | Right-click a magnet or `.torrent` link → **Download torrent**, or paste the link under **Add a torrent or magnet link** in the Grab popup |
| See progress, pause, resume, cancel | Click the Grab icon in the toolbar |

- Files go to **Downloads/Grabbed**. You get a notification when each one
  finishes. To use another folder: **Settings → Save downloads to**, then
  **Choose…** (or type the folder and press **Save**). Videos, files,
  torrents and full-size images all go there; if the folder isn't there
  (an unplugged drive), Grab uses Downloads/Grabbed until it's back.
- Downloads keep going if you close the browser. **Pause** keeps what's already
  downloaded, and **Resume** carries on from there, even after a restart.
- **Video on a site Grab doesn't know?** Play it for a few seconds, then click
  **Download**. A **Detected streams** section appears in the menu; pick the
  one with the right quality or length.
- **Private or members-only videos** (Instagram, Facebook…): log in to the
  site in your browser, then in the Grab popup open **Settings → Use my
  browser login** and choose **This browser**. It works in every supported
  browser, on Windows too. The site's cookies go to the helper on your computer
  only, and are deleted when the download finishes.
- **Settings → Never show the button on** lists sites where the Download
  button stays hidden.
- **Torrents** download from other people's computers, which see your IP
  address, and pieces are shared with them while it downloads. Grab stops
  sharing as soon as the download is done, and gives up if no one has sent
  anything for 10 minutes. A plain **Download link** on a `.torrent` link just
  saves the `.torrent` file.

**What it can't do:** Netflix, Prime Video, Disney+, Hotstar, Spotify and
similar services use DRM copy protection. Grab marks those streams
*"DRM-protected — can't download"* and doesn't try.

---

## Updating

**From the popup (from 0.4.3 on):** when a new version is out, a blue dot
appears on Grab's icon and a notification says so (once). Grab's popup
says *"Grab X.Y.Z is available"*. Press **Update**: Grab downloads it, checks
it against the release's checksums, installs it and restarts the extension.
This works for installs made with `Grab-Setup` (Windows) and from the Linux
tar.gz. Let running downloads finish or pause them first. Firefox then needs
the new `extension-firefox` loaded or installed again (see Firefox above).
**Settings → Check for updates** turns the check off.

By hand, or for a `git clone` or `install.cmd` install, get the new version
(the new setup or tar.gz from the Releases page, or `git pull`), then:

- **Windows:** run the new `Grab-Setup` (or `windows\install.cmd` again).
  If it offers to close Grab's helper because a download is running, let it,
  then press **Retry** on that download afterwards; it carries on from where it was.
- **Linux:** run `./install.sh` again.

Then click **↻** on Grab in `chrome://extensions` (or your browser's
extensions page) and reload your open tabs. Firefox: load or install the new
version again (see Firefox above).

Keep yt-dlp current; sites change often and old versions stop working:
- **Windows, installed with the setup:** nothing to do; its yt-dlp updates
  itself once a day
- **Windows, installed with `install.cmd`:** `winget upgrade yt-dlp.yt-dlp`
- **Arch:** normal system updates
- **Ubuntu, Fedora (official build):** `yt-dlp -U`

---

## Uninstalling

1. Remove Grab from your browser's extensions page (Firefox: `about:addons`).
2. Then:
   - **Windows, installed with the setup:** **Settings → Apps → Installed
     apps → Grab → Uninstall**. Your downloads and the download list
     (`%LOCALAPPDATA%\Grab\state`) stay.
   - **Windows, installed with `install.cmd`:** double-click
     `windows\uninstall.cmd`. It lists exactly what it will remove and waits
     for you to type `YES`. Your downloads are never touched.
   - **Linux:** delete these yourself:
     - `~/.local/share/grab/`
     - `~/.local/state/grab/` (the download list)
     - `local.grab.json` in `~/.config/google-chrome/NativeMessagingHosts/`
       (and the Brave, Chromium, Edge, Opera or Vivaldi equivalent), and in
       `~/.mozilla/native-messaging-hosts/` for Firefox

The setup's own tools go with it. Tools you installed yourself (with
`install.cmd`, winget or a package manager) stay; remove them with your
package manager or `winget uninstall` if nothing else uses them.

---

## Troubleshooting

| What you see | Fix |
|---|---|
| Popup: *"Grab helper is not installed"* | The install step didn't finish, or the browser was open during it. Run the installer again, then restart the browser. |
| Popup: *"Missing: yt-dlp…"* | Install the missing tool (step 2), run the installer again, restart the browser. |
| *"Could not copy Chrome cookie database"*, or a cookie decrypt error | **Settings → Use my browser login → This browser**, then **Retry**. |
| No Download button on videos | Reload the tab. Check the site isn't in **Settings → Never show the button on**. Very small videos (under ~200×110) don't get the button. |
| Button says **Failed** | Hover over it to see why. *"Unsupported URL"* on an unknown site: play the video, then use **Detected streams**. |
| YouTube fails or only offers low quality | Update yt-dlp (see Updating) and make sure **deno** is installed. |
| Windows: *"Windows protected your PC"* | **More info → Run anyway**. |
| Linux: nothing happens at all | Snap/Flatpak browser? Use the `.deb`/`.rpm` Chrome, Brave or Firefox. |
| Firefox: no button, or no **Allow** prompt | Check `about:addons` → Grab → **Permissions** → access to all websites, then reload the tab. |

Still stuck? Send a screenshot of the installer window or the popup, plus the
log file:
- **Windows:** `%LOCALAPPDATA%\Grab\state\host.log`
- **Linux:** `~/.local/state/grab/host.log`
