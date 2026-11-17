#!/usr/bin/env bash
# Install the Grab helper on Linux for the current user (no sudo).
#
#   ./install.sh            every browser found (always includes Chrome)
#   ./install.sh --brave    also Brave even if not found (--chrome, --chromium,
#                           --edge, --opera, --vivaldi, --firefox, --all)
#
# Copies host/ to ~/.local/share/grab/ and registers the helper with the
# browsers as native messaging host "local.grab", allowed for the Grab
# extension only. Re-running is safe and updates the helper; a changed
# registration file is backed up before it is replaced. See docs/install.md.
set -euo pipefail

HOST_NAME=local.grab
EXT_ID=jhjfefgonnnilmhedbifpgogjdeceebj   # fixed by the "key" in extension/manifest.json
GECKO_ID=grab@local.grab                  # Firefox: browser_specific_settings in the same file
SRC_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEST_DIR="$HOME/.local/share/grab"
HOST_PATH="$DEST_DIR/grab_host.py"

# where each browser looks for helpers; the profile folder above it shows
# whether the browser has been used by this user
declare -A BROWSER_DIRS=(
  [chrome]="$HOME/.config/google-chrome/NativeMessagingHosts"
  [brave]="$HOME/.config/BraveSoftware/Brave-Browser/NativeMessagingHosts"
  [chromium]="$HOME/.config/chromium/NativeMessagingHosts"
  [edge]="$HOME/.config/microsoft-edge/NativeMessagingHosts"
  [opera]="$HOME/.config/opera/NativeMessagingHosts"
  [vivaldi]="$HOME/.config/vivaldi/NativeMessagingHosts"
  [firefox]="$HOME/.mozilla/native-messaging-hosts"
  [firefox-snap]="$HOME/snap/firefox/common/.mozilla/native-messaging-hosts"
  [librewolf]="$HOME/.librewolf/native-messaging-hosts"
)
ALL_BROWSERS=(chrome brave chromium edge opera vivaldi firefox firefox-snap librewolf)
is_gecko() { [[ $1 == firefox* || $1 == librewolf ]]; }

browsers=(chrome)
for arg in "$@"; do
  case "$arg" in
    --chrome|--brave|--chromium|--edge|--opera|--vivaldi|--firefox|--librewolf) browsers+=("${arg#--}") ;;
    --all) browsers=("${ALL_BROWSERS[@]}") ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done
for b in "${ALL_BROWSERS[@]}"; do
  if [[ -d "$(dirname "${BROWSER_DIRS[$b]}")" ]]; then browsers+=("$b"); fi
done
# Newer Firefox keeps its profile under ~/.config/mozilla when there's no
# ~/.mozilla, yet still reads helpers from ~/.mozilla/native-messaging-hosts
# (creating that folder doesn't move the profile)
if [[ -d "${XDG_CONFIG_HOME:-$HOME/.config}/mozilla/firefox" ]]; then browsers+=(firefox); fi
# drop duplicates, keep order
mapfile -t browsers < <(printf '%s\n' "${browsers[@]}" | awk '!seen[$0]++')

if [[ $EUID -eq 0 ]]; then
  echo "Run this as your normal user, not with sudo." >&2
  exit 1
fi

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' 2>/dev/null; then
  echo "Python 3.8 or newer is needed (python3 not found or too old)." >&2
  exit 1
fi

