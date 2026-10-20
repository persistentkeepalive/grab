#!/usr/bin/env bash
# Install the Grab helper for the current user (no sudo).
#
#   ./install.sh            Chrome
#   ./install.sh --brave    Brave      (also --chromium, --all)
#
# Copies host/grab_host.py to ~/.local/share/grab/ and registers it with the
# browser as native messaging host "local.grab", allowed for the Grab
# extension only. Re-running is safe; a changed registration file is backed
# up before it is replaced.
set -euo pipefail

HOST_NAME=local.grab
EXT_ID=jhjfefgonnnilmhedbifpgogjdeceebj   # fixed by the "key" in extension/manifest.json
SRC_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEST_DIR="$HOME/.local/share/grab"
HOST_PATH="$DEST_DIR/grab_host.py"

declare -A BROWSER_DIRS=(
  [chrome]="$HOME/.config/google-chrome/NativeMessagingHosts"
  [brave]="$HOME/.config/BraveSoftware/Brave-Browser/NativeMessagingHosts"
  [chromium]="$HOME/.config/chromium/NativeMessagingHosts"
)

browsers=()
for arg in "$@"; do
  case "$arg" in
    --chrome) browsers+=(chrome) ;;
    --brave) browsers+=(brave) ;;
    --chromium) browsers+=(chromium) ;;
    --all) browsers=(chrome brave chromium) ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done
[[ ${#browsers[@]} -eq 0 ]] && browsers=(chrome)

if [[ $EUID -eq 0 ]]; then
  echo "Run this as your normal user, not with sudo." >&2
  exit 1
fi

command -v python3 >/dev/null || { echo "python3 not found" >&2; exit 1; }

mkdir -p "$DEST_DIR"
install -m 755 "$SRC_DIR/host/grab_host.py" "$HOST_PATH"
echo "helper    -> $HOST_PATH"

manifest=$(cat <<EOF
{
  "name": "$HOST_NAME",
  "description": "Grab download helper",
  "path": "$HOST_PATH",
  "type": "stdio",
  "allowed_origins": ["chrome-extension://$EXT_ID/"]
}
EOF
)

for b in "${browsers[@]}"; do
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

missing=()
command -v yt-dlp >/dev/null || missing+=(yt-dlp)
command -v aria2c >/dev/null || missing+=(aria2)
command -v ffmpeg >/dev/null || missing+=(ffmpeg)
echo
if [[ ${#missing[@]} -gt 0 ]]; then
  echo "Still needed (run in your own terminal):  sudo pacman -S ${missing[*]}"
else
  echo "yt-dlp, aria2 and ffmpeg are installed."
fi
cat <<EOF

Next: open chrome://extensions, turn on Developer mode, click "Load unpacked"
and pick:  $SRC_DIR/extension
The extension ID should read $EXT_ID. Reload any tabs that were already open.
EOF
