#!/usr/bin/env python3
"""Write latest.json next to the release files (used by the console's updater).

    python tools/make_manifest.py out/     -> out/latest.json

The console reads it from github.com/<repo>/releases/latest/download/latest.json,
which is served by GitHub's download servers (no per-IP API limit).
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
from screenbridge.updater import REPO  # noqa: E402


def main(argv=None) -> int:
    out = Path((argv or sys.argv[1:] or ["dist"])[0])
    version = (ROOT / "VERSION").read_text().strip()
    name = f"ScreenBridge-{version}-console.zip"
    z = out / name
    if not z.is_file():
        print(f"{z} not found")
        return 1
    data = z.read_bytes()
    manifest = {
        "version": version,
        "page": f"https://github.com/{REPO}/releases/tag/v{version}",
        "console": {"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                    "url": f"https://github.com/{REPO}/releases/download/v{version}/{name}"},
    }
    # the same package with the WebRTC library: consoles that have it keep it on update
    zw = out / f"ScreenBridge-{version}-console-webrtc.zip"
    if zw.is_file():
        dw = zw.read_bytes()
        manifest["console_webrtc"] = {"name": zw.name, "size": len(dw), "sha256": hashlib.sha256(dw).hexdigest(),
                                      "url": f"https://github.com/{REPO}/releases/download/v{version}/{zw.name}"}
    (out / "latest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
