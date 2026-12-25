"""This console as player 2 of a friend's console (Amigos > "quer jogar" > A).

Opens the friend's ScreenBridge over Tailscale with the play key of the call
(/ws?play=KEY: no PIN, straight in as P2) and sends every button and stick of
this console as {"t": "input", "kind": "pad", ...}, the same messages the web
page's on-screen pad sends. Holding SELECT for ~0.7 s leaves.

Only the standard library: a tiny WebSocket client (RFC 6455, text frames out,
everything that comes back is read and dropped) and the console's evdev devices.
"""

from __future__ import annotations

import base64
import json
import os
import select
import socket
import struct
import threading
import time

from ..input import uinput as ui
from ..input.merge import PAD_BUTTONS

HOLD_TO_LEAVE = 0.7
PING_EVERY = 5.0
CODE_TO_PAD = {code: name for name, code in PAD_BUTTONS.items()}
KEY_UP, KEY_LEFT, KEY_RIGHT, KEY_DOWN = 103, 105, 106, 108
CODE_TO_PAD.update({KEY_UP: "up", KEY_DOWN: "down", KEY_LEFT: "left", KEY_RIGHT: "right"})
STICKS = {ui.ABS_X: ("left", "x"), ui.ABS_Y: ("left", "y")}
try:
    from ..input.uinput import ABS_RX, ABS_RY
    STICKS.update({ABS_RX: ("right", "x"), ABS_RY: ("right", "y")})
except ImportError:  # pragma: no cover
    pass


