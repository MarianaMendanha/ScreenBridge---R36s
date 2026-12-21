"""The room's chat on the console: a notification when a message arrives, and the history.

A message from a page of the room (the owner's phone or PC, or a guest) shows on the
console's screen for a few seconds as a notification of mako, the notification daemon of
sway (ArchR): it is drawn on the "overlay" layer, over a game in fullscreen too, and never
takes the game's focus. The menu's "Mensagens" screen reads the history kept here
(config/chat-history.json: the last messages and how far they were read) and answers into
the room through the server.

Where there is no mako (or no session bus) the notification is left out and nothing else
changes: the history still fills.

[chat] notify = on | off   (the notification; the history is always kept)"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time

from . import config as config_mod

HISTORY = config_mod.PROJECT_ROOT / "config" / "chat-history.json"
KEEP = 60                      # messages kept for the console's history
APP_NAME = "ScreenBridge Chat"
SHOW_MS = 4500                 # how long the notification stays
BUS_PATHS = ("/run/0-runtime-dir/bus", "/var/run/0-runtime-dir/bus")
MAKO_BEGIN = "# screenbridge-chat: begin (written by ScreenBridge; its own notifications only)"
MAKO_END = "# screenbridge-chat: end"
ICON = config_mod.PROJECT_ROOT / "client" / "web" / "icons" / "icon-192.png"
FONT = "Liberation Sans"       # Helvetica's metrics: the closest the console has to the app's own type


def _hex(rgb, alpha: int | None = None) -> str:
    return "#" + "".join(f"{v:02x}" for v in rgb) + (f"{alpha:02x}" if alpha is not None else "")


def look() -> dict:
    """The colours of the menu's theme (config [ui]), for a notification that matches it."""
    try:
        from .console_ui.theme import palette
        cfg = config_mod.load()
        appearance, theme = cfg.get("ui", "appearance") or "dark", cfg.get("ui", "theme") or "ametista"
        p = palette(appearance, theme)
    except Exception:  # noqa: BLE001
        appearance, p = "dark", {"PANEL": (31, 23, 50), "TEXT": (242, 242, 247), "MUTED": (150, 150, 162),
                                 "ACCENT": (183, 148, 255)}
    dark = appearance != "light"
    return {"card": _hex(p["PANEL"], 0xEB), "text": _hex(p["TEXT"]), "muted": _hex(p["MUTED"]),
            "accent": _hex(p["ACCENT"]), "edge": "#ffffff1f" if dark else "#0000001a"}


def mako_style(lk: dict | None = None) -> str:
    """Only notifications whose app-name is ScreenBridge's take this look: mako's own defaults
    (and whatever else the system sends) stay as they are. A card like the app's sheets and
    iOS's banners: translucent, very round, a hairline edge, the app's icon on the left, a
    small "SCREENBRIDGE · agora" line in the theme's colour, the name in bold, the message.
    "overlay" puts it over fullscreen games; it never takes their focus."""
    lk = lk or look()
    head = (f"<span size='small' weight='bold' foreground='{lk['accent']}' letter_spacing='600'>"
            f"SCREENBRIDGE</span><span size='small' foreground='{lk['muted']}'>  ·  agora</span>")
    fmt = f"{head}\\n<b>%s</b>\\n<span foreground='{lk['text']}'>%b</span>"
    return f"""{MAKO_BEGIN}
[app-name="{APP_NAME}"]
layer=overlay
anchor=top-center
width=360
height=96
outer-margin=6
margin=0
padding=7,12,7,12
border-size=1
border-radius=16
border-color={lk['edge']}
background-color={lk['card']}
text-color={lk['text']}
font={FONT} 10
markup=1
format={fmt}
icon-location=left
max-icon-size=32
icons=1
default-timeout={SHOW_MS}
ignore-timeout=1
{MAKO_END}
"""


_lock = threading.Lock()
_styled = False


# -- where a message came from, in a word ------------------------------------------------
def origin(item: dict) -> str:
    role = item.get("role")
    if role == "console":
        return "console"
    if role == "guest":
        p = item.get("player") or 0
        return f"convidado · P{p}" if p else "convidado"
    dev = str(item.get("device") or "").lower()
    if any(w in dev for w in ("iphone", "android", "celular", "phone", "ipad", "tablet")):
        return "celular"
    if any(w in dev for w in ("windows", "mac", "linux", "pc", "app")):
        return "PC"
    return "navegador"


