#!/usr/bin/env python3
"""ScreenBridge for PC (Windows / macOS / Linux) — no dependencies besides Python 3.9+.

What it does:
  1. Serves the ScreenBridge player UI on http://127.0.0.1:<port>/
  2. Finds consoles on the LAN (UDP broadcast, /api/discover)
  3. Opens the UI in a chromeless Edge/Chrome "app" window (falls back to the
     default browser). Video goes straight from the console to that window;
     this launcher is not in the video path, so it adds zero latency.

Usage:  python screenbridge_desktop.py [--host 192.168.1.50:8090] [--port 47801] [--no-window]
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlencode

DISCOVERY_REQUEST = b"SCREENBRIDGE_DISCOVER_V1"
DISCOVERY_PORT = 47800
HERE = Path(__file__).resolve().parent
WEB_CANDIDATES = [HERE / "web", HERE.parent / "web"]
if getattr(sys, "_MEIPASS", None):  # PyInstaller build (web/ is in _internal/)
    WEB_CANDIDATES.insert(0, Path(sys._MEIPASS) / "web")
VERSION = "0.2.3"


def find_web_root() -> Path:
    for p in WEB_CANDIDATES:
        if (p / "index.html").is_file():
            return p
    sys.exit("web client not found (expected client/web next to this file)")


def local_broadcasts() -> list[str]:
    """Broadcast addresses to try: global + each local /24 (works on Windows)."""
    addrs = {"255.255.255.255"}
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    for ip in ips:
        if not ip.startswith("127."):
            addrs.add(".".join(ip.split(".")[:3] + ["255"]))
    return sorted(addrs)


def discover(timeout: float = 1.2) -> list[dict]:
    found: dict[str, dict] = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.settimeout(0.2)
    try:
        for b in local_broadcasts():
            try:
                s.sendto(DISCOVERY_REQUEST, (b, DISCOVERY_PORT))
            except OSError:
                pass
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                data, addr = s.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                d = json.loads(data)
            except ValueError:
                continue
            if d.get("service") == "screenbridge":
                d["ip"] = addr[0]
                # one entry per console even if it answers on several interfaces
                found.setdefault(f"{d.get('hostname') or addr[0]}:{d.get('port')}", d)
    finally:
        s.close()
    return list(found.values())


class Handler(http.server.SimpleHTTPRequestHandler):
    server_version = "ScreenBridgeDesktop/" + VERSION
    # Fixed types: on Windows Python takes them from the registry, where .js/.svg
    # are often wrong or missing, and the browser then rejected the app icon
    # (logo.svg) and the page's scripts.
    extensions_map = {
        "": "application/octet-stream", ".html": "text/html; charset=utf-8", ".js": "text/javascript",
        ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
        ".json": "application/manifest+json", ".pdf": "application/pdf",
    }

    def __init__(self, request, client_address, server):
        super().__init__(request, client_address, server, directory=str(server.web_root))

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/launcher":
            return self._json({"role": "launcher", "version": VERSION})
        if path == "/api/discover":
            return self._json(discover())
        return super().do_GET()


class LauncherServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, web_root: Path):
        self.web_root = web_root
        super().__init__(addr, Handler)


def find_app_browser() -> list[str] | None:
    """Edge (always present on Windows 10/11) or Chrome, for a chromeless window."""
    cands = []
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if base:
                cands += [Path(base) / "Microsoft/Edge/Application/msedge.exe",
                          Path(base) / "Google/Chrome/Application/chrome.exe"]
    elif sys.platform == "darwin":
        cands += [Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                  Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")]
    for name in ("msedge", "microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
        p = shutil.which(name)
        if p:
            cands.append(Path(p))
    for c in cands:
        if c.exists():
            return [str(c)]
    return None


def open_window(url: str) -> subprocess.Popen | None:
    exe = find_app_browser()
    if exe:
        profile = Path.home() / ".screenbridge" / "browser-profile"
        profile.mkdir(parents=True, exist_ok=True)
        args = exe + [f"--app={url}", "--window-size=1100,820", f"--user-data-dir={profile}",
                      "--no-first-run", "--disable-features=Translate", "--autoplay-policy=no-user-gesture-required"]
        try:  # the browser's own log lines (e.g. about icons) stay out of this window
            return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
    webbrowser.open(url)
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="ScreenBridge desktop launcher")
    ap.add_argument("--host", help="console address, e.g. 192.168.1.50:8090 (default: auto-discover)")
    ap.add_argument("--token", help="access token if the console requires one")
    ap.add_argument("--port", type=int, default=47801, help="local UI port")
    ap.add_argument("--no-window", action="store_true", help="only print the URL")
    ap.add_argument("--discover", action="store_true", help="list consoles on the network and exit")
    args = ap.parse_args(argv)

    if args.discover:
        devs = discover()
        for d in devs:
            print(f"{d.get('name')}\t{d['ip']}:{d.get('port')}\tv{d.get('version')}\t{d.get('hostname')}")
        if not devs:
            print("no console found (is the server running on the R36S and on the same network?)")
        return 0

    web = find_web_root()
    srv = None
    for port in [args.port] + list(range(args.port + 1, args.port + 20)):
        try:
            srv = LauncherServer(("127.0.0.1", port), web)
            break
        except OSError:
            continue
    if srv is None:
        print("could not bind a local port")
        return 1
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    q = {k: v for k, v in (("host", args.host), ("token", args.token)) if v}
    url = f"http://127.0.0.1:{port}/" + (("?" + urlencode(q)) if q else "")
    print(f"ScreenBridge desktop {VERSION}: {url}")
    print("Close this window (or press Ctrl+C) to quit.")
    proc = None if args.no_window else open_window(url)
    try:
        if proc is not None:
            proc.wait()  # quit when the app window is closed
            time.sleep(0.3)
        else:
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        pass
    srv.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