class WSClient:
    """Minimal WebSocket client: connect, send text, keep the socket drained."""

    def __init__(self, host: str, port: int, path: str, timeout: float = 5.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
               "User-Agent: ScreenBridge-console\r\n\r\n")
        self.sock.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(1024)
            if not chunk:
                raise OSError("o outro console fechou a conexão")
            head += chunk
            if len(head) > 16384:
                raise OSError("resposta estranha do outro console")
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status + b" ":
            raise OSError("o outro console recusou (" + status.decode("latin-1")[:60] + ")")
        self.sock.settimeout(None)
        self.lock = threading.Lock()
        self.closed = False
        self.on_binary = None   # called with each whole binary message (the friend's picture)
        self.on_text = None     # called with each whole text message (the room's state)

    def send_text(self, text: str) -> None:
        data = text.encode()
        n = len(data)
        head = bytearray([0x81])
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

    def _send_ctrl(self, op: int, payload: bytes = b"") -> None:
        mask = os.urandom(4)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(payload[:125]))
        with self.lock:
            self.sock.sendall(bytes([0x80 | op, 0x80 | len(body)]) + mask + body)

    def _recv_exact(self, n: int) -> bytes:
        out = b""
        while len(out) < n:
            chunk = self.sock.recv(n - len(out))
            if not chunk:
                raise OSError("closed")
            out += chunk
        return out

    def drain_forever(self) -> None:
        """Read what the friend's console sends: binary messages go to on_binary
        (dropped without one); answer pings; stop on close."""
        frag, frag_op = [], 0
        try:
            while True:
                b0, b1 = self._recv_exact(2)
                n = b1 & 0x7F
                if n == 126:
                    n = struct.unpack(">H", self._recv_exact(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", self._recv_exact(8))[0]
                payload = self._recv_exact(n) if n else b""
                op = b0 & 0x0F
                if op == 0x8:
                    break
                if op in (0x0, 0x1, 0x2) and self.on_binary is not None:
                    if op != 0x0:
                        frag, frag_op = [], op
                    if frag_op == 0x2:
                        frag.append(payload)
                        if b0 & 0x80:
                            msg, frag, frag_op = b"".join(frag), [], 0
                            self.on_binary(msg)
                        continue
                if op == 0x1 and b0 & 0x80 and self.on_text is not None:
                    try:
                        self.on_text(payload.decode("utf-8", "replace"))
                    except Exception:  # noqa: BLE001 - a bad message never ends the link
                        pass
                if op == 0x1 and b'"room_full"' in payload[:200]:
                    try:
                        self.error = json.loads(payload).get("error") or "Sala cheia"
                    except ValueError:
                        self.error = "Sala cheia"
                if op == 0x9:
                    self._send_ctrl(0xA, payload)
        except OSError:
            pass
        self.closed = True

    def close(self) -> None:
        self.closed = True
        try:
            self._send_ctrl(0x8)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


class FriendPad:
    """The session: `done` turns True when SELECT was held or the link fell."""

    def __init__(self, nick: str, host: str, port: int, key: str, connect=WSClient, video=None):
        self.nick, self.host, self.port, self.key = nick, host, port, key
        self.connect = connect
        # The picture only straight from the friend's console (Tailscale/LAN), never
        # through the friends server: that relay is for buttons, not video.
        if video is None:
            video = connect is WSClient
        self.view = None
        if video:
            from . import friend_view
            if friend_view.available():
                self.view = friend_view.FrameView()
        self.state = "connecting"     # connecting / playing / ended
        self.error = ""
        self.done = False
        self.ws = None
        self.fds: dict[int, dict] = {}
        self.select_down = 0.0
        self.pressed: set = set()
        self.last_ping = 0.0
        self.axes: dict = {}          # stick -> {"x", "y"} last sent
        self.direct = False           # through the hub, then straight when the host can be reached
        self.direct_addr = ""
        self.direct_connect = lambda h, p, path: WSClient(h, p, path, timeout=3.0)
        self._direct = None
        self._trying = False
        self.room = None              # the host's last {"t": "room"}: lobby open or game running
        self.keys: list = []          # buttons pressed while waiting in the host's lobby (for the menu)
        self.room_sig = None
        self.want_leave = False
        self.own_game = None          # this console's copy of the host's game (same sha256)
        self.own_checked = None       # the sha the check ran for
        self.own_asked = False        # "jogar no meu console" sent, waiting for the host
        self.own_answer = None        # the host's answer: True / False
        self.call_rows: list = []     # "Chamar mais gente": [(fid, nick)] of this console's friends
        self.call_pick = None         # the row chosen in that list (None: closed)

    # -- link ------------------------------------------------------------------------
    def start(self) -> None:
        threading.Thread(target=self._open, daemon=True).start()

    def _open(self) -> None:
        try:
            self.ws = self.connect(self.host, self.port, "/ws?play=" + self.key)
        except OSError as e:
            self.error = str(e) or "não conectou"
            self.state, self.done = "ended", True
            return
        self.state = "playing"
        self._open_devices()
        self.ws.on_text = self._hub_text   # the room's state; through the hub, also a direct link
        if self.view is not None and hasattr(self.ws, "on_binary"):
            self.ws.on_binary = self._picture
            self.send({"t": "hello", "client": "console"})
            self.send({"t": "start"})
        self.ws.drain_forever()
        while self._direct is not None and not self.done:
            # the hub carried us here; from now on straight to the friend's console
            self.ws, self._direct = self._direct, None
            self.direct = True
            if self.view is None:
                from . import friend_view
                if friend_view.available():
                    self.view = friend_view.FrameView()
            self.ws.on_text = self._hub_text
            if self.view is not None:
                self.ws.on_binary = self._picture
                self.send({"t": "hello", "client": "console"})
                self.send({"t": "start"})
            self.ws.drain_forever()
        full = getattr(self.ws, "error", "")
        if not self.done:
            self.error = full or self.error or "a conexão com o outro console caiu"
            self.state, self.done = "ended", True

    def _hub_text(self, text: str) -> None:
        if '"room_own_ok"' in text[:40]:
            try:
                self.own_answer = bool(json.loads(text).get("ok"))
            except ValueError:
                pass
            self.own_asked = False
            return
        if '"room"' in text[:40]:
            self._room(text)
            return
        if '"direct"' not in text[:40] or self.direct or self._trying:
            return
        msg = json.loads(text)
        if not isinstance(msg, dict) or msg.get("t") != "direct":
            return
        self._trying = True
        threading.Thread(target=self._try_direct, args=(msg,), daemon=True).start()

    def _room(self, text: str) -> None:
        try:
            msg = json.loads(text)
        except ValueError:
            return
        if isinstance(msg, dict) and msg.get("t") == "room":
            was = self.in_lobby
            self.room = msg
            if was and not self.in_lobby:
                self.keys.clear()
                if not msg.get("lobby") and msg.get("lobby_end") == "close" and not msg.get("in_game"):
                    # the host closed the lobby without starting: nothing to play, and the
                    # host's menu is not for this screen
                    self.error = "o dono da sala fechou o lobby"
                    self.want_leave = True   # the menu's thread leaves (it owns the devices)

    @property
    def in_lobby(self) -> bool:
        """The host's lobby is open and its game not running yet: this console shows its own
        guest lobby, and its buttons stay here (they never move the host's menu)."""
        r = self.room
        return bool(self.state == "playing" and r and r.get("lobby") and not r.get("in_game"))

    def people(self) -> list:
        return list((self.room or {}).get("people") or [])

    def me(self) -> dict:
        mid = (self.room or {}).get("me")
        return next((p for p in self.people() if p.get("id") == mid), {})

    def own_sha(self) -> str:
        """The host's game sha256 when this console could play it on its own: only over the
        direct link (the netplay needs the host's address) and before the game starts."""
        lb = (self.room or {}).get("lobby") or {}
        return str(lb.get("sha") or "") if (self.direct and self.direct_addr and self.in_lobby) else ""

    def ask_own(self) -> None:
        self.own_asked, self.own_answer = True, None
        self.send({"t": "room_own"})

    def seat(self, play: bool) -> None:
        """Play (the next free P2-P4) or watch, like the arrows on the guest's web page."""
        self.send({"t": "room_seat", "play": bool(play)})

    def _try_direct(self, msg: dict) -> None:
        """Try each address the host gave; the first that answers takes over from the hub."""
        try:
            port, key = int(msg.get("port") or 8090), str(msg.get("key") or "")
            for addr in [str(a) for a in (msg.get("addrs") or [])][:6]:
                try:
                    ws = self.direct_connect(addr, port, "/ws?play=" + key)
                except OSError:
                    continue
                self.direct_addr = addr
                self._direct = ws
                hub, self.ws = self.ws, ws
                try:
                    hub.close()
                except OSError:
                    pass
                return
        finally:
            self._trying = False

    def _picture(self, msg: bytes) -> None:
        res = self.view.feed(msg)
        if res is None:
            return
        what, seq, tc = res
        if what == "refresh":
            self.send({"t": "refresh"})
        self.send({"t": "ack", "seq": seq, "tc": tc, "ok": what == "ack"})

    @property
    def showing(self) -> bool:
        """True once the friend's picture is on this screen (the menu stops drawing)."""
        return (self.view is not None and self.view.frames > 0 and self.state == "playing"
                and not self.in_lobby)

    def send(self, msg: dict) -> None:
        if self.ws and not self.ws.closed:
            try:
                self.ws.send_text(json.dumps(msg))
            except OSError:
                self.ws.closed = True

    # -- this console's buttons -----------------------------------------------------------
    def _open_devices(self) -> None:
        if not os.path.isdir("/dev/input"):
            return
        for d in ui.list_devices():
            if d["name"].startswith("ScreenBridge") or ui.EV_KEY not in d["ev"] or not ui.is_gamepad(d):
                continue
            try:
                fd = os.open(d["path"], os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError:
                continue
            self.fds[fd] = d

    def _stick(self, fd, code, value) -> dict | None:
        info = self.fds[fd]["abs"].get(code)
        if not info:
            return None
        mn, mx = info[1], info[2]
        mid, half = (mn + mx) / 2, max(1, (mx - mn) / 2)
        v = max(-1.0, min(1.0, (value - mid) / half))
        if abs(v) < 0.12:
            v = 0.0
        return round(v, 3)

    def pump(self, timeout: float = 0.02) -> None:
        """Forward this console's input (called from the menu's loop while in pad mode)."""
        now = time.monotonic()
        if self.state == "playing" and now - self.last_ping > PING_EVERY:
            self.last_ping = now
            self.send({"t": "ping", "id": int(now * 1000)})
        if self.want_leave or (self.select_down and now - self.select_down >= HOLD_TO_LEAVE):
            self.leave()
            return
        if not self.fds:
            time.sleep(timeout)
            return
        r, _, _ = select.select(list(self.fds), [], [], timeout)
        size = ui.INPUT_EVENT.size
        sticks: dict = {}
        lobby = self.in_lobby
        if lobby and self.pressed:   # the lobby opened under a held button: let it go there
            for name in list(self.pressed):
                self._button(name, False)
        for fd in r:
            try:
                data = os.read(fd, size * 64)
            except OSError:
                continue
            for off in range(0, len(data) - size + 1, size):
                _s, _u, t, c, v = ui.INPUT_EVENT.unpack_from(data, off)
                if t == ui.EV_KEY and c in CODE_TO_PAD and v in (0, 1):
                    name = CODE_TO_PAD[c]
                    if name == "select":
                        self.select_down = time.monotonic() if v else 0.0
                    if lobby:
                        if v:
                            self.keys.append(name)
                    else:
                        self._button(name, bool(v))
                elif t == ui.EV_ABS and c in (ui.ABS_HAT0X, ui.ABS_HAT0Y):
                    if lobby:
                        if v:
                            pair = ("left", "right") if c == ui.ABS_HAT0X else ("up", "down")
                            self.keys.append(pair[1 if v > 0 else 0])
                    else:
                        self._hat(c, v)
                elif lobby:
                    continue
                elif t == ui.EV_ABS and c in STICKS:
                    val = self._stick(fd, c, v)
                    if val is not None:
                        stick, axis = STICKS[c]
                        sticks.setdefault(stick, dict(self.axes.get(stick, {"x": 0.0, "y": 0.0})))
                        sticks[stick][axis] = val
        for stick, xy in sticks.items():
            if self.axes.get(stick) != xy:
                self.axes[stick] = xy
                self.send({"t": "input", "kind": "pad", "stick": stick, "x": xy["x"], "y": xy["y"]})

    def _button(self, name: str, down: bool) -> None:
        if down == (name in self.pressed):
            return
        (self.pressed.add if down else self.pressed.discard)(name)
        self.send({"t": "input", "kind": "pad", "button": name, "action": "down" if down else "up"})

    def _hat(self, code: int, v: int) -> None:
        neg, pos = ("left", "right") if code == ui.ABS_HAT0X else ("up", "down")
        self._button(neg, v < 0)
        self._button(pos, v > 0)

    def leave(self) -> None:
        for name in list(self.pressed):
            self._button(name, False)
        self.state, self.done = "ended", True
        if self.ws:
            self.ws.close()
        for fd in self.fds:
            try:
                os.close(fd)
            except OSError:
                pass
        self.fds.clear()
