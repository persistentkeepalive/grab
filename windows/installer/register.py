"""Register or remove Grab's helper with the browsers (Grab-Setup.exe runs this).

    python register.py install   <install folder>
    python register.py uninstall <install folder>

Does what windows/install.ps1 steps 2-3 do for a script install: writes the
two native messaging manifests next to grab_host.bat and points each
browser's HKCU key at the right one. Your user only; no admin.
"""
import json
import sys
import winreg
from pathlib import Path

HOST_NAME = "local.grab"
EXT_ID = "jhjfefgonnnilmhedbifpgogjdeceebj"  # fixed by the "key" in extension\manifest.json
GECKO_ID = "grab@local.grab"                 # firefox\make_firefox.py

# Opera and Vivaldi read Chrome's key; registering a browser that isn't
# installed is harmless, nothing reads the key
CHROMIUM_KEYS = [
    r"Software\Google\Chrome\NativeMessagingHosts",
    r"Software\Microsoft\Edge\NativeMessagingHosts",
    r"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts",
    r"Software\Chromium\NativeMessagingHosts",
]
FIREFOX_KEY = r"Software\Mozilla\NativeMessagingHosts"


def manifests(app):
    return app / f"{HOST_NAME}.json", app / f"{HOST_NAME}.firefox.json"


def install(app):
    bat = app / "grab_host.bat"
    chromium, firefox = manifests(app)
    base = {"name": HOST_NAME, "description": "Grab download helper", "path": str(bat), "type": "stdio"}
    # no BOM: Chrome's JSON reader doesn't want one
    chromium.write_text(json.dumps({**base, "allowed_origins": [f"chrome-extension://{EXT_ID}/"]}, indent=2), encoding="utf-8")
    firefox.write_text(json.dumps({**base, "allowed_extensions": [GECKO_ID]}, indent=2), encoding="utf-8")
    for parent, manifest in [(k, chromium) for k in CHROMIUM_KEYS] + [(FIREFOX_KEY, firefox)]:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{parent}\{HOST_NAME}") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest))
        print(rf"HKCU\{parent}\{HOST_NAME} -> {manifest}")


def uninstall(app):
    ours = {str(p).lower() for p in manifests(app)}
    for parent in CHROMIUM_KEYS + [FIREFOX_KEY]:
        path = rf"{parent}\{HOST_NAME}"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                value = str(winreg.QueryValueEx(key, "")[0]).lower()
        except OSError:
            continue
        # leave a registration that now points at some other Grab install
        if value in ours:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
            print(rf"removed HKCU\{path}")
    for p in manifests(app):
        p.unlink(missing_ok=True)


def main():
    # a user folder with non-ASCII letters mustn't crash the printing
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if len(sys.argv) != 3 or sys.argv[1] not in ("install", "uninstall"):
        print(__doc__.strip())
        return 2
    app = Path(sys.argv[2]).resolve()
    install(app) if sys.argv[1] == "install" else uninstall(app)
    return 0


if __name__ == "__main__":
    sys.exit(main())
