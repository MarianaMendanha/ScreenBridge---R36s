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
import platform
import secrets
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

log = logging.getLogger("screenbridge.room")

PIN_DIGITS = 4
MAX_INVITES = 16
AUTO_OFF_CHOICES = (0, 1, 5, 15)   # minutes after the host leaves the game; 0 = never
AUTO_OFF_DEFAULT = 5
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
        return {"pin": "", "invites": {}, "guests": {}, "failures": [], "auto_off": AUTO_OFF_DEFAULT}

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
                    a = raw.get("auto_off", AUTO_OFF_DEFAULT)
                    data["auto_off"] = a if a in AUTO_OFF_CHOICES else AUTO_OFF_DEFAULT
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

    @property
    def auto_off(self) -> int:
        """Minutes the room stays open after the host leaves the game (0 = never closes alone)."""
        self.reload()
        return self.data.get("auto_off", AUTO_OFF_DEFAULT)

    def set_auto_off(self, minutes) -> int:
        self.reload()
        try:
            minutes = int(minutes)
        except (TypeError, ValueError):
            minutes = AUTO_OFF_DEFAULT
        self.data["auto_off"] = minutes if minutes in AUTO_OFF_CHOICES else AUTO_OFF_DEFAULT
        self._save()
        return self.data["auto_off"]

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


# ScreenBridge's own copy of Tailscale (installed from the page/console when the system
# has none) and its daemon's files. Outside the install dir: survives ScreenBridge updates.
OWN_DIR = Path.home() / ".local" / "share" / "screenbridge" / "tailscale"
PKGS = "https://pkgs.tailscale.com/stable/"
ARCHES = {"aarch64": "arm64", "arm64": "arm64", "armv7l": "arm", "armv6l": "arm", "x86_64": "amd64", "i686": "386"}
HOSTNAME = "screenbridge"   # the console's name in the tailnet: https://screenbridge.<tailnet>.ts.net


def find_tailscale(configured: str = "", own: Path | None = None) -> str:
    own_bin = str((own or OWN_DIR) / "bin" / "tailscale")
    for p in ([configured] if configured else []) + [shutil.which("tailscale") or ""] + list(TAILSCALE_PATHS) + [own_bin]:
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return ""


def _login_url(text: str) -> str:
    for word in (text or "").split():
        if word.startswith("https://login.tailscale.com/a/") or word.startswith("https://login.tailscale.com/"):
            return word.strip(".,")
    return ""


def _run(cmd: list, timeout: float = 20.0) -> tuple:
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        return r.returncode, r.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as e:
        # keep what it printed: `tailscale funnel` prints the link to allow Funnel and then waits
        part = e.output or b""
        part = part.decode("utf-8", "replace") if isinstance(part, bytes) else str(part)
        return -1, (part + "\n" if part else "") + f"(timed out after {timeout:.0f} s)"
    except OSError as e:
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
        return FUNNEL_OFF
    if "https" in low and ("not enabled" in low or "certificate" in low):
        return HTTPS_OFF
    if "timed out" in low:
        return "O Tailscale não respondeu a tempo (30 s). Confira a internet do console e tente de novo."
    first = next((ln.strip() for ln in (out or "").splitlines() if ln.strip()), "")
    return "O Tailscale recusou: " + first[:120] if first else "O Tailscale não respondeu."


FUNNEL_OFF = ("O Funnel (endereço público) ainda não está liberado na sua conta Tailscale. "
              "Abra o link de liberação e toque em Enable; depois ligue a sala de novo.")
HTTPS_OFF = ("O HTTPS não está ligado na sua conta Tailscale. Em login.tailscale.com/admin/dns, "
             "ligue MagicDNS e HTTPS Certificates; depois ligue a sala de novo.")
FUNNEL_ADMIN = "https://tailscale.com/kb/1223/funnel"  # how to allow it (when the CLI gave no link)