# -- the history ---------------------------------------------------------------------------
def load(path=None) -> dict:
    try:
        with open(path or HISTORY, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("items"), list):
            d.setdefault("read", 0)
            return d
    except (OSError, ValueError):
        pass
    return {"items": [], "read": 0}


def _save(d: dict, path=None) -> None:
    path = str(path or HISTORY)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def add(item: dict, path=None) -> dict:
    """Keep one message (without its picture). Numbers go on from the history's last one, so a
    restart of the server (whose own count starts again) never repeats a number."""
    with _lock:
        d = load(path)
        last = d["items"][-1]["n"] if d["items"] else 0
        it = {"n": last + 1, "nick": str(item.get("nick") or "Alguém")[:24],
              "from": origin(item), "text": str(item.get("text") or "")[:300],
              "ts": int(item.get("ts") or time.time() * 1000), "mine": item.get("role") == "console"}
        d["items"] = (d["items"] + [it])[-KEEP:]
        if it["mine"]:
            d["read"] = it["n"]      # what the console sends is read already
        _save(d, path)
        return it


def unread(d: dict | None = None) -> list:
    d = d or load()
    return [it for it in d["items"] if it["n"] > d.get("read", 0) and not it.get("mine")]


def mark_read(n: int | None = None, path=None) -> None:
    with _lock:
        d = load(path)
        top = d["items"][-1]["n"] if d["items"] else 0
        d["read"] = top if n is None else max(d.get("read", 0), min(int(n), top))
        _save(d, path)


# -- the notification ------------------------------------------------------------------------
def _bus() -> str | None:
    if os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return os.environ["DBUS_SESSION_BUS_ADDRESS"]
    run = os.environ.get("XDG_RUNTIME_DIR")
    for p in ([os.path.join(run, "bus")] if run else []) + list(BUS_PATHS):
        if os.path.exists(p):
            return "unix:path=" + p
    return None


def _mako_config() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "mako", "config")


def style_mako(path: str | None = None, run=subprocess.run) -> bool:
    """Our section in mako's config (once; the rest of the file is left as it is)."""
    path = path or _mako_config()
    try:
        old = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
    except OSError:
        return False
    style = mako_style()
    if MAKO_BEGIN in old and style in old:
        return True
    if MAKO_BEGIN in old:   # an older look of ours: replace just our section
        a, b = old.index(MAKO_BEGIN), old.find(MAKO_END)
        old = old[:a] + old[b + len(MAKO_END):].lstrip("\n") if b > a else old[:a]
    new = old.rstrip("\n") + ("\n\n" if old.strip() else "") + style
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            f.write(new)
        os.replace(path + ".tmp", path)
    except OSError:
        return False
    if shutil.which("makoctl"):
        env = dict(os.environ)
        bus = _bus()
        if bus:
            env["DBUS_SESSION_BUS_ADDRESS"] = bus
        try:
            run(["makoctl", "reload"], env=env, capture_output=True, timeout=5)
        except Exception:  # noqa: BLE001
            pass
    return True


def _escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def enabled() -> bool:
    try:
        return (config_mod.load().get("chat", "notify") or "on").lower() not in ("off", "0", "no", "false")
    except Exception:  # noqa: BLE001
        return True


def show(nick: str, where: str, text: str, run=subprocess.run) -> bool:
    """One notification on the console's screen (mako over D-Bus). False when it cannot."""
    global _styled
    if not sys.platform.startswith("linux") or not shutil.which("dbus-send"):
        return False
    bus = _bus()
    if not bus:
        return False
    if not _styled:
        _styled = style_mako(run=run)
    env = dict(os.environ, DBUS_SESSION_BUS_ADDRESS=bus)
    title = _escape(f"{nick} · {where}")
    body = _escape(text if len(text) <= 90 else text[:89] + "…")   # two short lines at most
    cmd = ["dbus-send", "--session", "--print-reply", "--dest=org.freedesktop.Notifications",
           "/org/freedesktop/Notifications", "org.freedesktop.Notifications.Notify",
           "string:" + APP_NAME, "uint32:0", "string:" + (str(ICON) if ICON.exists() else ""), "string:" + title, "string:" + body,
           "array:string:", "dict:string:variant:", f"int32:{SHOW_MS}"]
    try:
        r = run(cmd, env=env, capture_output=True, timeout=5)
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def incoming(item: dict) -> dict:
    """A message of the room: into the history, and on the screen unless the console sent it."""
    it = add(item)
    if not it["mine"] and enabled():
        threading.Thread(target=show, args=(it["nick"], it["from"], it["text"]), daemon=True).start()
    return it