# Snap/Flatpak browsers are sandboxed and can't start a helper program
if [[ " ${browsers[*]} " == *" chromium "* ]] && [[ "$(command -v chromium || true)" == /snap/* ]]; then
  echo "Warning: your Chromium is a Snap; Snap browsers can't run helpers like this one."
  echo "         Use Google Chrome or Brave installed from their .deb/.rpm instead."
fi
if command -v flatpak >/dev/null && flatpak list --app 2>/dev/null | grep -qE 'com\.google\.Chrome|com\.brave\.Browser|org\.chromium\.Chromium|com\.microsoft\.Edge|org\.mozilla\.firefox|com\.opera\.Opera|com\.vivaldi\.Vivaldi'; then
  echo "Note: a Flatpak browser is installed. Flatpak browsers can't run the helper;"
  echo "      use the browser's normal .deb/.rpm/package version with Grab."
fi

mkdir -p "$DEST_DIR"
install -m 755 "$SRC_DIR/host/grab_host.py" "$HOST_PATH"
install -m 644 "$SRC_DIR/host/selftest.py" "$DEST_DIR/selftest.py"
echo "helper    -> $HOST_PATH"
# where this copy of Grab lives, so its in-app updater can unpack a new
# release here (it leaves a git checkout alone: that's `git pull`)
python3 -c 'import json, sys; json.dump({"source": sys.argv[1]}, open(sys.argv[2], "w"))' \
  "$SRC_DIR" "$DEST_DIR/install.json"
python3 "$SRC_DIR/firefox/make_firefox.py" "$SRC_DIR/extension" "$DEST_DIR/extension-firefox"

chromium_manifest=$(cat <<EOF
{
  "name": "$HOST_NAME",
  "description": "Grab download helper",
  "path": "$HOST_PATH",
  "type": "stdio",
  "allowed_origins": ["chrome-extension://$EXT_ID/"]
}
EOF
)
# Firefox's format names the add-on instead of a chrome-extension:// origin
gecko_manifest=$(cat <<EOF
{
  "name": "$HOST_NAME",
  "description": "Grab download helper",
  "path": "$HOST_PATH",
  "type": "stdio",
  "allowed_extensions": ["$GECKO_ID"]
}
EOF
)

for b in "${browsers[@]}"; do
  if is_gecko "$b"; then manifest=$gecko_manifest; else manifest=$chromium_manifest; fi
  dir=${BROWSER_DIRS[$b]}
  file="$dir/$HOST_NAME.json"
  mkdir -p "$dir"
  if [[ -f "$file" ]] && ! diff -q <(printf '%s\n' "$manifest") "$file" >/dev/null; then
    cp -p "$file" "$file.bak-$(date +%Y%m%d-%H%M%S)"
    echo "backed up existing $file"
  fi
  printf '%s\n' "$manifest" > "$file.tmp"
  mv "$file.tmp" "$file"
  echo "$b registration -> $file"
done

# ---------- tools ----------

has() { command -v "$1" >/dev/null || [[ -x "$HOME/.local/bin/$1" ]] || [[ -x "$HOME/.deno/bin/$1" ]]; }
case "$(uname -m)" in
  aarch64|arm64) ytdlp_asset=yt-dlp_linux_aarch64 ;;
  armv7l) ytdlp_asset=yt-dlp_linux_armv7l ;;
  *) ytdlp_asset=yt-dlp_linux ;;
esac
missing=()
has yt-dlp || missing+=(yt-dlp)
has aria2c || missing+=(aria2)
has ffmpeg || missing+=(ffmpeg)
has deno || missing+=(deno)

echo
if [[ ${#missing[@]} -eq 0 ]]; then
  echo "yt-dlp, aria2, ffmpeg and deno are installed."
else
  echo "Still needed: ${missing[*]}  (run these in your own terminal)"
  want() { [[ " ${missing[*]} " == *" $1 "* ]]; }
  if command -v pacman >/dev/null; then
    echo "  sudo pacman -S --needed ${missing[*]}"
  else
    sys=()
    want aria2 && sys+=(aria2)
    want ffmpeg && sys+=(ffmpeg)
    if ((${#sys[@]})); then
      if command -v apt >/dev/null; then
        echo "  sudo apt install ${sys[*]}"
      elif command -v dnf >/dev/null; then
        echo "  sudo dnf install ${sys[*]}     (full ffmpeg: enable RPM Fusion first)"
      elif command -v zypper >/dev/null; then
        echo "  sudo zypper install ${sys[*]}"
      else
        echo "  install with your package manager: ${sys[*]}"
      fi
    fi
    # distro yt-dlp packages are often too old for YouTube; use the official
    # standalone build, which also has curl_cffi (connecting like a browser)
    want yt-dlp && echo "  mkdir -p ~/.local/bin && curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/$ytdlp_asset -o ~/.local/bin/yt-dlp && chmod a+rx ~/.local/bin/yt-dlp"
    want deno && echo "  curl -fsSL https://deno.land/install.sh | sh        (needed for YouTube)"
  fi
  echo "Then run ./install.sh again to check."
fi

# some sites refuse downloads that don't connect like a browser; the helper
# then needs a yt-dlp with curl_cffi
ytdlp=$(command -v yt-dlp || echo "$HOME/.local/bin/yt-dlp")
if [[ -x $ytdlp ]] && ! "$ytdlp" --list-impersonate-targets 2>/dev/null | grep -i '^chrome' | grep -vqi unavailable; then
  echo
  echo "Note: this yt-dlp can't connect like a browser (no curl_cffi), which some"
  echo "      sites require. The official standalone build can:"
  echo "  mkdir -p ~/.local/bin && curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/$ytdlp_asset -o ~/.local/bin/yt-dlp && chmod a+rx ~/.local/bin/yt-dlp"
fi

echo
python3 "$DEST_DIR/selftest.py" "$HOST_PATH" || true

cat <<EOF

Next, in Chrome, Edge, Brave, Opera or Vivaldi: open the extensions page
(chrome://extensions, ...), turn on Developer mode, click "Load unpacked"
and pick:  $SRC_DIR/extension
Keep that folder where it is; the browser loads the extension from there.
The extension ID should read $EXT_ID. Reload any tabs that were already open.
Firefox: load $DEST_DIR/extension-firefox (see "Firefox" in docs/install.md).
EOF
