# Issues found and fixed

Problems hit while setting up and using Grab on Windows 11 with Chrome
(October 2026), what caused each one, and how it was fixed on the
`fix/login-all-browsers` branch. If you see one of these messages, check the
**If you still see it** line.

---

## 1. "Could not copy Chrome cookie database"

**Symptom:** with **Settings → Use my browser login → Chrome**, every download
failed with:

```
ERROR: Could not copy Chrome cookie database. See https://github.com/yt-dlp/yt-dlp/issues/7271 for more info
```

**Cause:** that setting makes yt-dlp read Chrome's cookie file from disk
(`--cookies-from-browser chrome`). On Windows, Chrome locks the file while it
runs, and since 2024 it also encrypts the contents so only Chrome can read
them. Edge, Brave, Opera, Vivaldi and Chromium do the same, so no Chromium
browser's cookies can be read this way on Windows.

**Fix:** a new option, **Use my browser login → This browser**. When a download
starts, the extension asks the browser for the cookies of the video's site (and
of the page), which the browser hands over already decrypted. The helper writes
them to `state/cookies/<job id>.txt`, readable by your user only, and passes
that file to yt-dlp (`--cookies`) or aria2 (`--load-cookies`). The file is
deleted when the download finishes or is cleared from the list. A paused or
failed download keeps it so Resume and Retry stay logged in. The cookies only
go to the helper on your computer.

Works in every supported browser, on Windows and Linux. Private windows and
Firefox containers use their own cookies.

**If you still see it:** set **Use my browser login** to **This browser** and
press **Retry**.

---

## 2. The error came back even after the fix

**Symptom:** after the fix the message changed to *"Chrome locks and encrypts
its saved logins on Windows…"*, and downloads still failed.

**Cause:** two things.
- The saved setting was still **Chrome**: it was written before **This browser**
  existed and nothing changed it.
- **Retry** reused the login setting the download was *started* with, so
  changing the setting and pressing Retry still used Chrome.

**Fix:**
- On Windows, a saved Chrome, Edge, Brave, Opera, Vivaldi or Chromium choice is
  switched to **This browser** automatically, since it can never work there.
  Those options are shown as *"(not on Windows)"* and can't be picked. Firefox
  still works that way and stays available.
- Resume and Retry now use the login setting as it is *now*, and collect fresh
  cookies.

---

## 3. Retry did nothing; stuck on "Fetching video info…"

**Symptom:** after pressing Retry the download sat on *"Fetching video info…"*
for minutes. One finally finished, very late.

**Cause:** the network gives out IPv6 addresses but IPv6 connections don't get
through. Browsers and `curl` quietly fall back to IPv4. yt-dlp tries IPv6 first
and waits a long time on every connection.

| Test | Result |
|---|---|
| `curl -6 https://www.youtube.com/` | timed out after 10 s |
| `yt-dlp` (default) | no answer after 60 s |
| `yt-dlp --force-ipv4` | video info in 3 s |

**Fix:** before each download the helper tries an IPv6 connection to the site
(3 s limit). If IPv6 doesn't answer but IPv4 does, it runs yt-dlp with
`--force-ipv4` or aria2 with `--disable-ipv6=true`. The result is remembered for
10 minutes in `state/ipv6.json`, so later downloads don't wait. On networks
where IPv6 works, nothing changes.

Afterwards a logged-in YouTube download went from start to finished file in
18 seconds.

**If you still see it:** look in `host.log` for *"IPv6 doesn't answer for this
site, using IPv4"*. If it's there and downloads still hang, the network itself
is slow or blocking the site.

---

## 4. ffmpeg not found when the browser was started before the install

**Symptom:** `ERROR: Postprocessing: ffprobe and ffmpeg not found`.

**Cause:** winget adds ffmpeg to your PATH, but a browser that was already open
keeps the old PATH and passes it to the helper.

**Fix:** on Windows the helper also reads the current PATH saved in the
registry, so it finds tools installed after the browser started.

---

## 5. Chrome warning: "'background.scripts' requires manifest version of 2 or lower"

**Symptom:** a warning under **Errors** on Grab in `chrome://extensions`.

**Cause:** to support Firefox, the manifest had gained a Firefox-only key.
Chrome still loaded the extension and ignored the key, but warned about it.

**Fix:** `extension/manifest.json` is Chromium-only again. The installers run
`firefox/make_firefox.py` to build a separate Firefox copy with Firefox's
manifest:
- Windows: `%LOCALAPPDATA%\Grab\extension-firefox`
- Linux: `~/.local/share/grab/extension-firefox`

**If you still see it:** click **↻** on Grab, then **Clear all** under
**Errors**.

---

## 6. "Failed" on Download right after reloading the extension

**Symptom:** after clicking ↻ on Grab, the Download button on an open tab said
**Failed** straight away. Hovering showed *"Extension was reloaded — refresh
this page"*.

**Cause:** normal Chrome behaviour. Tabs that were open before a reload keep the
old copy of the page script, which can no longer reach the extension.

**Fix:** none needed. **Refresh the tab (F5) after reloading Grab.**

---

## 7. "Uncaught TypeError: Cannot read properties of undefined (reading 'onMessage')"

**Symptom:** this error on Grab, with YouTube as the context, and no Download
button.

**Cause:** a bug added along with Firefox support. The extension used Firefox's
`browser` API name if it existed, otherwise Chrome's `chrome`. But any page
element with `id="browser"` also shows up as `window.browser`, and content
scripts can see the page's elements. YouTube has such an element, so Grab took
an HTML element for the extension API.

**Fix:** `browser` is used only if it really is the extension API (it has
`.runtime`); otherwise `chrome`.

The same change had also broken **Save full-size image**: in the image code,
local variables named `ext` (the file extension) hid the extension API. They're
renamed to `suffix`.

---

## 8. No quality menu on the Download button

**Symptom:** Download started straight away at the best quality, with no
1080p / 720p / 480p / MP3 choice.

**Cause:** **Settings → Show quality menu** had been switched off. Also, the
button read settings only when the page loaded, so switching it back on did
nothing until the tab was refreshed.

**Fix:** changes to the quality menu and the login setting now apply to open
tabs right away. The blocklist still needs a tab refresh, as the popup says.

**If you still see it:** tick **Show quality menu** in the popup's Settings.

---

## Other changes on this branch

- **More browsers.** Edge, Brave, Opera, Vivaldi, Chromium and Firefox 128+
  are supported alongside Chrome. The Windows installer registers the helper
  for all of them at once (the `-Edge` / `-Brave` options are no longer needed).
  The Linux installer registers every browser it finds, Firefox included.
- **Firefox site access.** If Firefox hasn't allowed Grab on websites, the popup
  shows an **Allow** button.
- **Fast file downloads** (right-click → *Download link (fast, 16 connections)*)
  use the **This browser** login too.
- More yt-dlp browsers for the read-from-disk mode: Edge, Opera, Vivaldi.

## Still open

- **Firefox only keeps signed add-ons.** Loading Grab from `about:debugging`
  lasts until Firefox closes. To keep it, sign it for free on
  addons.mozilla.org ("On your own") or use Firefox Developer Edition / Nightly
  / ESR. See the Firefox section of [install guide](install.md).
- **Tested on Chrome only.** Edge, Brave, Opera, Vivaldi and Firefox were
  checked with automated tests and a mock browser API, not yet in the real
  browsers. On Windows, Opera and Vivaldi are expected to read Chrome's helper
  registration. If one of them says *"Grab helper is not installed"*, please
  report it.
- **Snap and Flatpak browsers** on Linux usually can't start the helper. Use the
  `.deb` / `.rpm` versions.
