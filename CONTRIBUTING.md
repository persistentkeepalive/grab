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

**Unit tests** (`tests/test_grab_host.py`) cover the helper's own logic
without downloading anything: what it accepts from the browser, the cookie
file, file names, the yt-dlp and aria2 command lines, output parsing, and
the tracker and yt-dlp checks it caches.

```sh
python3 -m pip install pytest
python3 -m pytest
```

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

**Browser-side tests** (CI runs them in headless Chrome; open them in a
browser to see the PASS/FAIL lines):
- `tests/torrent-scan.html`: the torrent scanner on sample markup.
- `tests/media-detect.html`: the real `background.js` fed the network events
  a chat page produces: voice messages listed, sound effects and tiny
  sounds left out, downloading from the popup's list with the player's
  headers, and right-click on audio.
- `tests/update-notice.html`: the real `background.js` with stand-ins for
  the extension APIs: the update dot, one notification per version, the
  notification opening the popup, and the setting turning it all off.
- `tests/video-button.html`: the real `content.js` with stand-ins for the
  extension APIs. It drives the Download button: lazy videos resolving to
  their own file, several videos with several streams (no guessing), a click
  faster than the stream list, and the menu in a small player.

**Linters** (CI runs the same ones, at the same versions):

```sh
npm ci                                   # ESLint and Mozilla's addons-linter
npm run lint                             # the extension
npm run lint:firefox                     # the Firefox build of it
pipx run --spec ruff==0.16.10 ruff check .   # Python
shellcheck install.sh
pwsh -c "Invoke-ScriptAnalyzer -Path windows -Recurse -Settings ./PSScriptAnalyzerSettings.psd1"
actionlint                               # the workflows
```

The settings sit next to the code: `eslint.config.mjs`, `pyproject.toml`
(ruff, pytest) and `PSScriptAnalyzerSettings.psd1`. They catch bugs rather
than enforce a style; an exception needs a comment saying why.

## Continuous integration

`.github/workflows/ci.yml` runs on every pull request (forks included), and
on `main` and release tags:

- **Windows (`build`):** builds `Grab-Setup.exe` with `build.ps1`, installs it
  over the previous release, runs the end-to-end test (including a re-install
  during a download) and uninstalls it, checking that the download list is
  kept.
- **Linux (`packages`):** packs `grab-<version>-linux.tar.gz`, installs from
  it with `install.sh` and runs the same end-to-end test.

- **`lint`:** the linters above. **`unit`:** the unit tests on Python 3.8
  and 3.13 (Linux) and 3.12 (Windows, as Grab-Setup bundles). **`browser`:**
  the torrent scanner in headless Chrome.

The built files are kept as the run's **Artifacts** only for a release tag
or a run started by hand (**Actions → Build and test → Run workflow**, for
a branch whose package you want to try), for one day; a release deletes them
once it's published. The free plan's 500 MB of artifact storage is counted
over the whole month, and keeping them from every push used it up, which
blocked releases until the month reset. All of these jobs are checks a pull
request needs to pass.

`.github/workflows/security.yml` runs on every pull request, on `main` and
weekly:

- **Secrets:** gitleaks scans the whole history (`.gitleaks.toml` lists the
  one known false positive). To run it locally:
  `gitleaks git --config .gitleaks.toml .`
- **CodeQL** scans the JavaScript, Python and workflows (public repository
  only).

Workflows run with a read-only token; only the release job gets write
access. Actions are pinned to a commit with the version in a comment
(`uses: actions/checkout@<sha> # v4.4.0`). Dependabot opens a weekly pull
request to update them; keep that form for new actions.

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

1. On a branch (`release-<version>`), set the version in **both**
   `extension/manifest.json` and `VERSION` in `host/grab_host.py` (a unit
   test fails if they differ; the popup uses it to spot a helper that wasn't
   updated with the extension).
2. In `CHANGELOG.md`, rename `## Unreleased` to `## <version> (<date>)`.
3. Open a pull request and merge it once CI is green.
4. On the updated `main`, push a matching tag (only the maintainer can):

   ```sh
   git tag -a v0.4.2 -m "Grab 0.4.2" && git push origin v0.4.2
   ```

CI builds and tests both packages and publishes one release with
`Grab-Setup-<version>.exe`, `grab-<version>-linux.tar.gz`, their
`SHA256SUMS`, build provenance for both (public repository only), and that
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
