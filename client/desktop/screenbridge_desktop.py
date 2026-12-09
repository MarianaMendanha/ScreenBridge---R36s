#!/usr/bin/env python3
"""ScreenBridge for PC (Windows / macOS / Linux) — no dependencies besides Python 3.9+.

What it does:
  1. Serves the ScreenBridge player UI on http://127.0.0.1:<port>/
  2. Finds consoles on the LAN (UDP broadcast, /api/discover)
  3. Opens the UI in a chromeless Edge/Chrome "app" window (falls back to the
     default browser). Video goes straight from the console to that window;
     this launcher is not in the video path, so it adds zero latency.
  4. Optional bridge ("Abrir no iPad/celular por este PC"): relays a port of this
     PC to the console, for networks where the router keeps Wi-Fi devices from
     reaching each other (client/AP isolation) but lets them reach a PC.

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
VERSION = "0.2.13"


def find_web_root() -> Path:
    for p in WEB_CANDIDATES:
        if (p / "index.html").is_file():
            return p
    sys.exit("web client not found (expected client/web next to this file)")


def local_ips() -> list[str]:
    """This PC's IPv4 addresses on the local network."""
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
    return sorted(ip for ip in ips if not ip.startswith(("127.", "169.254.")))


def local_broadcasts() -> list[str]:
    """Broadcast addresses to try: global + each local /24 (works on Windows)."""
    addrs = {"255.255.255.255"}
    for ip in local_ips():
        addrs.add(".".join(ip.split(".")[:3] + ["255"]))
    return sorted(addrs)


class Bridge:
    """Plain TCP relay: <this PC>:port  <->  console:8090. Page, WebSocket video
    and input all pass through unchanged (the page uses its own address)."""

    def __init__(self):
        self.sock = None
        self.target = None
        self.port = 0
        self.lock = threading.Lock()

    def start(self, target: str, port: int = 47802) -> int:
        host, _, p = target.rpartition(":") if ":" in target else (target, "", "8090")
        dest = (host or target, int(p or 8090))
        with self.lock:
            self.target = dest
            if self.sock is not None:
                return self.port
            for cand in range(port, port + 20):
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    s.bind(("0.0.0.0", cand))
                except OSError:
                    s.close()
                    continue
                s.listen(16)
                self.sock, self.port = s, cand
                threading.Thread(target=self._accept, args=(s,), daemon=True).start()
                return cand
        raise OSError("no free port for the bridge")

    def stop(self) -> None:
        with self.lock:
            if self.sock is not None:
                try:
                    self.sock.close()
                except OSError:
                    pass
            self.sock, self.port = None, 0

    def _accept(self, s) -> None:
        while True:
            try:
                c, _addr = s.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c) -> None:
        try:
            u = socket.create_connection(self.target, timeout=5)
        except OSError:
            c.close()
            return
        u.settimeout(None)
        for x in (c, u):
            try:
                x.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

        def pipe(a, b):
            try:
                while True:
                    d = a.recv(65536)
                    if not d:
                        break
                    b.sendall(d)
            except OSError:
                pass
            for x in (a, b):
                try:
                    x.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                x.close()
        threading.Thread(target=pipe, args=(u, c), daemon=True).start()
        pipe(c, u)

    def status(self) -> dict:
        on = self.sock is not None
        return {"on": on, "port": self.port, "target": f"{self.target[0]}:{self.target[1]}" if self.target else None,
                "urls": [f"http://{ip}:{self.port}/" for ip in local_ips()] if on else []}


BRIDGE = Bridge()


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
        ".json": "application/manifest+json", ".pdf": "application/pdf", ".glsl": "text/plain; charset=utf-8",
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
        if path == "/api/share":
            return self._json(BRIDGE.status())
        return super().do_GET()

    def do_POST(self):
        if self.path.split("?", 1)[0] != "/api/share":
            return self._json({"error": "not found"}, 404)
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except ValueError:
            body = {}
        if body.get("on") is False:
            BRIDGE.stop()
            return self._json(BRIDGE.status())
        target = str(body.get("host") or "").strip()
        if not target:
            return self._json({"error": "host missing"}, 400)
        try:
            BRIDGE.start(target)
        except OSError as e:
            return self._json({"error": str(e)}, 500)
        return self._json(BRIDGE.status())


class LauncherServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, web_root: Path):
        self.web_root = web_root
        super().__init__(addr, Handler)


def find_app_browser() -> list[str] | None:
    """Chrome when installed, else Edge (always present on Windows 10/11), for a chromeless window."""
    cands = []
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if base:
                cands.append(Path(base) / "Google/Chrome/Application/chrome.exe")
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if base:
                cands.append(Path(base) / "Microsoft/Edge/Application/msedge.exe")
    elif sys.platform == "darwin":
        cands += [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                  Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
    for name in ("google-chrome", "chromium", "chromium-browser", "msedge", "microsoft-edge"):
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
        # --disable-extensions: the app window needs none, and a broken extension installed
        # in Edge (e.g. McAfee WebAdvisor without its icon file) popped up an error dialog
        args = exe + [f"--app={url}", "--window-size=1100,820", f"--user-data-dir={profile}",
                      "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                      "--disable-features=Translate", "--autoplay-policy=no-user-gesture-required"]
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
