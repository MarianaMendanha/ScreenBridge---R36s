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
import hashlib
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
import zipfile
from pathlib import Path
from urllib.parse import urlencode

DISCOVERY_REQUEST = b"SCREENBRIDGE_DISCOVER_V1"
DISCOVERY_PORT = 47800
HERE = Path(__file__).resolve().parent
WEB_CANDIDATES = [HERE / "web", HERE.parent / "web"]
if getattr(sys, "_MEIPASS", None):  # PyInstaller build (web/ is in _internal/)
    WEB_CANDIDATES.insert(0, Path(sys._MEIPASS) / "web")
VERSION = "0.2.38"
REPO = "MarianaMendanha/ScreenBridge---R36s"
MANIFEST_URL = f"https://github.com/{REPO}/releases/latest/download/latest.json"
WINDOW: dict = {"proc": None}  # the app window (closed before an update restarts the launcher)
SEEN = {"t": time.monotonic()}  # last request from the page (it checks in every 15 s)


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


def keepalive(sock) -> None:
    """Notice a console that vanished (USB cable pulled out) in seconds: TCP
    keepalive probes after 10 s idle, every 3 s. Best effort on every system."""
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        if hasattr(socket, "SIO_KEEPALIVE_VALS"):  # Windows: (on, idle ms, interval ms)
            sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 10000, 3000))
        else:
            for name, val in (("TCP_KEEPIDLE", 10), ("TCP_KEEPINTVL", 3), ("TCP_KEEPCNT", 3),
                              ("TCP_USER_TIMEOUT", 20000)):
                if hasattr(socket, name):
                    sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), val)
    except (OSError, ValueError):
        pass


class Bridge:
    """Plain TCP relay: <this PC>:port  <->  console:8090. Page, WebSocket video
    and input all pass through unchanged (the page uses its own address)."""

    def __init__(self):
        self.sock = None
        self.target = None
        self.port = 0
        self.lock = threading.Lock()
        self.links: dict = {}  # open relays: (page socket, console socket) -> console address

    def start(self, target: str, port: int = 47802) -> int:
        host, _, p = target.rpartition(":") if ":" in target else (target, "", "8090")
        dest = (host or target, int(p or 8090))
        with self.lock:
            moved = self.target is not None and self.target != dest
            self.target = dest
            if moved:  # the console got a new address: links to the old one are dead
                self._cut(lambda t: t != dest)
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

    def _cut(self, which) -> None:
        """Close the relays whose console address matches `which` (the page sees
        the link drop and reconnects through the bridge)."""
        for pair, t in list(self.links.items()):
            if which(t):
                self.links.pop(pair, None)
                for x in pair:
                    try:
                        x.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

    def _accept(self, s) -> None:
        while True:
            try:
                c, _addr = s.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c) -> None:
        target = self.target
        try:
            u = socket.create_connection(target, timeout=5)
        except OSError:
            c.close()
            return
        u.settimeout(None)
        for x in (c, u):
            try:
                x.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
        keepalive(u)
        pair = (c, u)
        with self.lock:
            self.links[pair] = target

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
        self.links.pop(pair, None)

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


# -- saves backup folder on this PC ----------------------------------------------------------
# The page copies each save from the console (zip with manifest.json, see
# server/screenbridge/saves.py) and hands it to this launcher, which keeps it in
#   <folder>/<System>/<Game>/<date time>[ - what]/  files + save.json
# One folder per version: a newer save never replaces an older backup.
# A port's save keeps its own subfolders inside the version folder (conf/user1.dat...).
SETTINGS_FILE = Path.home() / ".screenbridge" / "desktop.json"
SAVE_META = "save.json"
_BAD_CHARS = '<>:"/\\|?*'


def load_settings() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(d: dict) -> None:
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")


def default_backup_root() -> Path:
    docs = Path.home() / "Documents"
    return (docs if docs.is_dir() else Path.home()) / "ScreenBridge Saves"


def backup_root() -> Path:
    p = load_settings().get("backup_root")
    return Path(p) if p else default_backup_root()


def safe_part(name: str, fallback: str = "save") -> str:
    """A folder name that works on Windows, macOS and Linux."""
    s = "".join("_" if c in _BAD_CHARS or ord(c) < 32 else c for c in str(name)).strip()
    return s[:80].rstrip(". ") or fallback  # Windows refuses names ending in a space or a dot