class Funnel:
    """Opens and closes the public https address that forwards to the guest port."""

    def __init__(self, guest_port: int, tailscale: str = "", public_url: str = "", runner=_run,
                 own_dir: Path | None = None, spawner=None, opener=None):
        self.guest_port = guest_port
        self.configured = tailscale
        self.fixed_url = public_url.rstrip("/")
        self.run = runner
        self.own = Path(own_dir or OWN_DIR)
        self.spawn = spawner or self._spawn
        self.opener = opener

    # -- which tailscaled ------------------------------------------------------------------
    @property
    def own_socket(self) -> str:
        return str(self.own / "tailscaled.sock")

    def uses_own(self) -> bool:
        """ScreenBridge runs its own tailscaled (no system service could be started)."""
        return (self.own / "use-own-daemon").exists()

    def find(self) -> str:
        return find_tailscale(self.configured, self.own)

    def cli(self, ts: str) -> list:
        return [ts, "--socket=" + self.own_socket] if self.uses_own() else [ts]

    @property
    def target(self) -> str:
        return f"http://127.0.0.1:{self.guest_port}"

    def status(self) -> dict:
        """{"available", "on", "url", "error"[, "detail", "approve"]}; error is short Portuguese."""
        if self.fixed_url:  # set by hand (another tunnel): always "on"
            return {"available": True, "on": True, "url": self.fixed_url + "/", "error": "", "manual": True}
        ts = self.find()
        if not ts:
            return {"available": True, "state": "missing", "on": False, "url": "",
                    "error": "O Tailscale não está instalado no console."}
        code, out = self.run(self.cli(ts) + ["status", "--json"])
        if code != 0 and self.uses_own():
            # A private daemon left over from an older attempt hides the system one
            # (the one Portverse starts on the default socket).
            code2, out2 = self.run([ts, "status", "--json"])
            if code2 == 0 or out2.lstrip().startswith("{"):
                self._forget_own()
                code, out = code2, out2
        if code != 0 and not out.lstrip().startswith("{"):
            log.info("tailscale status: %s", out.strip()[:400])
            return {"available": True, "state": "off", "on": False, "url": "", "error": explain(out),
                    "detail": out.strip()[:400]}
        try:
            info = json.loads(out)
        except ValueError:
            info = {}
        state = info.get("BackendState", "Running")
        if state != "Running":
            login = info.get("AuthURL", "")
            return {"available": True, "state": "login" if state in ("NeedsLogin", "NeedsMachineAuth", "Stopped")
                    else "off", "on": False, "url": "", "login": login,
                    "error": "O Tailscale do console está sem login." if state != "Stopped"
                    else "O Tailscale do console está desconectado.", "detail": state}
        dns = (info.get("Self") or {}).get("DNSName", "").rstrip(".")
        url = f"https://{dns}/" if dns else ""
        code, out = self.run(self.cli(ts) + ["funnel", "status", "--json"])
        on = False
        if code == 0:
            try:
                st = json.loads(out or "{}")
            except ValueError:
                st = {}
            allowed = any(v for v in (st.get("AllowFunnel") or {}).values())
            on = allowed and self.target in json.dumps(st.get("Web") or {})
        return {"available": True, "state": "ready", "on": on, "url": url, "error": ""}

    def set(self, on: bool) -> dict:
        if self.fixed_url:
            return self.status()
        ts = self.find()
        if not ts or self.status().get("state") != "ready":
            return self.status()
        allowed = self.account_allows() if on else None
        if on:
            cmd = self.cli(ts) + ["funnel", "--bg", "--yes", f"--https={FUNNEL_PORT}", self.target]
        else:
            cmd = self.cli(ts) + ["funnel", "--yes", f"--https={FUNNEL_PORT}", self.target, "off"]
        # Not allowed in the account yet: the CLI prints the node's link to allow it and then
        # waits for it. A short wait is enough to read that link.
        code, out = self.run(cmd, 12.0 if allowed is False else 30.0)
        st = self.status()
        if code != 0 or st["on"] != on:
            st["approve"] = _approve_url(out)
            if allowed is False or st["approve"]:
                st["error"] = FUNNEL_OFF
                st["approve"] = st["approve"] or FUNNEL_ADMIN
            else:
                st["error"] = (explain(out) if out.strip() else "") or st["error"] or "O Tailscale não aceitou o pedido."
            st["detail"] = out.strip()[:400]
            log.warning("tailscale funnel %s: %s", "on" if on else "off", out.strip())
        return st

    def account_allows(self):
        """True/False: the tailnet gives this console Funnel (its capabilities list it);
        None when that cannot be read."""
        ts = self.find()
        if not ts:
            return None
        code, out = self.run(self.cli(ts) + ["status", "--json"])
        try:
            me = json.loads(out).get("Self") or {}
        except ValueError:
            return None
        caps = list((me.get("CapMap") or {}).keys()) + list(me.get("Capabilities") or [])
        if not caps:
            return None
        return any("funnel" in str(k).lower() for k in caps)


    # -- connect: install if needed, start the daemon, sign in ------------------------------
    def connect(self, progress=None) -> dict:
        """The page's/console's "Conectar Tailscale": whatever is missing, in order.
        Returns status(); while a sign-in is pending it carries "login" (the link to open)."""
        say = progress or (lambda _t: None)
        if self.fixed_url:
            return self.status()
        try:
            ts = self.find()
            if not ts:
                say("Baixando o Tailscale…")
                ts = self.install()
            st = self.status()
            if st["state"] == "off":
                say("Ligando o Tailscale…")
                self.start_daemon(ts)
                st = self.wait(lambda s: s["state"] != "off", 20.0)
            if st["state"] == "login":
                say("Pedindo o link de login…")
                cmd = self.cli(ts) + ["up", "--hostname=" + HOSTNAME, "--timeout=15s"]
                if st.get("detail") == "Stopped":   # signed in before, just disconnected
                    cmd = self.cli(ts) + ["up", "--timeout=15s"]
                code, out = self.run(cmd, 30.0)
                st = self.status()
                if st["state"] == "login" and not st.get("login"):
                    st["login"] = _login_url(out)
                if st["state"] == "login" and not st.get("login"):
                    log.warning("tailscale up: %s", out.strip()[:400])
                    st["error"] = explain(out)
            return st
        except RuntimeError as e:
            st = self.status()
            st["error"] = str(e)
            return st

    def wait(self, ok, seconds: float) -> dict:
        end = time.monotonic() + seconds
        while True:
            st = self.status()
            if ok(st) or time.monotonic() >= end:
                return st
            time.sleep(0.5)

    def _forget_own(self) -> None:
        try:
            (self.own / "use-own-daemon").unlink()
        except OSError:
            pass

    # ArchR's game launcher stops these units while a game runs (to save CPU) and starts
    # them again on exit: a friend watching over Tailscale would lose the picture as soon
    # as any game (or this port) opens. Then the console's tailscaled runs under a unit of
    # our own instead, with the same state and socket (same login, same address).
    RUNEMU = "/usr/bin/runemu.sh"
    GAME_UNIT = "screenbridge-tailscaled"

    def paused_in_games(self) -> bool:
        try:
            with open(self.RUNEMU, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if line.startswith("GAMEPLAY_PAUSE_SERVICES=") and "tailscaled" in line.split("=", 1)[1].split():
                        return True
        except OSError:
            pass
        return False

    def system_daemon_cmd(self, daemon: str) -> list:
        """The console's own tailscaled, default state and socket; in a unit of its own
        (survives ScreenBridge restarts and is not one the game launcher pauses)."""
        cmd = [daemon, "--state=/var/lib/tailscale/tailscaled.state",
               "--socket=/run/tailscale/tailscaled.sock", "--port=41641"]
        if shutil.which("systemd-run"):
            return ["systemd-run", "--unit=" + self.GAME_UNIT, "--collect", "-p", "Restart=on-failure",
                    "-p", "RuntimeDirectory=tailscale", "-p", "StateDirectory=tailscale", "--"] + cmd
        return cmd

    def start_daemon(self, ts: str):
        """Prefer the Tailscale already on the console (Portverse or the system unit,
        default socket). A private daemon is only for the copy ScreenBridge downloaded."""
        own_copy = str(ts).startswith(str(self.own))
        if not own_copy:
            self._forget_own()
            if shutil.which("systemctl") and self.paused_in_games():
                # the distro unit would be stopped at every game: hand over to ours
                code, _ = self.run(["systemctl", "cat", "tailscaled.service"], 10.0)
                if code == 0:
                    self.run(["systemctl", "disable", "--now", "tailscaled.service"], 30.0)
                    log.info("tailscaled: ArchR pauses it during games; running it as %s", self.GAME_UNIT)
            elif shutil.which("systemctl"):
                for unit in ("tailscaled.service", "tailscale.service"):
                    code, text = self.run(["systemctl", "cat", unit], 10.0)
                    if code != 0:
                        continue
                    # ArchR switches services on with an empty file (/var/lib/archr/services/<name>.conf,
                    # the unit's ConditionPathExists). Without it systemctl "starts" the unit with
                    # success and nothing runs: create it, as ArchR's own settings do.
                    for line in text.splitlines():
                        cond = line.strip()
                        if cond.startswith("ConditionPathExists=/var/lib/archr/services/"):
                            marker = cond.split("=", 1)[1]
                            if not os.path.exists(marker):
                                try:
                                    os.makedirs(os.path.dirname(marker), exist_ok=True)
                                    open(marker, "a").close()
                                    log.info("ArchR: service switched on (%s)", marker)
                                except OSError as e:
                                    log.warning("could not create %s: %s", marker, e)
                    code, out = self.run(["systemctl", "enable", "--now", unit], 30.0)
                    if code == 0:
                        code, out = self.run(["systemctl", "is-active", unit], 10.0)
                        if out.strip() != "active":  # skipped or failed: try the daemon directly below
                            log.warning("systemctl %s: not running after start (%s)", unit, out.strip())
                            break
                        try:
                            (self.own / "use-system-daemon").unlink()
                        except OSError:
                            pass
                        return
                    log.warning("systemctl %s: %s", unit, out.strip()[:300])
            daemon = os.path.join(os.path.dirname(ts), "tailscaled")
            if not (os.path.isfile(daemon) and os.access(daemon, os.X_OK)):
                daemon = shutil.which("tailscaled") or ""
            if not daemon:
                raise RuntimeError("Não achei o tailscaled no console.")
            self.own.mkdir(parents=True, exist_ok=True)
            (self.own / "use-system-daemon").write_text(daemon + "\n")
            self.spawn(self.system_daemon_cmd(daemon))
            return
        daemon = os.path.join(os.path.dirname(ts), "tailscaled")
        if not (os.path.isfile(daemon) and os.access(daemon, os.X_OK)):
            daemon = shutil.which("tailscaled") or ""
        if not daemon:
            raise RuntimeError("Não achei o tailscaled no console.")
        self.own.mkdir(parents=True, exist_ok=True)
        (self.own / "use-own-daemon").write_text(daemon + "\n")
        self.spawn(self.daemon_cmd(daemon))

    def daemon_cmd(self, daemon: str) -> list:
        cmd = [daemon, "--statedir=" + str(self.own / "state"), "--socket=" + self.own_socket, "--port=0"]
        if not os.path.exists("/dev/net/tun"):
            cmd.append("--tun=userspace-networking")
        else:
            cmd.append("--tun=sbtailscale0")
        return cmd

    def _spawn(self, cmd: list):
        self.own.mkdir(parents=True, exist_ok=True)
        logf = open(self.own / "tailscaled.log", "ab")
        subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)
        logf.close()

    def autostart(self):
        """At ScreenBridge's start: bring back a daemon we launched ourselves.
        A systemd unit (Portverse or the distro) comes back on its own."""
        if self.fixed_url:
            return
        if self.uses_own():
            try:
                daemon = (self.own / "use-own-daemon").read_text().strip()
            except OSError:
                return
            ts = self.find()
            if not ts or not os.path.isfile(daemon):
                return
            if self.status().get("state") == "off":
                log.info("starting ScreenBridge's own tailscaled")
                self.spawn(self.daemon_cmd(daemon))
            return
        try:
            daemon = (self.own / "use-system-daemon").read_text().strip()
        except OSError:
            return
        if os.path.isfile(daemon) and self.status().get("state") == "off":
            log.info("starting the console's tailscaled")
            self.spawn(self.system_daemon_cmd(daemon))

    # -- install ---------------------------------------------------------------------------
    def install(self) -> str:
        """Download Tailscale's static build for this CPU (pkgs.tailscale.com, checked
        against its sha256) into OWN_DIR/bin. Returns the tailscale CLI's path."""
        arch = ARCHES.get(platform.machine().lower())
        if not arch:
            raise RuntimeError(f"Não há Tailscale pronto para este processador ({platform.machine()}).")
        opener = self.opener or _open_url
        try:
            idx = json.loads(opener(PKGS + "?mode=json").decode("utf-8"))
            name = (idx.get("Tarballs") or {}).get(arch)
            if not name or "/" in name:
                raise RuntimeError("A lista de versões do Tailscale veio sem o arquivo deste console.")
            data = opener(PKGS + name)
            want = opener(PKGS + name + ".sha256").decode("ascii", "replace").split()[0].lower()
        except (OSError, ValueError) as e:
            raise RuntimeError("Não consegui baixar o Tailscale (o console está na internet?).") from e
        if hashlib.sha256(data).hexdigest() != want:
            raise RuntimeError("O download do Tailscale veio corrompido. Tente de novo.")
        bindir = self.own / "bin"
        bindir.mkdir(parents=True, exist_ok=True)
        tmp = self.own / (name + ".part")
        tmp.write_bytes(data)
        try:
            got = set()
            with tarfile.open(tmp, "r:gz") as tar:
                for m in tar.getmembers():
                    base = os.path.basename(m.name)
                    if m.isfile() and base in ("tailscale", "tailscaled"):
                        src = tar.extractfile(m)
                        dst = bindir / (base + ".new")
                        dst.write_bytes(src.read())
                        os.chmod(dst, 0o755)
                        os.replace(dst, bindir / base)
                        got.add(base)
            if got != {"tailscale", "tailscaled"}:
                raise RuntimeError("O pacote do Tailscale veio sem os programas esperados.")
        except tarfile.TarError as e:
            raise RuntimeError("O pacote do Tailscale não abriu.") from e
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
        log.info("tailscale installed: %s", name)
        return str(bindir / "tailscale")


