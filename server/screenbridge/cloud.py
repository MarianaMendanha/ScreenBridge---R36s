"""Friends through the internet: the ScreenBridge friends hub (cloud/friends-worker).

The hub only introduces consoles: nicknames, 6-letter friend codes, who is online, invites,
quick-match codes, and a session socket where the two consoles of a game meet. Button
presses go through that socket (a few small messages a second); the picture does not.

The console registers once and keeps its token in config/cloud.json (owner-only file);
the hub stores only the token's SHA-256. Nothing about ROMs leaves the console but a
game's name, system and the ROM's sha256 (friends.link_game).

Python 3.7 and the standard library only (the R36S firmwares).
"""

from __future__ import annotations

import base64
import json
import os
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HEARTBEAT_S = 60.0


def _context():
    from .updater import _context as ctx
    return ctx()


class CloudError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Cloud:
    """Client of the hub at `url` (empty = no hub configured: every call says so)."""

    def __init__(self, url: str, path, nick: str = "Console", timeout: float = 8.0, code: str = ""):
        self.url = (url or "").strip().rstrip("/")
        self.path = Path(path)
        self.nick = nick
        self.code = code   # this console's own friend code (friends.py): the hub keeps it when it is free
        self.timeout = timeout
        self.lock = threading.Lock()

    # -- the token ---------------------------------------------------------------------
    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text())
            return d if isinstance(d, dict) and d.get("url") == self.url else {}
        except (OSError, ValueError):
            return {}

    def _save(self, d: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(d, f)
        os.replace(str(tmp), str(self.path))

    def install_id(self) -> str:
        """A random secret made once per console, kept next to cloud.json (cloud.install_id) and in the home folder
        (outside the install, so a reinstall keeps it). Registering again with it gives back the
        same console at the hub, with its code and friends, instead of a new one."""
        import hashlib
        where = hashlib.sha1(str(self.path.resolve()).encode()).hexdigest()[:10]  # one per install
        homes = [self.path.with_name(self.path.stem + ".install_id")]
        if self.path.parent.name == "config":   # a real install (not a test's temporary folder)
            homes.append(Path(os.path.expanduser("~")) / ".config" / "screenbridge" / ("install_id-" + where))
        val = ""
        for p in homes:
            try:
                v = p.read_text().strip()
            except OSError:
                continue
            if 22 <= len(v) <= 64:
                val = v
                break
        if not val:
            val = base64.urlsafe_b64encode(os.urandom(24)).decode().rstrip("=")
        for p in homes:
            try:
                if p.read_text().strip() == val:
                    continue
            except OSError:
                pass
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.write(val)
            except OSError:
                pass
        return val

    @property
    def enabled(self) -> bool:
        return bool(self.url)

    def me(self) -> dict:
        """{"id", "token", "code"} of this console at this hub (registers the first time)."""
        with self.lock:
            d = self._load()
            if d.get("token"):
                if not d.get("install"):   # registered before 0.2.33: tell the hub our secret once
                    st, _ = self._http("POST", "/v1/install", {"install": self.install_id()}, d["token"])
                    if st in (200, 400, 404):   # 404/400: an older hub; do not ask every call
                        d["install"] = True
                        self._save(d)
                return d
            body = {"nick": self.nick, "install": self.install_id()}
            if self.code:
                body["code"] = self.code   # an older hub ignores it and makes a new code
            st, r = self._http("POST", "/v1/register", body, token="")
            if st != 200 or not r.get("token"):
                raise CloudError(st, r.get("error") or "o servidor de amigos não respondeu")
            d = {"url": self.url, "id": r["id"], "token": r["token"], "code": r["code"], "install": True}
            self._save(d)
            return d

    # -- HTTP ------------------------------------------------------------------------------
    def _http(self, method: str, path: str, body=None, token=None) -> tuple:
        if not self.url:
            return 0, {"ok": False, "error": "servidor de amigos não configurado"}
        data = json.dumps(body or {}).encode() if method == "POST" else None
        req = urllib.request.Request(self.url + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", "ScreenBridge-console")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        kw = {"context": _context()} if self.url.startswith("https:") else {}
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, **kw) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, {"ok": False, "error": f"erro {e.code}"}
        except (OSError, ValueError) as e:
            return 0, {"ok": False, "error": f"sem conexão com o servidor de amigos ({e})"}

    def call(self, method: str, path: str, body=None) -> dict:
        """The hub's answer, or CloudError. A token the hub forgot: register again, once."""
        me = self.me()
        st, r = self._http(method, path, body, me["token"])
        if st == 401:
            with self.lock:
                try:
                    self.path.unlink()
                except OSError:
                    pass
            me = self.me()
            st, r = self._http(method, path, body, me["token"])
        if st != 200:
            raise CloudError(st, r.get("error") or f"erro {st}")
        return r

    # -- what the console does ---------------------------------------------------------------
    def heartbeat(self, game: dict | str = "") -> dict:
        """game: {"name", "system"} (presence.py) while a game runs, "" to clear it."""
        return self.call("POST", "/v1/heartbeat", {"game": game})

    def state(self) -> dict:
        return self.call("GET", "/v1/state")

    def set_nick(self, nick: str) -> dict:
        self.nick = nick
        return self.call("POST", "/v1/nick", {"nick": nick})

    def new_code(self) -> str:
        code = self.call("POST", "/v1/code/new")["code"]
        with self.lock:
            d = self._load()
            if d:
                d["code"] = code
                self._save(d)
        return code

    def request(self, code: str) -> dict:
        return self.call("POST", "/v1/friends/request", {"code": code})

    def answer(self, fid: str, accept: bool) -> dict:
        return self.call("POST", "/v1/friends/answer", {"id": fid, "accept": bool(accept)})

    def remove(self, fid: str) -> dict:
        return self.call("POST", "/v1/friends/remove", {"id": fid})

    def invite(self, to: str, game: dict | None = None, link: bool = False, ttl: int = 0, via: str = "") -> dict:
        """via: a guest of my lobby whose friend `to` is (that guest vouched for it first)."""
        body = {"to": to, "game": game, "link": bool(link)}
        if via:
            body["via"] = via
        if ttl:
            body["ttl"] = int(ttl)   # the hub keeps it between 2 and 10 min
        return self.call("POST", "/v1/invite", body)

    def vouch(self, to: str, host: str) -> dict:
        """In a friend's lobby: let its owner (host) invite my friend `to` for 10 min."""
        return self.call("POST", "/v1/invite/vouch", {"to": to, "host": host})

    def tg_link(self) -> str:
        """A t.me link that, opened and confirmed in Telegram, sends invitations there."""
        return self.call("POST", "/v1/tg/link")["url"]

    def tg_off(self) -> dict:
        return self.call("POST", "/v1/tg/off")

    def invite_answer(self, invite: str, accept: bool) -> dict:
        return self.call("POST", "/v1/invite/answer", {"invite": invite, "accept": bool(accept)})

    def set_avatar(self, ref: str, png: bytes | None = None) -> dict:
        """My profile picture on the hub: "preset:<name>", "img:<hash>" (with its bytes) or ""."""
        import base64
        body = {"ref": ref}
        if png:
            body["png"] = base64.b64encode(png).decode()
        return self.call("POST", "/v1/avatar", body)

    def avatar_get(self, fid: str, h: str = "") -> bytes | None:
        """A friend's own picture (or mine), by its hash; None if the hub has another or none."""
        import base64
        try:
            r = self.call("POST", "/v1/avatar/get", {"id": fid, "h": h})
        except CloudError:
            return None
        return base64.b64decode(r.get("png") or "") or None

    def invite_cancel(self, invite: str) -> dict:
        """The host closed the lobby: the invitation leaves the friend's console at once."""
        return self.call("POST", "/v1/invite/cancel", {"invite": invite})

    def invite_status(self, invite: str) -> dict:
        return self.call("POST", "/v1/invite/status", {"invite": invite})

    def match_new(self) -> dict:
        return self.call("POST", "/v1/match/new")

    def match_status(self, code: str) -> dict:
        return self.call("POST", "/v1/match/status", {"code": code})

    def match_join(self, code: str) -> dict:
        return self.call("POST", "/v1/match/join", {"code": code})

    def wait(self, check, every: float = 2.0, limit: float = 120.0, stop=lambda: False):
        """Ask `check()` every few seconds until it returns something (or time runs out)."""
        end = time.monotonic() + limit
        while time.monotonic() < end and not stop():
            r = check()
            if r:
                return r
            time.sleep(every)
        return None

    def socket(self, session: str) -> "WSConn":
        """The session's socket at the hub (both consoles of a game meet there)."""
        me = self.me()
        u = urllib.parse.urlsplit(self.url)
        scheme = "wss" if u.scheme == "https" else "ws"
        return WSConn(f"{scheme}://{u.netloc}/v1/ws?session={urllib.parse.quote(session)}",
                      {"Authorization": "Bearer " + me["token"]})


class WSConn:
    """WebSocket client over TCP or TLS (text messages): what FriendPad and the relay use."""

    def __init__(self, url: str, headers: dict | None = None, timeout: float = 8.0):
        u = urllib.parse.urlsplit(url)
        tls = u.scheme == "wss"
        port = u.port or (443 if tls else 80)
        raw = socket.create_connection((u.hostname, port), timeout=timeout)
        self.sock = _context().wrap_socket(raw, server_hostname=u.hostname) if tls else raw
        key = base64.b64encode(os.urandom(16)).decode()
        path = u.path + ("?" + u.query if u.query else "")
        lines = [f"GET {path} HTTP/1.1", f"Host: {u.netloc}", "Upgrade: websocket", "Connection: Upgrade",
                 f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13", "User-Agent: ScreenBridge-console"]
        lines += [f"{k}: {v}" for k, v in (headers or {}).items()]
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(1024)
            if not chunk:
                raise OSError("o servidor fechou a conexão")
            head += chunk
            if len(head) > 16384:
                raise OSError("resposta estranha do servidor")
        status, _, rest = head.partition(b"\r\n\r\n")
        if b" 101 " not in status.split(b"\r\n", 1)[0] + b" ":
            raise OSError("o servidor recusou (" + status.split(b"\r\n", 1)[0].decode("latin-1")[:60] + ")")
        self.buf = rest
        self.sock.settimeout(None)
        self.lock = threading.Lock()
        self.closed = False

    def send_text(self, text: str) -> None:
        self._send(0x1, text.encode())

    def _send(self, op: int, data: bytes) -> None:
        n = len(data)
        head = bytearray([0x80 | op])
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        mask = os.urandom(4)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        with self.lock:
            self.sock.sendall(bytes(head) + mask + body)

    def _exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise OSError("closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv_text(self) -> str | None:
        """The next text message; None when the socket closed."""
        try:
            while True:
                b0, b1 = self._exact(2)
                n = b1 & 0x7F
                if n == 126:
                    n = struct.unpack(">H", self._exact(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", self._exact(8))[0]
                if b1 & 0x80:
                    mask = self._exact(4)
                    payload = bytes(b ^ mask[i % 4] for i, b in enumerate(self._exact(n)))
                else:
                    payload = self._exact(n) if n else b""
                op = b0 & 0x0F
                if op == 0x8:
                    break
                if op == 0x9:
                    self._send(0xA, payload[:125])
                elif op in (0x1, 0x2):
                    return payload.decode("utf-8", "replace")
        except (OSError, ssl.SSLError, ValueError):
            pass
        self.closed = True
        return None

    def drain_forever(self) -> None:
        """Read until the socket closes; a "room_full" from the other side is kept in .error."""
        while True:
            t = self.recv_text()
            if t is None:
                return
            hook = getattr(self, "on_text", None)
            if hook is not None:
                try:
                    hook(t)
                except Exception:  # noqa: BLE001 - a bad message never ends the session
                    pass
            if '"room_full"' in t[:200]:
                try:
                    self.error = json.loads(t).get("error") or "Sala cheia"
                except ValueError:
                    self.error = "Sala cheia"

    def close(self) -> None:
        self.closed = True
        try:
            self._send(0x8, b"")
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def relay_to_local(hub_ws, local_ws, on_peer=lambda here, nick: None) -> None:
    """Host side of a session: what the friend's console sends through the hub (buttons)
    goes to this console's own server, as if the friend had connected here directly
    (/ws?play=KEY on 127.0.0.1). Returns when either side closes."""
    def local_side():   # the console's answers stay here, but "sala cheia" goes to the friend
        while True:
            t = local_ws.recv_text() if hasattr(local_ws, "recv_text") else local_ws.drain_forever()
            if t is None:
                break
            if '"room_full"' in t[:200]:
                try:
                    hub_ws.send_text(t)
                except OSError:
                    pass
        hub_ws.close()
    threading.Thread(target=local_side, daemon=True).start()
    while True:
        text = hub_ws.recv_text()
        if text is None or local_ws.closed:
            break
        try:
            msg = json.loads(text)
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        if msg.get("t") == "peer":
            on_peer(bool(msg.get("here")), str(msg.get("nick") or ""))
            if not msg.get("here"):
                break
            continue
        if msg.get("t") in ("input", "ping"):   # only buttons and keep-alives reach the game
            try:
                local_ws.send_text(text)
            except OSError:
                break
    local_ws.close()
    hub_ws.close()


def local_addresses() -> list:
    """This console's IPv4 addresses another console may reach directly: the cable or
    Wi-Fi first, Tailscale (100.x) last. Never loopback or link-local."""
    import subprocess
    found = []
    try:
        out = subprocess.run(["ip", "-o", "-4", "addr", "show"], capture_output=True, text=True,
                             timeout=3).stdout
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[2] == "inet":
                found.append(parts[3].split("/")[0])
    except (OSError, subprocess.SubprocessError):
        pass
    ok = [a for a in found if not a.startswith(("127.", "169.254."))]
    return sorted(dict.fromkeys(ok), key=lambda a: a.startswith("100."))