def safe_rel(name: str) -> bool:
    """Same as saves.safe_rel on the console: a relative path with no way out."""
    if not name or "\\" in name or "\0" in name or name.startswith("/") or ":" in name:
        return False
    return all(p and p not in (".", "..") and p == safe_part(p, "") for p in name.split("/"))


def content_hash(pairs) -> str:
    """Same as saves.content_hash on the console: equal saves, equal hash."""
    import hashlib
    h = hashlib.sha1()
    for name, data in sorted(pairs):
        h.update(name.encode("utf-8", "surrogateescape") + b"\0" + hashlib.sha1(data).digest())
    return h.hexdigest()


def backup_index(root: Path) -> list:
    """Every version in the folder: [{key, hash, game, system_name, detail, kind, dir, saved, mtime, icon}]."""
    out = []
    if not root.is_dir():
        return out
    for meta in root.glob("*/*/*/" + SAVE_META):
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        d = meta.parent
        cons = [c for c in m.get("consoles") or [] if isinstance(c, dict) and c.get("id")]
        out.append({"key": m.get("key", ""), "hash": m.get("hash", ""), "game": m.get("game", d.parent.name),
                    "consoles": [{"id": str(c["id"])[:40], "name": str(c.get("name") or "Console")[:60]} for c in cons],
                    "system_name": m.get("system_name", d.parent.parent.name), "detail": m.get("detail", ""),
                    "kind": m.get("kind", "file"), "dir": d.relative_to(root).as_posix(),
                    "saved": m.get("saved", 0), "mtime": m.get("mtime", 0),
                    "icon": (d / "ICON0.PNG").is_file()})
    out.sort(key=lambda v: -max(v["saved"] or 0, v["mtime"] or 0))  # the newest first
    return out


def store_backup(root: Path, zip_bytes: bytes) -> dict:
    """Keep one save (a zip from the console) as a new version folder."""
    import io
    import zipfile
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        man = json.loads(zf.read("manifest.json"))
        items = man.get("items") or []
        if len(items) != 1:
            raise ValueError("expected one save")
        it = items[0]
        port = it.get("kind") == "port"
        ok = (lambda n: safe_rel(n) and n != SAVE_META) if port else \
            (lambda n: n and "/" not in n and "\\" not in n and n not in (".", ".."))
        if port:
            bad = [f.get("name") for f in it.get("files") or [] if not ok(f.get("name"))]
            if bad:  # a file left out would make this backup look different from the console forever
                raise ValueError(f"nome de arquivo que este PC não aceita: {bad[0]}")
        files = [(f["name"], zf.read(f["arc"]), int(f.get("mtime") or 0)) for f in it.get("files") or []
                 if ok(f.get("name"))]
    if not files:
        raise ValueError("empty save")
    h = content_hash([(n, b) for n, b, _ in files])
    cons = man.get("console") if isinstance(man.get("console"), dict) and man["console"].get("id") else None
    for v in backup_index(root):
        if v["key"] == it.get("key") and v["hash"] == h:
            if cons and cons["id"] not in {c["id"] for c in v["consoles"]}:  # same save, from one more console
                mp = root / v["dir"] / SAVE_META
                m = json.loads(mp.read_text(encoding="utf-8"))
                m["consoles"] = (m.get("consoles") or []) + [{"id": cons["id"], "name": cons.get("name", "")}]
                mp.write_text(json.dumps(m, indent=1, ensure_ascii=False), encoding="utf-8")
            return {"ok": True, "same": True, "dir": v["dir"]}
    stamp = time.strftime("%Y-%m-%d %Hh%M", time.localtime(it.get("mtime") or time.time()))
    what = it.get("detail", "") if it.get("kind") == "psp" else ""
    game_dir = root / safe_part(it.get("system_name") or it.get("system"), "Sistema") / safe_part(it.get("game"), "Jogo")
    base = safe_part(f"{stamp} - {what}" if what else stamp)
    d, n = game_dir / base, 2
    while d.exists():
        d, n = game_dir / f"{base} ({n})", n + 1
    d.mkdir(parents=True)
    for name, data, mt in files:
        f = d.joinpath(*name.split("/"))
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        if mt:
            os.utime(f, (mt, mt))
    meta = {k: it.get(k) for k in ("key", "kind", "system", "system_name", "game", "detail", "card", "card_label",
                                    "rel", "code", "rom", "mtime")}
    meta.update(hash=h, saved=int(time.time()), files=[{"name": n, "mtime": mt} for n, _, mt in files],
                consoles=[{"id": cons["id"], "name": cons.get("name", "")}] if cons else [])
    (d / SAVE_META).write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "same": False, "dir": d.relative_to(root).as_posix()}


