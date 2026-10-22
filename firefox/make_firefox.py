#!/usr/bin/env python3
"""Make the Firefox copy of the extension.

    python make_firefox.py <extension folder> <output folder>

Firefox and Chromium want slightly different manifests: Chromium warns about
Firefox's keys, and Firefox has no service worker. extension/manifest.json is
the Chromium one; this copies the folder and writes Firefox's manifest.json.
The installers run it; the result is what Firefox loads.
"""
import json
import shutil
import sys
from pathlib import Path

GECKO_ID = "grab@local.grab"  # the helper's Firefox registration allows this ID


def main():
    if len(sys.argv) != 3:
        print(__doc__.strip())
        return 2
    src, dest = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest)

    manifest.pop("key", None)  # Chromium's fixed ID; Firefox uses GECKO_ID
    manifest["background"] = {"scripts": [manifest["background"]["service_worker"]]}
    # Chromium-only; Firefox warns about it (its extension URLs are per-install anyway)
    for res in manifest.get("web_accessible_resources", []):
        res.pop("use_dynamic_url", None)
    manifest["browser_specific_settings"] = {
        "gecko": {
            "id": GECKO_ID,
            "strict_min_version": "128.0",
            "data_collection_permissions": {"required": ["none"]},
        }
    }
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Firefox extension -> {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
