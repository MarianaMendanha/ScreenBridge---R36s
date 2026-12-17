"""Online room: friends join the console's picture from anywhere with a link.

The owner (her PC/phone, on the home network or over Tailscale) taps
"Convidar": the console makes an invite link and the page copies a message
with it, ready for WhatsApp/Telegram. Whoever opens the link types the room
PIN, a nickname and a picture, and joins as the next free player (P2, P3, P4).

Guests reach the console through Tailscale Funnel: a public https address
that forwards to a second port of the server (guest_port, 127.0.0.1 only).
Everything that arrives on that port is a guest, whatever it claims, so a
guest can never reach the settings, the saves or the console's own pad:
only its own virtual pad, and only while a game is running.

State in config/room.json (owner-only):
  {"pin", "invites": {sha256(token): {"t", "exp"}}, "guests": {sha256(key): {"nick", "t", "last"}},
   "failures": [...]}
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import shutil
import subprocess
import time
from pathlib import Path

log = logging.getLogger("screenbridge.room")

PIN_DIGITS = 4
MAX_INVITES = 16
MAX_GUESTS_KEPT = 32
FREE_TRIES = 5          # wrong PINs before a pause
FIRST_PAUSE = 30.0      # seconds; doubles at every further wrong PIN, up to MAX_PAUSE
MAX_PAUSE = 15 * 60.0
MAX_FAILURES = 30

NICK_MAX = 20
AVATAR_MAX = 24 * 1024   # bytes of a data: URL (the page sends a 96x96 JPEG, ~4-8 KB)
AVATAR_TYPES = ("data:image/jpeg;base64,", "data:image/png;base64,", "data:image/webp;base64,")
EMOJI_MAX = 16           # an emoji with skin tone / ZWJ joins
COLORS = ("ametista", "rubi", "safira", "esmeralda", "ambar", "grafite")


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def new_pin() -> str:
    return "".join(secrets.choice("0123456789") for _ in range(PIN_DIGITS))


# -- profile (nickname + picture) ------------------------------------------------------
def clean_nick(v) -> str:
    s = " ".join(str(v or "").split())  # no newlines, tabs or runs of spaces
    s = "".join(ch for ch in s if ch.isprintable())
    return s[:NICK_MAX].strip()


def clean_avatar(v) -> dict:
    """{"img": data URL} | {"emoji", "color"} | {} (none / not acceptable)."""
    if not isinstance(v, dict):
        return {}
    img = v.get("img")
    if isinstance(img, str) and img:
        if len(img) > AVATAR_MAX or not img.startswith(AVATAR_TYPES):
            return {}
        try:
            base64.b64decode(img.split(",", 1)[1], validate=True)
        except (ValueError, IndexError):
            return {}
        return {"img": img}
    emoji = v.get("emoji")
    if isinstance(emoji, str) and emoji.strip() and len(emoji) <= EMOJI_MAX and "<" not in emoji:
        color = v.get("color") if v.get("color") in COLORS else COLORS[0]
        return {"emoji": emoji.strip(), "color": color}
    return {}


class Room:
    def __init__(self, path, clock=time.monotonic):
        self.path = Path(path)
        self.clock = clock
        self.data = self._empty()
        self.mtime = None
        self.fails = 0
        self.locked_until = 0.0
        self.reload()

    @staticmethod
    def _empty() -> dict:
        return {"pin": "", "invites": {}, "guests": {}, "failures": []}

    # -- file ----------------------------------------------------------------------
    def reload(self) -> bool:
        try:
            mtime = self.path.stat().st_mtime_ns
        except OSError:
            mtime = None
        if mtime == self.mtime:
            return False
        self.mtime = mtime
        data = self._empty()
        if mtime is not None:
            try:
                raw = json.loads(self.path.read_text())
                if isinstance(raw, dict):
                    pin = str(raw.get("pin") or "")
                    data["pin"] = pin if pin.isdigit() and len(pin) == PIN_DIGITS else ""
                    for k in ("invites", "guests"):
                        v = raw.get(k)
                        data[k] = {a: b for a, b in v.items() if isinstance(b, dict)} if isinstance(v, dict) else {}
                    f = raw.get("failures")
                    data["failures"] = [x for x in f if isinstance(x, dict)][-MAX_FAILURES:] \
                        if isinstance(f, list) else []
            except (OSError, ValueError):
                pass
        self.data = data
        return True

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self.data, f, indent=1)
        os.replace(str(tmp), str(self.path))
        try:
            self.mtime = self.path.stat().st_mtime_ns
        except OSError:
            self.mtime = None

    # -- PIN and invites --------------------------------------------------------------
    @property
    def pin(self) -> str:
        """The room PIN (made up the first time someone asks for it)."""
        self.reload()
        if not self.data["pin"]:
            self.data["pin"] = new_pin()
            self._save()
        return self.data["pin"]

    def change_pin(self):
        """New PIN; old links stop working and everyone who joined has to join again."""
        self.reload()
        self.data["pin"] = new_pin()
        self.data["invites"] = {}
        self.data["guests"] = {}
        self.fails, self.locked_until = 0, 0.0
        self._save()

    def new_invite(self, hours: float = 24.0) -> tuple:
        """(token, expires at, unix time). A link works for everyone it is sent to until then."""
        self.pin  # noqa: B018 - makes sure there is one
        now = time.time()
        self._expire(now)
        token = secrets.token_urlsafe(16)
        inv = self.data["invites"]
        exp = int(now + max(0.1, hours) * 3600)
        inv[_hash(token)] = {"t": int(now), "exp": exp}
        while len(inv) > MAX_INVITES:
            inv.pop(min(inv, key=lambda k: inv[k].get("t", 0)))
        self._save()
        return token, exp

    def _expire(self, now: float):
        inv = self.data["invites"]
        for k in [k for k, v in inv.items() if (v.get("exp") or 0) <= now]:
            inv.pop(k)

    def invite_ok(self, token: str | None) -> bool:
        if not token:
            return False
        self.reload()
        v = self.data["invites"].get(_hash(token))
        return bool(v) and (v.get("exp") or 0) > time.time()

    def wait_s(self) -> int:
        return max(0, int(self.locked_until - self.clock() + 0.999))

    def join(self, token: str, pin: str, nick: str = "", ip: str = "") -> tuple:
        """("ok", key) | ("invite", None) (no/expired link) | ("wrong", tries left) | ("wait", s)."""
        self.reload()
        if not self.invite_ok(token):
            return "invite", None  # a 128-bit token: guessing it is hopeless, no pause needed
        wait = self.wait_s()
        if wait:
            return "wait", wait
        if not self.data["pin"] or not secrets.compare_digest(str(pin or "").strip().encode(),
                                                              self.data["pin"].encode()):
            self.fails += 1
            over = self.fails - FREE_TRIES
            pause = min(MAX_PAUSE, FIRST_PAUSE * (2 ** over)) if over >= 0 else 0
            self._failure(nick, ip, int(pause))
            if pause:
                self.locked_until = self.clock() + pause
                return "wait", self.wait_s()
            return "wrong", FREE_TRIES - self.fails
        self.fails, self.locked_until = 0, 0.0
        key = secrets.token_urlsafe(24)
        g = self.data["guests"]
        now = int(time.time())
        g[_hash(key)] = {"nick": clean_nick(nick), "t": now, "last": now}
        while len(g) > MAX_GUESTS_KEPT:
            g.pop(min(g, key=lambda k: g[k].get("last", 0)))
        self._save()
        return "ok", key

    def _failure(self, nick: str, ip: str, pause: int):
        try:
            self.data["failures"].append({"t": int(time.time()), "ip": str(ip or "")[:45],
                                          "nick": clean_nick(nick), "pause": pause})
            del self.data["failures"][:-MAX_FAILURES]
            self._save()
        except OSError:
            pass

    # -- guests ---------------------------------------------------------------------
    def guest_ok(self, key: str | None) -> bool:
        """A guest that typed the PIN before comes back without typing it again."""
        if not key:
            return False
        self.reload()
        return _hash(key) in self.data["guests"]

    def seen(self, key: str, nick: str = ""):
        g = self.data["guests"].get(_hash(key)) if key else None
        if g is None:
            return
        g["last"] = int(time.time())
        if nick:
            g["nick"] = clean_nick(nick)
        try:
            self._save()
        except OSError:
            pass

    def revoke(self, key: str):
        """Disconnected by the owner: this device has to type the PIN again (with a valid link)."""
        self.reload()
        if key and self.data["guests"].pop(_hash(key), None) is not None:
            self._save()


# -- Tailscale Funnel ----------------------------------------------------------------------
TAILSCALE_PATHS = ("/usr/bin/tailscale", "/usr/local/bin/tailscale", "/usr/sbin/tailscale",
                   "/storage/.local/bin/tailscale", "/storage/bin/tailscale", "/opt/tailscale/tailscale",
                   "/storage/tailscale/tailscale", "/storage/.config/tailscale/tailscale")
FUNNEL_PORT = 443


def find_tailscale(configured: str = "") -> str:
    for p in ([configured] if configured else []) + [shutil.which("tailscale") or ""] + list(TAILSCALE_PATHS):
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return ""


def _run(cmd: list, timeout: float = 20.0) -> tuple:
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        return r.returncode, r.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)


def _approve_url(text: str) -> str:
    """Tailscale prints a login.tailscale.com link when Funnel still has to be allowed in the account."""
    for word in text.split():
        if word.startswith("https://login.tailscale.com/"):
            return word.strip(".,")
    return ""


def explain(out: str) -> str:
    """Short Portuguese reason for a tailscale CLI message (the raw text goes to the log)."""
    low = (out or "").lower()
    if any(k in low for k in ("failed to connect to local tailscaled", "connection refused",
                              "no such file", "is tailscaled running", "stopped")):
        return "O serviço do Tailscale não está rodando no console."
    if any(k in low for k in ("needslogin", "logged out", "not logged in", "login", "needsmachineauth")):
        return "O Tailscale do console está sem login."
    if "funnel" in low and any(k in low for k in ("not enabled", "not available", "not allowed", "enable", "policy")):
        return "O Funnel não está liberado na sua conta Tailscale."
    if "https" in low and ("not enabled" in low or "certificate" in low):
        return "O HTTPS não está ligado na sua conta Tailscale."
    return "O Tailscale não respondeu como esperado. Detalhes no log do ScreenBridge."


class Funnel:
    """Opens and closes the public https address that forwards to the guest port."""

    def __init__(self, guest_port: int, tailscale: str = "", public_url: str = "", runner=_run):
        self.guest_port = guest_port
        self.configured = tailscale
        self.fixed_url = public_url.rstrip("/")
        self.run = runner

    @property
    def target(self) -> str:
        return f"http://127.0.0.1:{self.guest_port}"

    def status(self) -> dict:
        """{"available", "on", "url", "error"[, "detail", "approve"]}; error is short Portuguese."""
        if self.fixed_url:  # set by hand (another tunnel): always "on"
            return {"available": True, "on": True, "url": self.fixed_url + "/", "error": "", "manual": True}
        ts = find_tailscale(self.configured)
        if not ts:
            return {"available": False, "on": False, "url": "", "error": "Tailscale não encontrado no console."}
        code, out = self.run([ts, "status", "--json"])
        if code != 0:
            log.info("tailscale status: %s", out.strip()[:400])
            return {"available": True, "on": False, "url": "", "error": explain(out), "detail": out.strip()[:400]}
        try:
            info = json.loads(out)
        except ValueError:
            info = {}
        state = info.get("BackendState", "Running")
        if state != "Running":
            return {"available": True, "on": False, "url": "", "error": explain(state), "detail": state,
                    "approve": info.get("AuthURL", "")}
        dns = (info.get("Self") or {}).get("DNSName", "").rstrip(".")
        url = f"https://{dns}/" if dns else ""
        code, out = self.run([ts, "funnel", "status", "--json"])
        on = False
        if code == 0:
            try:
                st = json.loads(out or "{}")
            except ValueError:
                st = {}
            allowed = any(v for v in (st.get("AllowFunnel") or {}).values())
            on = allowed and self.target in json.dumps(st.get("Web") or {})
        return {"available": True, "on": on, "url": url, "error": ""}

    def set(self, on: bool) -> dict:
        if self.fixed_url:
            return self.status()
        ts = find_tailscale(self.configured)
        if not ts:
            return self.status()
        if on:
            cmd = [ts, "funnel", "--bg", "--yes", f"--https={FUNNEL_PORT}", self.target]
        else:
            cmd = [ts, "funnel", "--yes", f"--https={FUNNEL_PORT}", self.target, "off"]
        code, out = self.run(cmd, 30.0)
        st = self.status()
        if code != 0 or st["on"] != on:
            st["error"] = (explain(out) if out.strip() else "") or st["error"] or "O Tailscale não aceitou o pedido."
            st["detail"] = out.strip()[:400]
            st["approve"] = _approve_url(out)
            log.warning("tailscale funnel %s: %s", "on" if on else "off", out.strip())
        return st


# -- is a game running? ------------------------------------------------------------------
def game_running(proc: str = "/proc") -> bool | None:
    """True while a game runs, False in the console's menus (launcher, ScreenBridge's
    own menu), None where it cannot tell (not Linux).

    ArchR starts every game through runemu.sh (the multiplayer list too, nested
    in ScreenBridge's menu). ScreenBridge's menu is itself a Port started the
    same way, so a runemu.sh for ScreenBridge.sh does not count, and while the
    menu process (screenbridge.console_ui) is up the console shows the menu.
    """
    try:
        pids = [p for p in os.listdir(proc) if p.isdigit()]
    except OSError:
        return None
    game = menu = False
    for pid in pids:
        try:
            with open(os.path.join(proc, pid, "cmdline"), "rb") as f:
                args = [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
        except OSError:
            continue
        if not args:
            continue
        joined = " ".join(args)
        if "screenbridge.console_ui" in joined:
            menu = True
        elif any(os.path.basename(a) == "runemu.sh" for a in args[:2]):
            rest = [a for a in args if not a.startswith("-") and os.path.basename(a) not in ("runemu.sh", "sh", "bash")]
            if not any(os.path.basename(a).lower() == "screenbridge.sh" for a in rest):
                game = True
    return game and not menu