def backup_zip(root: Path, rel: str) -> bytes:
    """A version folder as the console's zip format (manifest + files), to send it back."""
    import io
    import zipfile
    d = (root / rel).resolve()
    if root.resolve() not in d.parents or not (d / SAVE_META).is_file():
        raise ValueError("not a backup")
    m = json.loads((d / SAVE_META).read_text(encoding="utf-8"))
    card, srel = m.get("card") or "tf1", (m.get("rel") or "").replace("\\", "/")
    nested = m.get("kind") in ("psp", "port")
    folder = srel.split("#")[0] if nested else srel.rsplit("/", 1)[0] if "/" in srel else ""
    buf = io.BytesIO()
    files = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        found = sorted(d.rglob("*")) if m.get("kind") == "port" else sorted(d.iterdir())
        for f in found:
            name = f.relative_to(d).as_posix()
            if f.is_file() and name != SAVE_META:
                arc = "/".join(x for x in (card, folder, name) if x)
                zf.writestr(arc, f.read_bytes())
                files.append({"arc": arc, "name": name, "mtime": int(f.stat().st_mtime)})
        item = {k: m.get(k) for k in ("kind", "system", "system_name", "game", "detail", "card", "rel", "code",
                                      "key", "hash", "mtime")}
        item["files"] = files
        zf.writestr("manifest.json", json.dumps({"screenbridge_saves": 1, "items": [item]}, ensure_ascii=False))
    return buf.getvalue()


def list_dir(path: str) -> dict:
    """For the page's folder picker: subfolders of `path` and a few starting places."""
    p = Path(path).expanduser() if path else backup_root()
    while not p.is_dir() and p != p.parent:
        p = p.parent
    try:
        dirs = sorted((e.name for e in os.scandir(p) if e.is_dir() and not e.name.startswith((".", "$"))),
                      key=str.lower)
    except OSError:
        dirs = []
    home = Path.home()
    places = [("Pasta pessoal", home), ("Documentos", home / "Documents"), ("Área de trabalho", home / "Desktop"),
              ("Downloads", home / "Downloads")]
    if sys.platform == "win32":
        import string
        places += [(f"Disco {c}:", Path(f"{c}:\\")) for c in string.ascii_uppercase if Path(f"{c}:\\").exists()]
    elif sys.platform == "darwin":
        places += [(v.name, v) for v in Path("/Volumes").glob("*") if v.is_dir()]
    return {"path": str(p), "parent": str(p.parent) if p.parent != p else "", "dirs": dirs,
            "places": [{"label": label, "path": str(q)} for label, q in places if q.is_dir()],
            "default": str(default_backup_root()), "sep": os.sep}


def open_folder(p: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(p))  # noqa: S606 - the user's own folder
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p)])


# -- updates of this PC app ---------------------------------------------------------------------
# The release writes latest.json (tools/make_manifest.py) with the Windows zip's URL, size and
# SHA-256. The Windows app (PyInstaller folder) updates itself in place: the new files are
# checked, a small script waits for this app to close, copies them over the same folder
# (so shortcuts keep working and no second copy is left around) and opens the app again.
# The previous files are kept in %LOCALAPPDATA%\ScreenBridge\previous.
WIN_FOLDER = "ScreenBridge-Windows"  # folder inside the Windows zip (tools/build_exe.py)
_update_cache: dict = {"t": 0.0, "info": None}
_update_state: dict = {"busy": False, "error": "", "stage": "", "done": 0, "total": 0}


def parse_version(v: str) -> tuple:
    out = []
    for part in str(v or "").strip().lstrip("vV").split("."):
        digits = "".join(c for c in part if c.isdigit())
        out.append(int(digits or 0))
    return tuple(out)


def app_folder() -> Path | None:
    """Folder of the Windows app (ScreenBridge.exe), or None when not running as that app."""
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return None