def _open_url(url: str, timeout: float = 120.0) -> bytes:
    import urllib.request
    from .updater import _context
    req = urllib.request.Request(url, headers={"User-Agent": "ScreenBridge"})
    with urllib.request.urlopen(req, timeout=timeout, context=_context()) as r:
        return r.read()


# -- is a game running? ------------------------------------------------------------------
class AutoOff:
    """Closes the room when the host left the game: counts down while the room is open and no
    game runs; a game that opens (or the room closing by hand) stops the count."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.deadline = None
        self.minutes = None

    def update(self, minutes: int, room_on: bool, in_game) -> str:
        """"start", "cancel", "close" or "" (nothing new). in_game None = cannot tell: never closes."""
        if minutes != self.minutes:
            self.minutes = minutes
            if self.deadline is not None:   # new time: count again from now
                self.deadline = None
                if minutes and room_on and in_game is False:
                    self.deadline = self.clock() + minutes * 60
                    return "start"
                return "cancel"
        if not minutes or not room_on or in_game is not False:
            if self.deadline is not None:
                self.deadline = None
                return "cancel"
            return ""
        if self.deadline is None:
            self.deadline = self.clock() + minutes * 60
            return "start"
        if self.clock() >= self.deadline:
            self.deadline = None
            return "close"
        return ""

    def left(self):
        """Whole seconds until the room closes, None when not counting."""
        if self.deadline is None:
            return None
        return max(0, int(self.deadline - self.clock() + 0.999))


# What the console's menu reads to show the countdown (the server writes it)
AUTO_OFF_FILE = os.path.join("/tmp" if os.path.isdir("/tmp") else os.path.expanduser("~"),
                             "screenbridge-room-close.json")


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
        # Only a live Python menu counts. The shell that opened the game from this menu
        # keeps the text "screenbridge.console_ui" in its command (it reopens the menu
        # when the game ends) while the game is on screen.
        if (os.path.basename(args[0]).startswith("python")
                and any("screenbridge.console_ui" in a for a in args)):
            menu = True
        elif any(os.path.basename(a) == "runemu.sh" for a in args[:2]):
            rest = [a for a in args if not a.startswith("-") and os.path.basename(a) not in ("runemu.sh", "sh", "bash")]
            if not any(os.path.basename(a).lower() == "screenbridge.sh" for a in rest):
                game = True
    return game and not menu
