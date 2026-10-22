# Contributing

## Repository layout

| Path | Contents |
|---|---|
| `extension/` | The browser extension (Manifest V3): content script, background, popup |
| `firefox/make_firefox.py` | Makes the Firefox copy of the extension |
| `host/` | The helper (`grab_host.py`) and its self-test; Python 3.8+, standard library only |
| `install.sh` | Linux install: copies the helper, registers it with every browser found |
| `windows/installer/` | `Grab-Setup.exe`: `build.ps1`, the Inno Setup script, `register.py` |
| `windows/install.cmd` | Windows script install from a clone (tools through winget) |
| `tests/` | End-to-end test of an installed helper; the torrent scanner's test page |
| `docs/` | Install guides, architecture, known issues, screenshots |
| `.github/workflows/ci.yml` | Build and test on Windows and Linux; releases |

## Development setup

**Linux:**

```sh
./install.sh            # installs the helper from this checkout
```

Then load `extension/` in `chrome://extensions` (Developer mode → Load
unpacked). After changing `host/grab_host.py`, run `./install.sh` again;
after changing the extension, click its reload button and reload open tabs.

**Windows:** run `windows\install.cmd`, then load
`%LOCALAPPDATA%\Grab\extension`. Run `install.cmd` again after changes.

The extension ID is fixed by the `key` in `extension/manifest.json`
(`jhjfefgonnnilmhedbifpgogjdeceebj`); the helper only answers that ID.

## Tests

**End-to-end** (`tests/e2e_helper.py`) talks to a helper the way the browser
does and runs real downloads from a local test server: files with cookies,
pause and resume, cancel, yt-dlp, streams that need the player's headers,
and torrents from a local tracker and seeder (no internet needed).

```sh
# Linux, against this checkout's helper
XDG_STATE_HOME=/tmp/grab-state GRAB_OUT_DIR=/tmp/grab-out \
  python3 tests/e2e_helper.py python3 host/grab_host.py
```

On Windows, with no arguments it tests the installed helper. With
`GRAB_TEST_SETUP` set to a `Grab-Setup.exe`, it also re-installs Grab in the
middle of a download and checks that Retry finishes it.

**Torrent scanner:** open `tests/torrent-scan.html` in a browser; it prints
PASS/FAIL lines for the sample markup.

**Checks before a pull request:**

```sh
python3 -m py_compile host/*.py tests/*.py windows/installer/register.py
for f in extension/*.js; do node --check "$f"; done
shellcheck install.sh
```

## Continuous integration

`.github/workflows/ci.yml` runs on every push that touches the code:

- **Windows:** builds `Grab-Setup.exe` with `build.ps1`, installs it over the
  previous release, runs the end-to-end test (including a re-install during
  a download) and uninstalls it, checking that the download list is kept.
- **Linux:** packs `grab-<version>-linux.tar.gz`, installs from it with
  `install.sh` and runs the same end-to-end test.

The built files are under each run's **Artifacts**.

## Building the Windows setup

Needs Inno Setup 6 (`winget install JRSoftware.InnoSetup`):

```powershell
powershell -ExecutionPolicy Bypass -File windows\installer\build.ps1
```

It downloads Python (embeddable), yt-dlp, aria2, FFmpeg and Deno at the
versions pinned at the top of `build.ps1`, checks each SHA-256, runs the
helper's self-test against the staged files and writes
`dist\Grab-Setup-<version>.exe`. `-NoCompile` stops after staging.

## Releasing

1. On `main`, set `version` in `extension/manifest.json`.
2. In `CHANGELOG.md`, rename `## Unreleased` to `## <version> (<date>)`.
3. Commit, then push a matching tag:

   ```sh
   git tag v0.4.1 && git push origin v0.4.1
   ```

CI builds and tests both packages and publishes one release with
`Grab-Setup-<version>.exe`, `grab-<version>-linux.tar.gz`, and that
changelog section as its notes.

## Conventions

- **Branches and pull requests:** work on a branch, open a pull request to
  `main`, merge when CI is green. Describe what changed and how it was tested.
- **Commits:** a short summary line in the imperative ("Fix …", "Add …"),
  then a body saying why, wrapped at 72 columns.
- **Changelog:** every user-visible change gets a line under `## Unreleased`,
  written for users, not developers.
- **Helper:** standard library only, so it runs on any Python 3.8+ and in the
  Windows setup's embeddable Python. Anything from the browser is untrusted:
  validate it before it reaches a command line.
- **Style:** see `.editorconfig`. Comments explain why, not what.