def fetch(url: str, timeout: float = 10.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": f"ScreenBridge-desktop/{VERSION}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def check_update(force: bool = False, get=fetch) -> dict:
    """{current, latest, newer, page, can_install, error}; asks GitHub at most every 30 min."""
    now = time.monotonic()
    if not force and _update_cache["info"] is not None and now - _update_cache["t"] < 1800:
        return _update_cache["info"]
    info = {"current": VERSION, "latest": None, "newer": False, "page": f"https://github.com/{REPO}/releases/latest",
            "can_install": False, "error": ""}
    try:
        m = json.loads(get(MANIFEST_URL))
        info["latest"] = str(m.get("version") or "")
        info["page"] = m.get("page") or info["page"]
        info["newer"] = parse_version(info["latest"]) > parse_version(VERSION)
        win = m.get("windows") or {}
        info["can_install"] = bool(info["newer"] and app_folder() is not None and win.get("url") and win.get("sha256"))
        info["_windows"] = win
    except Exception as e:  # noqa: BLE001 - offline, GitHub down, bad JSON: just no notice
        info["error"] = str(e)
    _update_cache.update(t=now, info=info)
    return info


def open_url(url: str, timeout: float = 30.0):
    req = urllib.request.Request(url, headers={"User-Agent": f"ScreenBridge-desktop/{VERSION}"})
    return urllib.request.urlopen(req, timeout=timeout)


def download_checked(asset: dict, dest: Path, opener=open_url, progress=None) -> Path:
    """Stream the package to `dest` in pieces (no read or write waits more than 30 s), checking
    size and SHA-256 on the way. The file is written as .part and renamed only when it checks,
    so a half download never looks like a package."""
    size = int(asset.get("size") or 0)
    digest, got = hashlib.sha256(), 0
    part = dest.with_name(dest.name + ".part")
    with opener(asset["url"]) as r, open(part, "wb") as f:
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            f.write(chunk)
            got += len(chunk)
            if progress:
                progress(got, size)
    if size and got != size:
        raise ValueError(f"download incompleto ({got} de {size} bytes)")
    if digest.hexdigest() != str(asset["sha256"]).lower():
        raise ValueError("o arquivo baixado não confere (SHA-256)")
    os.replace(part, dest)
    return dest


def unpack_windows(zip_path: Path, into: Path) -> Path:
    """Extract the Windows zip; returns the folder with ScreenBridge.exe."""
    with zipfile.ZipFile(zip_path) as zf:
        for n in zf.namelist():  # nothing may land outside `into`
            if n.startswith(("/", "\\")) or ".." in Path(n).parts:
                raise ValueError(f"caminho inválido no zip: {n}")
        zf.extractall(into)
    new = into / WIN_FOLDER
    if not (new / "ScreenBridge.exe").is_file():
        raise ValueError("ScreenBridge.exe não está no pacote")
    return new


def swap_script(pid: int, new: Path, app: Path, keep: Path, work: Path) -> str:
    """Windows batch: wait for this app to close, keep a copy of it, put the new files in the
    same folder (robocopy /MIR: removed files go too) and open it again."""
    return "\r\n".join([
        "@echo off",
        ":wait",
        # ping, not timeout: timeout fails at once in a cmd that has no console window
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul && (ping -n 2 127.0.0.1 >nul & goto wait)',
        f'robocopy "{app}" "{keep}" /MIR /R:3 /W:1 /NFL /NDL /NJH /NJS /NP >nul',
        f'robocopy "{new}" "{app}" /MIR /R:10 /W:1 /NFL /NDL /NJH /NJS /NP >nul',
        "if errorlevel 8 (",
        f'  robocopy "{keep}" "{app}" /MIR /R:10 /W:1 /NFL /NDL /NJH /NJS /NP >nul',
        ")",
        f'start "" "{app / "ScreenBridge.exe"}"',
        f'rmdir /s /q "{work}"',
        "",
    ])


def start_swap(bat: Path, popen=subprocess.Popen) -> None:
    """Start the swap script so that it outlives this app. When the app was started inside a
    Windows job that closes with it (a terminal, a launcher, a remote shell), a plain child dies
    with the app and the swap never happens: ask to leave the job, and if the job does not
    allow that, start it the old way."""
    base = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
    args = (["cmd", "/c", str(bat)],)
    kw = dict(cwd=tempfile.gettempdir(), close_fds=True, stdin=subprocess.DEVNULL,
              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if sys.platform != "win32":
        base = breakaway = 0
    try:
        popen(*args, creationflags=base | breakaway, **kw)
    except OSError:  # the job does not allow leaving it
        popen(*args, creationflags=base, **kw)


def update_dir() -> Path:
    """Where updates are downloaded: the app's own data folder, not %TEMP% (antivirus and
    temp cleaners are busiest there; the 0.2.17 -> 0.2.18 update hung writing into %TEMP%)."""
    d = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "ScreenBridge" / "update"
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)  # leftovers of an earlier try
    d.mkdir(parents=True, exist_ok=True)
    return d


def install_update(info: dict, progress=None) -> None:
    """Download and check the new Windows app, then hand over to the swap script and quit."""
    app = app_folder()
    if app is None or not info.get("can_install"):
        raise ValueError("a atualização automática é só para o app do Windows (ScreenBridge.exe)")
    work = update_dir()
    new = unpack_windows(download_checked(info["_windows"], work / "windows.zip", progress=progress), work / "pkg")
    if progress:
        progress(-1, 0)
    keep = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "ScreenBridge" / "previous"
    keep.parent.mkdir(parents=True, exist_ok=True)
    bat = work / "update.cmd"
    bat.write_text(swap_script(os.getpid(), new, app, keep, work), encoding="mbcs" if sys.platform == "win32" else "utf-8")
    start_swap(bat)

    def quit_for_update():
        proc = WINDOW.get("proc")
        if proc is not None:
            try:
                proc.terminate()  # the new version opens its own window
            except OSError:
                pass
        os._exit(0)
    threading.Timer(1.0, quit_for_update).start()


UPDATE_STALL_S = 120.0  # no progress for this long: give up and say so (the app keeps running)


def start_update(install=install_update, check=None, stall_s: float | None = None) -> bool:
    """Run the update in the background; GET /api/update shows how far it got. False if one runs.
    A watchdog ends the attempt when it stops moving, so the page is never stuck on "busy"."""
    if _update_state["busy"]:
        return False
    check = check or (lambda: check_update(force=True))
    stall_s = UPDATE_STALL_S if stall_s is None else stall_s
    token = object()
    beat = {"t": time.monotonic()}
    _update_state.update(busy=True, error="", stage="baixando", done=0, total=0, _token=token)

    def mine():
        return _update_state.get("_token") is token

    def progress(done, total):
        beat["t"] = time.monotonic()
        if mine():
            if done < 0:
                _update_state.update(stage="trocando os arquivos")
            else:
                _update_state.update(done=done, total=total)

    def run():
        try:
            install(check(), progress=progress)
        except Exception as e:  # noqa: BLE001 - network, disk, bad package: the app keeps running
            if mine():
                _update_state.update(busy=False, stage="", error=str(e), _token=None)

    def watch():
        while mine() and _update_state["busy"]:
            if _update_state.get("stage") == "baixando" and time.monotonic() - beat["t"] > stall_s:
                _update_state.update(busy=False, stage="", _token=None,
                                     error="o download parou de andar (rede ou antivírus segurando o arquivo)")
                return
            time.sleep(min(1.0, stall_s / 4))

    threading.Thread(target=run, name="update", daemon=True).start()
    threading.Thread(target=watch, name="update-watch", daemon=True).start()
    return True


TOAST_PS = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$t = [Security.SecurityElement]::Escape($env:SB_TOAST_TITLE)
$b = [Security.SecurityElement]::Escape($env:SB_TOAST_TEXT)
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml("<toast><visual><binding template='ToastGeneric'><text>$t</text><text>$b</text></binding></visual></toast>")
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""


def windows_toast(title: str, text: str) -> bool:
    """Windows 10/11's own notification, through PowerShell (nothing to install). The texts go
    in environment variables, never into the script."""
    env = dict(os.environ, SB_TOAST_TITLE=title, SB_TOAST_TEXT=text)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", TOAST_PS], env=env,
                           capture_output=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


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

    def _local(self) -> bool:
        return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def _query(self) -> dict:
        from urllib.parse import parse_qs, urlsplit
        return {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 300 * 1024 * 1024:
            raise ValueError("too big")
        return self.rfile.read(n) if n else b""

    def _backup_get(self, path):
        q = self._query()
        root = backup_root()
        if path == "/api/backup/folder":
            return self._json({"root": str(root), "default": str(default_backup_root()), "exists": root.is_dir()})
        if path == "/api/backup/index":
            return self._json({"root": str(root), "versions": backup_index(root)})
        if path == "/api/backup/zip":
            data = backup_zip(root, q.get("dir", ""))
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return None
        if path == "/api/backup/icon":
            d = (root / q.get("dir", "")).resolve()
            f = d / "ICON0.PNG"
            if root.resolve() not in d.parents or not f.is_file():
                return self._json({"error": "not found"}, 404)
            data = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return None
        if path == "/api/fs":
            return self._json(list_dir(q.get("path", "")))
        return self._json({"error": "not found"}, 404)

    def _backup_post(self, path):
        root = backup_root()
        if path == "/api/backup/store":
            root.mkdir(parents=True, exist_ok=True)
            return self._json(store_backup(root, self._body()))
        body = json.loads(self._body() or b"{}")
        if path == "/api/backup/folder":
            p = Path(str(body.get("root") or "")).expanduser()
            if not p.is_absolute():
                return self._json({"error": "escolha uma pasta"}, 400)
            p.mkdir(parents=True, exist_ok=True)
            st = load_settings()
            st["backup_root"] = str(p)
            save_settings(st)
            return self._json({"root": str(p), "default": str(default_backup_root()), "exists": True})
        if path == "/api/backup/open":
            d = (root / str(body.get("dir") or "")).resolve()
            if d != root.resolve() and root.resolve() not in d.parents:
                return self._json({"error": "fora da pasta"}, 400)
            d.mkdir(parents=True, exist_ok=True)
            open_folder(d)
            return self._json({"ok": True})
        if path == "/api/fs/mkdir":
            parent, name = Path(str(body.get("path") or "")), safe_part(body.get("name") or "", "")
            if not parent.is_dir() or not name:
                return self._json({"error": "nome inválido"}, 400)
            (parent / name).mkdir(exist_ok=True)
            return self._json(list_dir(str(parent / name)))
        return self._json({"error": "not found"}, 404)

    def _backup(self, method, path):
        if not self._local():  # this PC's folders: only for the window on this PC
            return self._json({"error": "only from this PC"}, 403)
        try:
            return self._backup_get(path) if method == "GET" else self._backup_post(path)
        except (OSError, ValueError, KeyError) as e:
            return self._json({"error": str(e)}, 400)

    def do_GET(self):
        SEEN["t"] = time.monotonic()
        path = self.path.split("?", 1)[0]
        if path.startswith(("/api/backup/", "/api/fs")):
            return self._backup("GET", path)
        if path == "/api/launcher":
            return self._json({"role": "launcher", "version": VERSION, "backup": True})
        if path == "/api/discover":
            return self._json(discover())
        if path == "/api/share":
            return self._json(BRIDGE.status())
        if path == "/api/update":
            info = check_update(force=self._query().get("force") == "1")
            state = {k: v for k, v in _update_state.items() if not k.startswith("_")}
            return self._json({**{k: v for k, v in info.items() if not k.startswith("_")}, **state})
        return super().do_GET()

    def _update_post(self):
        if not self._local():
            return self._json({"error": "só neste PC"}, 403)
        if _update_state["busy"]:
            return self._json({"ok": False, "error": "já atualizando"}, 409)
        if not start_update():
            return self._json({"ok": False, "error": "já atualizando"}, 409)
        return self._json({"ok": True, "started": True})

    def _notify(self):
        """A Windows notification for a friend's invitation while the app's window is in the
        background (client/web/invites.js). Only this app's own page may ask: JSON from its origin."""
        origin = self.headers.get("Origin") or ""
        if "application/json" not in (self.headers.get("Content-Type") or "") or (
                origin and origin.split("//", 1)[-1] != self.headers.get("Host", "")):
            return self._json({"ok": False}, 403)
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 4096)) or b"{}")
        except ValueError:
            body = {}
        title, text = str(body.get("title") or "")[:80], str(body.get("text") or "")[:120]
        if not title or os.name != "nt":
            return self._json({"ok": False})
        threading.Thread(target=windows_toast, args=(title, text), daemon=True).start()
        return self._json({"ok": True})

    def do_POST(self):
        if self.path.split("?", 1)[0] == "/api/update":
            return self._update_post()
        if self.path.split("?", 1)[0].startswith(("/api/backup/", "/api/fs")):
            return self._backup("POST", self.path.split("?", 1)[0])
        if self.path.split("?", 1)[0] == "/api/notify":
            return self._notify()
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
                      "--disable-features=Translate", "--autoplay-policy=no-user-gesture-required",
                      # "Modo controle": the PC's controller keeps reaching the console while this
                      # window sits behind others (Chrome stops reading controllers in hidden pages)
                      "--disable-backgrounding-occluded-windows", "--disable-background-timer-throttling",
                      "--disable-renderer-backgrounding"]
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
    WINDOW["proc"] = proc
    try:
        if proc is not None:
            t0 = time.monotonic()
            proc.wait()  # quit when the app window is closed
            if time.monotonic() - t0 < 5:
                # The browser handed the page to a window it already had open (same profile,
                # e.g. one left from an earlier run) and its process ended at once. Stay while
                # the page keeps checking in instead of quitting under it.
                SEEN["t"] = time.monotonic()
                while time.monotonic() - SEEN["t"] < 60:
                    time.sleep(2)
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
