#!/usr/bin/env bash
# Install the Grab helper on Linux for the current user (no sudo).
#
#   ./install.sh            Google Chrome
#   ./install.sh --brave    Brave      (also --chromium, --edge, --all)
#
# Copies host/ to ~/.local/share/grab/ and registers the helper with the
# browser as native messaging host "local.grab", allowed for the Grab
# extension only. Re-running is safe and updates the helper; a changed
# registration file is backed up before it is replaced. See INSTALL.md.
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
  [edge]="$HOME/.config/microsoft-edge/NativeMessagingHosts"
)

browsers=()
for arg in "$@"; do
  case "$arg" in
    --chrome) browsers+=(chrome) ;;
    --brave) browsers+=(brave) ;;
    --chromium) browsers+=(chromium) ;;
    --edge) browsers+=(edge) ;;
    --all) browsers=(chrome brave chromium edge) ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done
[[ ${#browsers[@]} -eq 0 ]] && browsers=(chrome)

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
if command -v flatpak >/dev/null && flatpak list --app 2>/dev/null | grep -qE 'com\.google\.Chrome|com\.brave\.Browser|org\.chromium\.Chromium|com\.microsoft\.Edge'; then
  echo "Note: a Flatpak browser is installed. Flatpak browsers can't run the helper;"
  echo "      use the browser's normal .deb/.rpm/package version with Grab."
fi

mkdir -p "$DEST_DIR"
install -m 755 "$SRC_DIR/host/grab_host.py" "$HOST_PATH"
install -m 644 "$SRC_DIR/host/selftest.py" "$DEST_DIR/selftest.py"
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

# ---------- tools ----------

has() { command -v "$1" >/dev/null || [[ -x "$HOME/.local/bin/$1" ]] || [[ -x "$HOME/.deno/bin/$1" ]]; }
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
    # distro yt-dlp packages are often too old for YouTube; use the official build
    want yt-dlp && echo "  mkdir -p ~/.local/bin && curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp -o ~/.local/bin/yt-dlp && chmod a+rx ~/.local/bin/yt-dlp"
    want deno && echo "  curl -fsSL https://deno.land/install.sh | sh        (needed for YouTube)"
  fi
  echo "Then run ./install.sh again to check."
fi

echo
python3 "$DEST_DIR/selftest.py" "$HOST_PATH" || true

cat <<EOF

Next: open chrome://extensions, turn on Developer mode, click "Load unpacked"
and pick:  $SRC_DIR/extension
Keep that folder where it is; Chrome loads the extension from there.
The extension ID should read $EXT_ID. Reload any tabs that were already open.
EOF
