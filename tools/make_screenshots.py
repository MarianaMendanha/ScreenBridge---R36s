#!/usr/bin/env python3
"""Regenerate the screenshots used by GUIA.md / GUIA.pdf (docs/img/).

Needs: Google Chrome, Pillow, and `pip install websocket-client` (dev only).
Starts its own ScreenBridge server (synthetic image) and desktop launcher on free
ports, drives headless Chrome over the DevTools protocol, and masks host names /
IPs so no personal data ends up in the images.

    python3 tools/make_screenshots.py            # all screenshots
    python3 tools/make_screenshots.py --themes   # also docs/img/temas.png (all 10 themes)
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "img"
CHROME_CANDIDATES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "google-chrome", "chromium",
                     "chromium-browser", r"C:\Program Files\Google\Chrome\Application\chrome.exe"]
ACCENTS = ["grafite", "rubi", "ametista", "safira", "esmeralda"]

MASK = r"""(() => {
  const fix = s => s.replace(/[A-Za-z0-9-]+\.local\b/g, 'r36s').replace(/\b(?:192\.168|10|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d+){2,3}\b/g, '192.168.1.50')
                    .replace(/(localhost|127\.0\.0\.1):\d+/g, '192.168.1.50:8090').replace(/:(?!8090)\d{4,5}\b/g, ':8090')
                    .replace(/ · synthetic/g, '').replace(/Computador \(desenvolvimento\)/g, 'Arch R')
                    .replace(/\/(?:Users|home)\/[^ ]*\/config/g, '/storage/screenbridge/config');
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let n; while ((n = w.nextNode())) { const v = fix(n.nodeValue); if (v !== n.nodeValue) n.nodeValue = v; }
  document.querySelectorAll('input,textarea').forEach(e => { e.value = fix(e.value); });
  return true; })()"""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_http(url: str, timeout=15.0) -> None:
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError(f"timeout waiting for {url}")


class Chrome:
    def __init__(self):
        import websocket  # websocket-client
        exe = next((c for c in CHROME_CANDIDATES if os.path.exists(c) or shutil.which(c)), None)
        if not exe:
            sys.exit("Chrome not found")
        self.port = free_port()
        self.profile = tempfile.mkdtemp(prefix="sb-chrome-")
        self.proc = subprocess.Popen([exe, "--headless=new", f"--remote-debugging-port={self.port}",
                                      f"--user-data-dir={self.profile}", "--no-first-run", "--hide-scrollbars",
                                      "--force-device-scale-factor=1", "about:blank"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/list"))
                page = [t for t in pages if t["type"] == "page"][0]
                break
            except Exception:
                time.sleep(0.2)
        self.ws = websocket.create_connection(page["webSocketDebuggerUrl"], max_size=None)
        self.mid = 0
        self.cdp("Page.enable")
        self.cdp("Runtime.enable")

    def cdp(self, method, **params):
        self.mid += 1
        self.ws.send(json.dumps({"id": self.mid, "method": method, "params": params}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("id") == self.mid:
                if "error" in m:
                    raise RuntimeError(m["error"])
                return m.get("result", {})

    def js(self, expr):
        r = self.cdp("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        return r.get("result", {}).get("value")

    def view(self, w, h, mobile=False):
        self.cdp("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=mobile)
        self.cdp("Emulation.setTouchEmulationEnabled", enabled=mobile, maxTouchPoints=5 if mobile else 1)

    def go(self, url, wait=2.5):
        self.cdp("Page.navigate", url=url)
        time.sleep(wait)

    def shot(self, path: Path):
        self.js(MASK)
        time.sleep(0.3)
        path.write_bytes(base64.b64decode(self.cdp("Page.captureScreenshot", format="png")["data"]))
        print("saved", path.name)

    def close(self):
        self.ws.close()
        self.proc.terminate()
        shutil.rmtree(self.profile, ignore_errors=True)


def prefs_js(**kv) -> str:
    sets = "".join(f"localStorage.setItem('sb.{k}', {json.dumps(json.dumps(v))});" for k, v in kv.items())
    return f"localStorage.clear();{sets}true"


CONSOLE_SHOTS = [  # (file, screen, selected row, theme)
    ("console-menu", "main", 0, "ametista:dark"),
    ("console-menu-stylus", "main", 2, "ametista:dark"),
    ("console-menu-tema", "main", 6, "safira:light"),
    ("console-update", "update", 0, "ametista:dark"),
    ("console-stylus-detectar", "learn", 0, "ametista:dark"),
    ("console-conexao", "conn", 0, "ametista:dark"),
    ("console-qr", "qr", 0, "ametista:dark"),
    ("console-diag", "diag", 0, "ametista:dark"),
]


# The screenshot server runs on the dev machine (no /sys): show the connection
# options as a console on Wi-Fi would, like the console menu's --demo does.
DEMO_SERVER = """
import runpy
from screenbridge.console_ui.__main__ import CONN_DEMO
from screenbridge.net import links, manager
manager.ConnectionManager.status = lambda self: dict(CONN_DEMO, saved_mode="wifi", links=[])
links.kind_of_ip = lambda ip, *a, **k: "wifi"
runpy.run_module("screenbridge", run_name="__main__", alter_sys=True)
"""


def console_shots(env) -> None:
    """The on-console menu, rendered by its own drawing code (demo status)."""
    for name, screen, sel, theme in CONSOLE_SHOTS:
        subprocess.run([sys.executable, "-m", "screenbridge.console_ui", "--demo", "--theme", theme,
                        "--screen", screen, "--select", str(sel), "--screenshot", str(OUT / f"{name}.png")],
                       cwd=ROOT / "server", env=env, check=True)
        print("saved", f"{name}.png")


def cover_shots() -> None:
    """The Ports cover in four themes, side by side (docs/img/capa-ports.png)."""
    sys.path.insert(0, str(ROOT / "server"))
    import io
    from PIL import Image
    from screenbridge import cover
    themes = [("ametista", "dark"), ("rubi", "dark"), ("safira", "light"), ("esmeralda", "light")]
    tiles = [Image.open(io.BytesIO(cover.png_bytes(cover.render({"theme": t, "appearance": a})))) for t, a in themes]
    sheet = Image.new("RGB", (4 * cover.W + 5 * 12, cover.H + 24), (128, 128, 128))
    for i, t in enumerate(tiles):
        sheet.paste(t, (12 + i * (cover.W + 12), 12))
    sheet.save(OUT / "capa-ports.png")
    print("saved docs/img/capa-ports.png")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--themes", action="store_true", help="also build the 10-theme gallery")
    ap.add_argument("--only-themes", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    sport, dport = free_port(), free_port()
    env = dict(os.environ, PYTHONPATH=str(ROOT / "server"))
    if not args.only_themes:
        console_shots(env)
        cover_shots()
    conf = tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False)
    conf.write("[server]\nname = R36S\n")
    conf.close()
    procs = [subprocess.Popen([sys.executable, "-c", DEMO_SERVER, "--port", str(sport), "--capture", "synthetic",
                               "--config", conf.name], cwd=ROOT / "server", env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
    S = f"http://127.0.0.1:{sport}/"
    chrome = None
    try:
        wait_http(S + "api/info")
        chrome = Chrome()
        c = chrome
        play = "(() => { const b=document.getElementById('btn-play'); if (b.textContent.includes('Iniciar')) b.click(); })()"

        if args.themes or args.only_themes:
            from PIL import Image
            tiles = []
            for theme in ("dark", "light"):
                for acc in ACCENTS:
                    c.view(640, 400)
                    c.go(S, 0.6)
                    c.js(prefs_js(appearance=theme, accent=acc, autoplay=False))
                    c.go(S, 1.8)
                    tmp = Path(tempfile.mktemp(suffix=".png"))
                    c.shot(tmp)
                    tiles.append(Image.open(tmp).convert("RGB"))
                    tmp.unlink()
            sheet = Image.new("RGB", (5 * 640 + 6 * 16, 2 * 400 + 3 * 16), (128, 128, 128))
            for i, t in enumerate(tiles):
                sheet.paste(t, (16 + (i % 5) * 656, 16 + (i // 5) * 416))
            sheet = sheet.resize((sheet.width // 2, sheet.height // 2), Image.LANCZOS)
            sheet.save(OUT / "temas.png")
            print("saved docs/img/temas.png")
            if args.only_themes:
                return 0

        procs.append(subprocess.Popen([sys.executable, str(ROOT / "client" / "desktop" / "screenbridge_desktop.py"),
                                       "--no-window", "--port", str(dport)], env=env,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        D = f"http://127.0.0.1:{dport}/"
        wait_http(D + "api/launcher")

        # PC: wallpaper screen (not playing), default theme
        c.view(1280, 760)
        c.go(S, 0.5); c.js(prefs_js(autoplay=False)); c.go(S)
        c.shot(OUT / "pc-inicio.png")
        # PC: streaming
        c.js(prefs_js()); c.go(S); c.js(play); time.sleep(2)
        c.shot(OUT / "pc-browser.png")
        c.js("document.getElementById('panel').classList.remove('hidden')"); time.sleep(0.5)
        c.shot(OUT / "pc-settings-aparencia.png")
        c.js("document.getElementById('in-fit').scrollIntoView({block:'start'}); document.getElementById('panel-body').scrollTop -= 70"); time.sleep(0.3)
        c.shot(OUT / "pc-settings-tela.png")
        c.js("document.getElementById('sec-console').scrollIntoView({block:'start'}); document.getElementById('panel-body').scrollTop -= 60"); time.sleep(0.3)
        c.shot(OUT / "pc-settings-console.png")
        c.js("document.getElementById('cfg-advanced').click()"); time.sleep(0.3)
        c.js("document.getElementById('cfg-raw-box').scrollIntoView({block:'start'}); document.getElementById('panel-body').scrollTop -= 90"); time.sleep(0.3)
        c.shot(OUT / "pc-settings-avancado.png")
        # PC: fullscreen (immersive) with the control strip
        c.go(S); c.js(play); time.sleep(1.5)
        c.js("document.body.classList.add('immersive','show-mini'); window.dispatchEvent(new Event('resize'))"); time.sleep(1)
        c.js("document.body.classList.add('show-mini')")
        c.shot(OUT / "pc-tela-cheia.png")
        # PC app (launcher) finding the console
        c.go(D, 0.5); c.js(prefs_js()); c.go(D, 4.0)
        c.js("document.getElementById('panel').classList.remove('hidden'); document.getElementById('panel-body').scrollTop = 0"); time.sleep(0.5)
        c.shot(OUT / "pc-app.png")
        # iPad landscape: wallpaper (light theme), fullscreen game, controls
        c.view(1180, 820, mobile=True)
        c.go(S, 0.5); c.js(prefs_js(appearance="light", accent="safira", autoplay=False)); c.go(S)
        c.shot(OUT / "ipad-inicio.png")
        c.js(prefs_js()); c.go(S); c.js(play); time.sleep(1.5)
        c.js("document.body.classList.add('immersive','show-mini'); window.dispatchEvent(new Event('resize'))"); time.sleep(1)
        c.shot(OUT / "ipad.png")
        c.js("document.body.classList.remove('immersive'); window.dispatchEvent(new Event('resize'))"); time.sleep(0.6)
        c.js("document.getElementById('panel').classList.remove('hidden')"); time.sleep(0.4)
        c.js("document.getElementById('in-mode').scrollIntoView({block:'center'})"); time.sleep(0.3)
        c.shot(OUT / "ipad-controles.png")
        # iPad standing: "Ajustar imagem" zoomed onto the DS screens
        c.view(820, 1180, mobile=True)
        c.go(S, 0.5); c.js(prefs_js(**{"view.portrait": {"fit": "contain", "rot": "auto", "zoom": 1.45, "x": 0, "y": 0}})); c.go(S)
        c.js(play); time.sleep(1.5)
        c.js("document.body.classList.add('immersive'); window.dispatchEvent(new Event('resize'))"); time.sleep(1)
        c.js("document.getElementById('mini-adjust').click()"); time.sleep(0.6)
        c.shot(OUT / "ipad-ajustar.png")
    finally:
        if chrome:
            chrome.close()
        for p in procs:
            p.terminate()
        os.unlink(conf.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
