"""Configuration loading (INI format, stdlib only).

Lookup order (later wins):
  1. built-in DEFAULTS
  2. <install>/config/screenbridge.conf
  3. /etc/screenbridge.conf
  4. file given with --config
  5. command-line overrides
"""

from __future__ import annotations

import configparser
import os
from pathlib import Path

DEFAULTS: dict[str, dict[str, str]] = {
    "server": {
        # Also answer on this port (80 = http://IP/ with no port number). Empty = off.
        "extra_port": "80",
        "host": "0.0.0.0",
        "port": "8090",
        "name": "R36S",
        # Optional shared secret. When set, clients must pass ?token=... .
        "token": "",
        # Directory with the web client; empty = auto (../client/web).
        "web_root": "",
        # Viewers that stop answering are dropped (a cable pulled out leaves
        # connections that would otherwise linger for many minutes):
        # nothing heard from the viewer for this long (it is pinged before)
        "client_timeout_s": "20",
        # streaming, frames sent, and no frame confirmed for this long
        "ack_timeout_s": "10",
        # at most this many PC/iPad connections; the one quiet the longest makes room
        "max_clients": "4",
    },
    "capture": {
        # auto | drm | fbdev | synthetic
        "backend": "auto",
        "drm_device": "/dev/dri/card0",
        "fb_device": "/dev/fb0",
        # View rotation hint sent to clients: auto | 0 | 90 | 180 | 270
        "rotation": "auto",
        # Skip encoding/sending when the screen did not change.
        "skip_unchanged": "true",
    },
    "stream": {
        "fps": "30",
        "quality": "80",
        # 1.0 = native, 0.5 = half resolution (no extra deps needed).
        "scale": "1.0",
        # 420 (fastest, smallest) | 422 | 444 (sharpest)
        "subsampling": "420",
        # WebRTC offered to viewers (each viewer turns it on in its settings; off
        # there by default): auto | off
        "webrtc": "auto",
        # Send only the strips of the screen that changed (less to encode and send).
        "delta": "true",
        # Frames in flight per client before we wait for an ack.
        "max_inflight": "3",
        # Release capture resources after N seconds without viewers.
        "idle_release_s": "10",
        # auto (console hardware JPEG when there is one) | hantro | turbojpeg | pillow
        "encoder": "auto",
    },
    "audio": {
        # Where the console sound plays: console | device (viewer only; the
        # console speaker is muted while someone listens) | both
        "mode": "console",
    },
    "input": {
        "enabled": "true",
        # auto | uinput | simulated | none
        "backend": "auto",
        # Virtual devices created at start: touch, absmouse, mouse
        "devices": "touch,absmouse",
        # Coordinate range of the virtual touch/pointer devices (R36S panel).
        "display_size": "640x480",
        # Stylus (DS): inject the stylus stick + button into the physical
        # gamepad (no grab, no clone: input/merge.py). Off by default.
        "gamepad_merge": "false",
        # Console buttons from the PC/iPad (on-screen pad, keyboard, controller):
        # pressed by writing into the same physical gamepad, like the stylus.
        "buttons": "true",
        "gamepad_device": "auto",
        # "auto" = from the pad's hardware (right stick + R2, else R3); exact
        # values come from "Detectar stylus" (input/learn.py).
        "stick_axes": "auto",
        "stylus_button": "auto",
        "stick_gain": "40",
        # Local multiplayer: players the PCs/phones can be (1 = the console's own
        # pad only; 2..4 add virtual pads, created when a page picks that player).
        "players": "4",
        # Extra rotation applied to touch coordinates (0/90/180/270).
        "input_rotation": "0",
    },
    "system": {
        # Positive nice = lower priority than the game.
        "nice": "10",
        # e.g. "3" to pin the server to CPU 3. Empty = no pinning.
        "cpu_affinity": "",
        "discovery": "true",
        "discovery_port": "47800",
    },
    "network": {
        # How the PC/iPad reaches the console: wifi (default) or ethernet
        # (USB-Ethernet adapter; also handles a direct cable with no router).
        # The USB cable mode is chosen in the menu each time and never saved.
        "mode": "wifi",
        # The console's own Wi-Fi network (Conexão > Rede do console): made up
        # on first use and kept, so the iPad/phone remembers it.
        "hotspot_name": "",
        "hotspot_password": "",
        # Turn Wi-Fi power saving off while a PC/iPad is watching (steadier,
        # lower latency); restored when nobody watches. false = never touch it.
        "wifi_powersave_off": "true",
    },
    "room": {
        # Online room: friends join from a link (Tailscale Funnel -> this port,
        # 127.0.0.1 only; everything arriving here is a guest). 0 = no room.
        "guest_port": "8091",
        # guests at once (the owner's own PCs/phones do not count)
        "max_guests": "3",
        # how long an invite link works
        "invite_hours": "24",
        # guests' buttons reach the game: game (only while a game runs) | always
        "guest_input": "game",
        # public address made some other way (another tunnel); empty = Tailscale Funnel
        "public_url": "",
        # path of the tailscale command; empty = look for it
        "tailscale": "",
    },
    "friends": {
        # Address of the friends hub (cloud/friends-worker). A console's own screenbridge.conf
        # gets DEFAULT_HUB_URL (migrate_hub); "off" = friends only through Tailscale.
        # Empty here so tests and a bare checkout never reach the real hub.
        "hub_url": "",
    },
    "ui": {
        # Theme of the console menu and default theme of the PC/iPad page.
        # theme: grafite | rubi | ametista | safira | esmeralda   appearance: dark | light
        "theme": "ametista",
        "appearance": "dark",
    },
}

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 0.2.41: the friends hub every console uses unless its screenbridge.conf says otherwise.
# Before, hub_url came empty, so a new console stayed on Tailscale only: its code and
# nickname were local and the hub (and its admin page) never heard of it.
DEFAULT_HUB_URL = "https://screenbridge-friends.screenbridge-friends.workers.dev"
HUB_OFF = ("off", "none", "no", "false", "0", "desligado")


