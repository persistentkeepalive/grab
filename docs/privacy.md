# Privacy

**Grab collects nothing.** There are no accounts, no analytics, no telemetry
and no Grab servers. Everything runs on your computer: the browser extension
and a helper program it talks to.

## What stays on your computer

| What | Where | For how long |
|---|---|---|
| Downloaded files | `Downloads/Grabbed`, or the folder chosen in **Settings** | Until you delete them |
| The download list (name, address, folder, progress, errors) | Windows: `%LOCALAPPDATA%\Grab\state\jobs`<br>Linux: `~/.local/state/grab/jobs` | Until you press **Clear finished** |
| The helper's log | `host.log` in the same `state` folder | Up to about 1 MB, plus one older copy |
| Settings (quality menu, login choice, blocked sites) | The browser's extension storage | Until you change them or remove Grab |
| Streams detected in a tab, torrents found on a page | The browser's memory | Until the tab closes (streams) or an hour passes (torrents) |
| The download folder, and how many downloads run at once | `settings.json` in the `state` folder | Until you change it |
| Cloud torrent settings (TorBox API key, or your rqbit server's address, username and password) | `cloud.json` in the `state` folder, readable by your user only | Until you change them |
| A site's cookies, only with **Use my browser login → This browser** | A file in the `state` folder only your user can read | Deleted when that download finishes or is cleared |

The extension reads the pages you visit only to find videos, images and
torrent links when you use Grab on them. It doesn't record which pages you
visit.

## What Grab connects to

Grab only connects to the internet for what you ask it to do, plus two
small updates:

- **The sites you download from.** Grab or its tools request the page,
  video, image, file or torrent you chose. To work out a video's quality,
  label a detected stream or find a full-size image, it may fetch the same
  site's page, playlist or image first.
- **Torrents** connect to other people's computers (peers), which see your IP
  address, as with any torrent program. To find peers, Grab asks the
  torrent's own trackers; for magnet links also a list of public trackers,
  and the DHT network starting from `router.bittorrent.com` and
  `dht.transmissionbt.com`. Grab stops sharing once a download is done.
- **Your cloud torrent service, only if you set one up** ([Cloud
  torrents](cloud-torrents.md)). Magnet links go to TorBox
  (`api.torbox.app`) or to your own rqbit server instead, which downloads
  them, and Grab fetches the files from there. TorBox then knows what you
  downloaded, as any such service does. Grab removes each torrent from the
  service once it has the files.
- **GitHub, once a day:**
  - the public tracker list, from `raw.githubusercontent.com/ngosang/trackerslist`
  - on Windows, the bundled yt-dlp checks GitHub for an update, as sites change often
- **GitHub, about every 6 hours:** Grab asks `api.github.com` for the latest
  release of Grab, to offer an update (a dot on its icon, one notification
  per new version, a bar in the popup). Only the request itself is sent
  (with Grab's version in its User-Agent). New versions are downloaded only
  when you press **Update**. **Settings → Check for updates** turns this off.

Nothing about you or your downloads is sent anywhere else.

## Permissions the extension asks for

See [Architecture: privacy and permissions](architecture.md#privacy-and-permissions)
for each browser permission and why Grab needs it.

## Removing everything

Uninstall Grab (see [Uninstalling](install.md#uninstalling)), then delete
the `state` folder above to remove the download list, log and any cookie
files left by paused or failed downloads.
