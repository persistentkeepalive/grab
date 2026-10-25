# Security

## Reporting a vulnerability

Report security problems privately, not in an issue or pull request:
**[Report a vulnerability](https://github.com/persistentkeepalive/grab/security/advisories/new)**
(the repository's Security tab → *Report a vulnerability*). Only the
maintainer sees it.

Include what you found, how to reproduce it, and what it affects. You'll get
an answer within a week, and a fix as soon as one is ready. Once it's fixed,
the advisory is published with credit to you, unless you'd rather not be
named.

## Supported versions

Fixes go into the latest release only. Grab is updated by installing the
newest version (see [Updating](docs/install.md#updating)).

## Verifying a download

Every release lists the SHA-256 of its files in `SHA256SUMS`.

- **Windows** (PowerShell): `Get-FileHash .\Grab-Setup-<version>.exe` and
  compare the hash with the one in `SHA256SUMS`.
- **Linux:** `sha256sum -c SHA256SUMS --ignore-missing` in the folder with the
  download.

Grab's in-app updater does this check for you: it installs a new version
only if it matches the release's `SHA256SUMS`, and only from this
repository's GitHub releases.

Releases also carry build provenance: a signed record that the file was built
by this repository's GitHub Actions workflow, from the tagged commit. With the
[GitHub CLI](https://cli.github.com/):

```sh
gh attestation verify Grab-Setup-<version>.exe -R persistentkeepalive/grab
```

## Protecting the code

- **Pull requests only.** Changes reach `main` through pull requests that
  pass CI; only the maintainer publishes releases.
- **Secret scanning** (gitleaks) checks every commit, on every push and pull
  request.
- **Code scanning** (CodeQL) checks the JavaScript, Python and workflows,
  weekly and on every pull request.
- **CI runs with read-only access.** Only the release job may write, and the
  GitHub Actions it uses are pinned to exact commits, updated through
  Dependabot pull requests.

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
