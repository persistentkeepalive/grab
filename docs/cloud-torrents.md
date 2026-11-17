# Cloud torrents

Downloading a torrent on your own computer is often slow. A home connection
usually can't accept incoming connections (the router or the internet
provider is in the way), so few people can send you anything. Grab can hand
magnet links to a machine on a fast, open connection instead, and then fetch
the finished files from it over HTTPS at your full speed, over 16 connections
like any other Grab download.

There are two options. Choose one in **Settings → Torrents**:

| | TorBox | Your own rqbit server |
|---|---|---|
| What it is | A paid cloud service with a free plan | Open-source torrent software on a server you rent |
| Speed | Popular torrents are usually ready **at once** (it already has them) | The server still has to download it, but much faster than at home |
| Size limit | Set by your plan | The server's disk |
| Costs | Free plan, or a paid plan | A small server (a few dollars a month) |
| Who sees the download | TorBox | Only your server |

How it works:

1. You start a magnet link as usual (right-click, paste, or find on a page).
2. The download list shows **In TorBox** (or **In your server**) with its
   progress, then **Fetching from …** as the files come to your computer.
3. Once Grab has every file, it removes the torrent from TorBox (which frees
   your plan's slot) or from your server (which frees its disk).

If the service refuses the torrent (too big, a full plan, a wrong key), or
the torrent makes no progress there for 10 minutes, Grab downloads it
peer-to-peer as usual instead. The download list says why. If fetching a
finished torrent from the service fails, the download shows an error, and
**Retry** carries on from where it stopped. Files already fetched aren't
downloaded again.

Only **magnet links** go to the cloud. Links to `.torrent` files always
download peer-to-peer: they may come from a private tracker, and private
trackers ban accounts whose torrents are downloaded anywhere else.

A torrent that was already in your TorBox account or on your server before
Grab asked for it is used as it is, and left there afterwards.

Pause and Resume work in both stages. **Cancel** also removes the torrent from
the service. **Clear finished** removes what a failed download left there.

The service's details (the API key, or the server address, username and
password) are kept by Grab's helper in `cloud.json` in its `state` folder,
readable by your user only. The extension can save them, but never reads the
key or the password back.

## TorBox

1. Make an account at [torbox.app](https://torbox.app).
2. Copy your API key from its **Settings** page.
3. In Grab: **Settings → Torrents → Through TorBox**, paste the key, then
   press **Test**.

The free plan works through the API, but takes one torrent at a time and
has a size limit. Check TorBox's site for the current plans and limits.

## Your own rqbit server

[rqbit](https://github.com/ikatson/rqbit) is a small open-source torrent
program with a web API, which is what Grab talks to. Run it on a Linux
server (any small VPS will do), behind HTTPS and a password.

> **Read this first.** A server that downloads torrents joins public swarms
> under the server's IP address. Rights holders watch the swarms of popular
> films and series, and their copyright notices go to whoever owns the server.
> Many hosting companies suspend servers over them. Don't run this on a server
> that also does something you depend on, such as your VPN or website, or on
> one that belongs to your employer. Rent a separate, cheap one from a host
> that allows torrent traffic. Only download what you're allowed to.

These steps are a starting point, written for Debian or Ubuntu with
[Caddy](https://caddyserver.com) for HTTPS. You need a domain name pointing
at the server.

1. Install rqbit (check the
   [releases page](https://github.com/ikatson/rqbit/releases) for the newest
   version, and `-linux-arm64` on ARM servers):

   ```sh
   sudo useradd --system --create-home --home-dir /var/lib/rqbit rqbit
   sudo curl -fL -o /usr/local/bin/rqbit \
     https://github.com/ikatson/rqbit/releases/download/v9.1.0/rqbit-linux-amd64
   sudo chmod 755 /usr/local/bin/rqbit
   ```

2. Run it as a service, listening on the server itself only, with a
   password. Pick your own username and a long random password, and keep
   them in a file only root can read:

   ```sh
   echo 'RQBIT_HTTP_BASIC_AUTH_USERPASS=grab:CHANGE-ME-long-random-password' | sudo tee /etc/rqbit.env >/dev/null
   sudo chmod 600 /etc/rqbit.env
   ```

   ```ini
   # /etc/systemd/system/rqbit.service
   [Unit]
   Description=rqbit torrent server
   After=network-online.target
   Wants=network-online.target

   [Service]
   User=rqbit
   EnvironmentFile=/etc/rqbit.env
   ExecStart=/usr/local/bin/rqbit --http-api-listen-addr 127.0.0.1:3030 server start /var/lib/rqbit/downloads
   Restart=on-failure

   [Install]
   WantedBy=multi-user.target
   ```

   ```sh
   sudo systemctl daemon-reload && sudo systemctl enable --now rqbit
   ```

   These options are from rqbit 9.1; if one is refused, check `rqbit --help`.

3. Put HTTPS in front of it with Caddy, which gets the certificate by itself:

   ```
   # /etc/caddy/Caddyfile
   torrents.example.com {
       reverse_proxy 127.0.0.1:3030
   }
   ```

   ```sh
   sudo systemctl reload caddy
   ```

4. In Grab: **Settings → Torrents → Through my own rqbit server**. Enter
   `https://torrents.example.com`, the username and the password, then press
   **Test**.

If the server is only reachable over your own VPN, `http://` and its VPN
address also work. The password then travels unencrypted, which is fine
inside a VPN but not over the open internet.

Grab removes each torrent from the server, files included, once it has
downloaded them. Anything you add to rqbit yourself (with its web page at
`/web/`) is left alone.
