#!/usr/bin/env python3
"""Build the one-file PC launcher with PyInstaller (run on the target OS).

    pip install pyinstaller
    python tools/build_exe.py        -> dist/ScreenBridge.exe (Windows) or dist/ScreenBridge (macOS/Linux)

The launcher only serves the web UI locally and finds consoles on the LAN; it needs
no other dependency.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    try:
        import PyInstaller.__main__ as pyi
    except ImportError:
        print("PyInstaller not installed: pip install pyinstaller")
        return 1
    web = ROOT / "client" / "web"
    icon = web / "icons" / "screenbridge.ico"
    args = [
        str(ROOT / "client" / "desktop" / "screenbridge_desktop.py"),
        "--onefile", "--name", "ScreenBridge", "--clean", "--noconfirm",
        "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"), "--specpath", str(ROOT / "build"),
        "--add-data", f"{web}{os.pathsep}web",
    ]
    if icon.exists():
        args += ["--icon", str(icon)]
    pyi.run(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
