# Security

## Reporting a vulnerability

Please report security problems privately to the maintainer
([@persistentkeepalive](https://github.com/persistentkeepalive)), not in an
issue or pull request.

Include what you found, how to reproduce it, and what it affects. You'll get
an answer within a week, and a fix as soon as one is ready.

## What Grab trusts

- **The helper answers only the Grab extension.** The native messaging
  registration allows one extension ID, fixed by the `key` in
  `extension/manifest.json`.
- **Everything from the browser is untrusted.** The helper accepts only
  http(s) and magnet links, rejects values with line breaks, and passes only
  known options to yt-dlp and aria2, as separate arguments, never through a
  shell. Stream headers are limited to Origin, Referer and User-Agent.
- **Cookies stay local.** For "Use my browser login", a site's cookies go to
  a file only your user can read, used for that download and deleted when it
  finishes or is cleared.
- **Pages can't drive Grab.** Web pages can't message the extension; the
  headers sent with a detected stream are looked up by the extension, never
  taken from the page.
- **The Windows setup checks what it ships.** Each bundled tool is pinned to
  a version and checked against its SHA-256 at build time.

See [Architecture: privacy and permissions](docs/architecture.md#privacy-and-permissions)
for what the extension reads and why.
