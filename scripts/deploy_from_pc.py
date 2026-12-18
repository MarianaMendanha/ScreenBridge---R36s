#!/usr/bin/env python3
"""Install/update ScreenBridge on the console from your PC (Windows/macOS/Linux).

Uses the OpenSSH client that ships with Windows 10/11 (`ssh`). Enable SSH on
the console first: archr-launcher > Settings > Network > SSH.
Default Arch-R login: root / archr (change it!). You will be asked for the
password twice (upload, then install) unless you set up an SSH key.

Usage:  python scripts/deploy_from_pc.py 192.168.1.50 [--user root] [--service]
"""

from __future__ import annotations

import argparse
import io
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INCLUDE = ["server", "client", "config", "scripts", "docs", "tests", "README.md", "GUIA.md", "LICENSE", "VERSION"]
STAGING = "/tmp/screenbridge-upload"


def _skip(ti: tarfile.TarInfo):
    """No caches, and from config/ only the shipped defaults: a friends.json or cloud.json made
    while testing on this PC must never land on a console."""
    if "__pycache__" in ti.name:
        return None
    if ti.name.startswith("config/") and not ti.name.endswith(".default"):
        return None
    return ti


def build_tar() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in INCLUDE:
            p = ROOT / name
            if p.exists():
                tar.add(p, arcname=name, filter=_skip)
    return buf.getvalue()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("host")
    ap.add_argument("--user", default="root")
    ap.add_argument("--service", action="store_true", help="also enable autostart at boot")
    args = ap.parse_args()
    if not shutil.which("ssh"):
        print("OpenSSH client not found. Windows: Settings > Apps > Optional features > OpenSSH Client.")
        return 1
    target = f"{args.user}@{args.host}"
    data = build_tar()
    print(f"Uploading {len(data) // 1024} KB to {target} ...")
    up = subprocess.run(["ssh", target, f"rm -rf {STAGING} && mkdir -p {STAGING} && tar xzf - -C {STAGING}"], input=data)
    if up.returncode:
        print("upload failed")
        return up.returncode
    flags = "--deps --menu " + ("--service" if args.service else "--no-service")
    print("Installing ...")
    inst = subprocess.run(["ssh", "-t", target, f"bash {STAGING}/scripts/install.sh --yes {flags}; rm -rf {STAGING}"])
    if inst.returncode == 0:
        print("\nDone. On the console open Ports (or Tools) > ScreenBridge.")
        print(f"Then open http://{args.host}:8090/ (iPad) or run client/desktop/ScreenBridge.bat (PC).")
    return inst.returncode


if __name__ == "__main__":
    sys.exit(main())