def hub_url(cfg: "Config") -> str:
    """The friends hub to use, or "" (none configured, or turned off with hub_url = off)."""
    v = cfg.get("friends", "hub_url")
    return "" if v.lower() in HUB_OFF else v.rstrip("/")


def migrate_hub(path=None) -> bool:
    """Give an installed console the default friends hub: when its screenbridge.conf has no
    hub_url (every install before 0.2.41) or an empty one, write DEFAULT_HUB_URL there.
    An update keeps that file, so the new default would never reach it otherwise. A console
    with its own hub, or with hub_url = off, is left alone. True when the file changed."""
    p = Path(path) if path else PROJECT_ROOT / "config" / "screenbridge.conf"
    if not p.is_file():
        return False   # not an install (a checkout, a test): nothing to fill in
    try:
        text = p.read_text(encoding="utf-8")
        parser = configparser.ConfigParser(interpolation=None)
        parser.read_string(text)
    except (OSError, UnicodeError, configparser.Error):
        return False
    if parser.get("friends", "hub_url", fallback="").strip():
        return False
    from .settings_store import update_text   # it imports this module
    new = update_text(text, {"friends": {"hub_url": DEFAULT_HUB_URL}})
    tmp = p.with_name(p.name + ".tmp")
    try:
        tmp.write_text(new, encoding="utf-8")
        os.replace(str(tmp), str(p))
    except OSError:
        return False
    return True


def default_paths() -> list[Path]:
    return [PROJECT_ROOT / "config" / "screenbridge.conf", Path("/etc/screenbridge.conf")]


class Config:
    def __init__(self, parser: configparser.ConfigParser, sources: list[str]):
        self._p = parser
        self.sources = sources

    def get(self, section: str, key: str) -> str:
        return self._p.get(section, key, fallback=DEFAULTS.get(section, {}).get(key, "")).strip()

    def getint(self, section: str, key: str) -> int:
        return int(float(self.get(section, key) or 0))

    def getfloat(self, section: str, key: str) -> float:
        return float(self.get(section, key) or 0)

    def getbool(self, section: str, key: str) -> bool:
        return self.get(section, key).lower() in ("1", "true", "yes", "on")

    def getlist(self, section: str, key: str) -> list[str]:
        return [x.strip() for x in self.get(section, key).split(",") if x.strip()]

    def set(self, section: str, key: str, value) -> None:
        if not self._p.has_section(section):
            self._p.add_section(section)
        self._p.set(section, key, str(value))

    def web_root(self) -> Path:
        root = self.get("server", "web_root")
        return Path(root) if root else PROJECT_ROOT / "client" / "web"


def load(path: str | None = None, overrides: dict[str, dict[str, object]] | None = None) -> Config:
    p = configparser.ConfigParser(interpolation=None)
    p.read_dict(DEFAULTS)
    sources = []
    candidates = default_paths() + ([Path(path)] if path else [])
    env = os.environ.get("SCREENBRIDGE_CONFIG")
    if env:
        candidates.append(Path(env))
    for c in candidates:
        if c.is_file():
            p.read(c, encoding="utf-8")
            sources.append(str(c))
    cfg = Config(p, sources)
    for section, values in (overrides or {}).items():
        for k, v in values.items():
            if v is not None:
                cfg.set(section, k, v)
    return cfg
