#!/usr/bin/env python3
"""Build the downloadable packages in dist/.

  ScreenBridge-<ver>-console.zip   copy its contents into the console's "ports" folder:
                                     ScreenBridge.sh        menu entry (installs on first run)
                                     ScreenBridge/          the package
  ScreenBridge-<ver>-console-webrtc.zip   the same plus the WebRTC library
                                     (vendor/linux-aarch64/libdatachannel.so.0.24): frames
                                     over WebRTC when the viewer can, WebSocket otherwise
  ScreenBridge-<ver>-pc.zip        Windows / macOS / Linux launcher (needs Python 3)
                                     ScreenBridge.bat, screenbridge-desktop.sh,
                                     screenbridge_desktop.py, web/

The Windows .exe is built separately (tools/build_windows.bat or the GitHub workflow)
because PyInstaller cannot cross-compile.
"""
from __future__ import annotations

import stat
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
CONSOLE_ITEMS = ["server", "client", "config", "scripts", "docs", "tests",
                 "README.md", "GUIA.md", "GUIA.pdf", "LICENSE", "VERSION"]
SKIP_DIRS = {"__pycache__", ".pytest_cache"}
SKIP_FILES = {".DS_Store", "screenbridge.conf"}  # never ship a personal config
SKIP_SUFFIX = {".pyc", ".bak"}
WEBRTC_FILES = {"libdatachannel.so.0.24", "LICENSE-libdatachannel.txt"}  # only in the -webrtc package
EXEC_SUFFIX = {".sh", ".py"}


def files_under(path: Path):
    if path.is_file():
        yield path
        return
    for p in sorted(path.rglob("*")):
        if p.is_dir() or any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.name in SKIP_FILES or p.suffix in SKIP_SUFFIX:
            continue
        yield p


def add(zf: zipfile.ZipFile, src: Path, arcname: str) -> None:
    info = zipfile.ZipInfo.from_file(src, arcname)
    mode = 0o755 if src.suffix in EXEC_SUFFIX or src.name.startswith(("libturbojpeg.so", "libdatachannel.so")) else 0o644
    info.external_attr = (stat.S_IFREG | mode) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    zf.writestr(info, src.read_bytes())


def build_console(version: str, webrtc: bool = False) -> Path:
    out = DIST / f"ScreenBridge-{version}-console{'-webrtc' if webrtc else ''}.zip"
    if webrtc and not (ROOT / "server/screenbridge/vendor/linux-aarch64/libdatachannel.so.0.24").is_file():
        raise SystemExit("libdatachannel.so.0.24 missing: run tools/build_libdatachannel.sh")
    with zipfile.ZipFile(out, "w") as zf:
        add(zf, ROOT / "scripts" / "ScreenBridge.sh", "ScreenBridge.sh")
        for item in CONSOLE_ITEMS:
            src = ROOT / item
            if not src.exists():
                print(f"  (missing, skipped) {item}")
                continue
            for f in files_under(src):
                if f.name in WEBRTC_FILES and not webrtc:
                    continue
                add(zf, f, "ScreenBridge/" + f.relative_to(ROOT).as_posix())
    return out


def build_console_webrtc(version: str) -> Path:
    return build_console(version, webrtc=True)


def build_pc(version: str) -> Path:
    out = DIST / f"ScreenBridge-{version}-pc.zip"
    base = "ScreenBridge-PC/"
    desk = ROOT / "client" / "desktop"
    with zipfile.ZipFile(out, "w") as zf:
        for name in ("ScreenBridge.bat", "screenbridge-desktop.sh", "screenbridge_desktop.py"):
            add(zf, desk / name, base + name)
        for f in files_under(ROOT / "client" / "web"):
            add(zf, f, base + "web/" + f.relative_to(ROOT / "client" / "web").as_posix())
        for name in ("GUIA.pdf", "LICENSE"):
            if (ROOT / name).exists():
                add(zf, ROOT / name, base + name)
    return out


def main() -> int:
    version = (ROOT / "VERSION").read_text().strip()
    DIST.mkdir(exist_ok=True)
    for build in (build_console, build_console_webrtc, build_pc):
        out = build(version)
        with zipfile.ZipFile(out) as zf:
            n = len(zf.namelist())
        print(f"{out.relative_to(ROOT)}  {out.stat().st_size // 1024} KB, {n} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
