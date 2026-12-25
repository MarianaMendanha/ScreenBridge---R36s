"""ScreenBridge server: capture -> JPEG -> WebSocket, plus remote input.

Threads:
  * asyncio loop (main thread): HTTP, WebSocket clients, input, stats.
  * FramePump: capture + encode. ctypes releases the GIL inside libjpeg-turbo,
    so encoding never blocks the network loop.

Latency strategy:
  * Capture only when a viewer can accept a frame (ack-based flow control,
    at most `max_inflight` unacknowledged frames per client). No queues: a
    client that is behind always gets the *newest* frame, never a backlog.
  * Unchanged screens are not re-encoded or re-sent.
  * Nothing runs when nobody is watching; capture buffers are released after
    `idle_release_s` seconds.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import collections
import hashlib
import json
import logging
import mimetypes
import os
import secrets
import signal
import socket
import sys
import threading
import time
import zlib
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import __version__
from . import config as config_mod
from . import platforms
from . import settings_store
from .capture import create_source
from .input.manager import InputManager
from .input.simulated import PointerState
from .pairing import Pairing
from . import room as room_mod
from .audio import CODEC_OPUS, CODEC_PCM, MODES as AUDIO_MODES, AudioPump
from .streaming.encoder import create_encoder, scale_frame
from .streaming.delta import DeltaEncoder, build_message
from .streaming.rtc import RtcLib, RtcPeer
from .streaming.websocket import OP_TEXT, WebSocket, accept_key
from .streaming.window import FrameWindow
from .system import priority
from .system.discovery import local_ipv4_addresses, start_responder
from .system.metrics import Ewma, RateCounter, SystemMetrics

log = logging.getLogger("screenbridge")


# System services that serve on port 80 themselves when the user turns them on:
# ScreenBridge then stays on its own port only (it never takes 80 away from them).
PORT80_OWNERS = (
    ("/var/lib/archr/services/simplehttp.conf", "the Arch-R file manager (simple-http-server)"),
)


def port80_owner() -> str:
    for marker, name in PORT80_OWNERS:
        if os.path.exists(marker):
            return name
    return ""

SCALES = (1.0, 0.75, 0.5)
CABLE_LINKS = ("usb", "ethernet")  # viewers that get the sound as PCM instead of Opus
def qr_rows(text: str) -> list:
    """QR code as rows of "0"/"1" (the page draws it: no QR library in the browser)."""
    try:
        from .console_ui.qr import QrCode
        return ["".join("1" if m else "0" for m in row) for row in QrCode(text).modules]
    except Exception:  # noqa: BLE001 - too long for the small encoder: the link alone is enough
        return []


# Online room (room.py): what the owner's own pages may ask, and what a guest may send at all.
ROOM_OWNER_MESSAGES = frozenset(("room_status", "room_open", "room_connect", "room_invite", "room_kick", "room_order", "room_pin_new", "profile",
                                 "chat", "lobby_start"))
CHAT_MAX = 300          # characters in one message
CHAT_KEEP = 50          # messages a page gets when it joins
CHAT_BURST = 5          # messages in CHAT_WINDOW_S before the sender has to wait
CHAT_WINDOW_S = 5.0
GUEST_MESSAGES = frozenset(("ack", "ping", "start", "stop", "audio", "refresh", "hello"))
PING_AFTER_S = 5.0          # quiet viewer: send a protocol ping (browsers answer it themselves)
AUDIO_BACKLOG = 256 * 1024  # sound queued for a viewer that is not reading: stop adding


def tcp_dead_peer_limits(sock) -> None:
    """Let the kernel notice a vanished viewer in seconds, not ~15 minutes:
    keepalive probes when idle, and a limit on how long sent data may go
    unconfirmed (Linux). Best effort: options a system lacks are skipped."""
    opts = [(socket.SOL_SOCKET, getattr(socket, "SO_KEEPALIVE", None), 1),
            (socket.IPPROTO_TCP, getattr(socket, "TCP_KEEPIDLE", None), 10),
            (socket.IPPROTO_TCP, getattr(socket, "TCP_KEEPINTVL", None), 5),
            (socket.IPPROTO_TCP, getattr(socket, "TCP_KEEPCNT", None), 3),
            (socket.IPPROTO_TCP, getattr(socket, "TCP_USER_TIMEOUT", None), 20000)]
    for level, opt, val in opts:
        if opt is None:
            continue
        try:
            sock.setsockopt(level, opt, val)
        except OSError:
            pass


class EncodedFrame:
    """One captured frame: the patches that make it up (streaming/delta.py).
    The bytes sent depend on what each viewer already shows (`base`)."""
    __slots__ = ("seq", "patches", "width", "height", "t_capture", "capture_ms", "encode_ms", "flags", "_msgs")

    def __init__(self, seq, patches, width, height, t_capture, capture_ms=0.0, encode_ms=0.0, flags=0):
        self.seq, self.patches, self.width, self.height = seq, patches, width, height
        self.t_capture, self.capture_ms, self.encode_ms, self.flags = t_capture, capture_ms, encode_ms, flags
        self._msgs = {}

    def message(self, base: int) -> bytes:
        m = self._msgs.get(base)
        if m is None:
            m = build_message(self.patches, base, self.seq, self.t_capture, self.capture_ms, self.encode_ms,
                              self.width, self.height, self.flags)
            if len(self._msgs) > 8:
                self._msgs.clear()
            self._msgs[base] = m
        return m


class Settings:
    def __init__(self, cfg):
        self.fps = cfg.getint("stream", "fps")
        self.quality = cfg.getint("stream", "quality")
        self.scale = cfg.getfloat("stream", "scale")
        self.subsampling = cfg.get("stream", "subsampling")
        self.max_inflight = cfg.getint("stream", "max_inflight")
        self.delta = cfg.getbool("stream", "delta")
        self.audio = cfg.get("audio", "mode")
        self.sanitize()

    def sanitize(self):
        self.fps = int(min(60, max(1, self.fps)))
        self.quality = int(min(95, max(10, self.quality)))
        self.scale = min(SCALES, key=lambda s: abs(s - float(self.scale)))
        if self.subsampling not in ("420", "422", "444"):
            self.subsampling = "420"
        self.max_inflight = int(min(4, max(1, self.max_inflight)))
        if self.audio not in AUDIO_MODES:
            self.audio = "console"

    def update(self, d: dict):
        for k in ("fps", "quality", "scale", "subsampling", "max_inflight"):
            if k in d:
                try:
                    setattr(self, k, type(getattr(self, k))(d[k]))
                except (TypeError, ValueError):
                    pass
        if "delta" in d:
            self.delta = d["delta"] in (True, 1, "1", "true", "on")
        if "audio" in d:
            self.audio = str(d["audio"])
        self.sanitize()

    def as_dict(self):
        return {"fps": self.fps, "quality": self.quality, "scale": self.scale,
                "subsampling": self.subsampling, "max_inflight": self.max_inflight, "delta": self.delta,
                "audio": self.audio}


def ua_device(ua: str) -> str:
    ua_l = (ua or "").lower()
    return ("iPad" if "ipad" in ua_l else "iPhone" if "iphone" in ua_l else "Android" if "android" in ua_l
            else "Mac/iPad" if "macintosh" in ua_l else "Windows" if "windows" in ua_l
            else "Linux" if "linux" in ua_l else "")


class SavesFailed(Exception):
    pass


class Client:
    _ids = 0

    def __init__(self, ws: WebSocket, addr):
        Client._ids += 1
        self.id = f"c{Client._ids}"
        self.ws, self.addr = ws, addr
        self.streaming = False
        self.inflight = 0
        self.link = {"kind": "other", "label": "Rede"}
        self.pending: EncodedFrame | None = None
        self.last_seq = -1      # newest frame sent
        self.acked = -1         # newest frame the viewer confirmed showing
        self.need_all = True    # next frame: send every patch (viewer has no picture yet)
        self.unreliable = False  # frames over a channel that may lose them (WebRTC)
        self.rtc: RtcPeer | None = None
        self.unacked = collections.deque()  # (seq, time sent) of frames not confirmed yet
        self.win: FrameWindow | None = None  # a room guest's own frame window (streaming/window.py)
        self.last_send = 0.0
        self.sent = RateCounter()
        self.e2e = Ewma(0.15)
        self.decode = Ewma(0.15)
        self.kind = "web"
        self.audio = 0          # codec this viewer plays the console sound in (0 = none)
        self.authed = True      # False while the console's PIN is on and this viewer has not typed it
        self.key = ""           # device key the viewer connected with (PIN pairing)
        self.local = False      # from the console itself (menu, tests): never asked for the PIN
        self.ip = str(addr[0]) if addr else ""
        if self.ip.startswith("::ffff:"):
            self.ip = self.ip[7:]
        self.device = ""        # "iPad", "Windows"… (browser) or the name it paired with
        self.since = time.time()
        self.sid = ""           # page session id (hello): the same page reconnecting replaces its old link
        self.local_ip = ""      # console address this viewer reached (gone = cable unplugged/new DHCP lease)
        now = time.monotonic()
        self.last_rx = now      # last message from the viewer
        self.ack_wait = 0.0     # first frame sent since the last ack (0 = none waiting)
        self.last_ping = 0.0
        self.dropped = ""       # why the console dropped this viewer (empty = still here)
        # online room (room.py): a guest came through the public link (guest port)
        self.guest = False
        self.gkey = ""          # the guest's key (typed the room PIN once)
        self.friend = ""        # a friend's console that came with a play key (friends.py)
        self.player = 0         # the player a guest plays (2..4; 0 = watches only)
        self.watch = False      # the guest chose to watch (the lobby's "down" arrow)
        self.live = False       # this page takes the picture from Cloudflare (live.py), not from here
        self.nick = ""
        self.avatar: dict = {}
        self.joined = 0.0
        self.chat_times = collections.deque()  # when this page sent its last chat messages

    def heard(self) -> float:
        """When the viewer was last heard from (any message, protocol pongs too)."""
        return max(self.last_rx, getattr(self.ws, "last_rx", 0.0))


class FramePump(threading.Thread):
    def __init__(self, app: "App"):
        super().__init__(name="frame-pump", daemon=True)
        self.app = app
        self.stop_flag = False
        self.source = None
        self.encoder = None
        self.seq = 0
        self.last_crc = None
        self.idle_since = time.monotonic()
        self.cap_rate = RateCounter()
        self.capture_ms = Ewma()
        self.encode_ms = Ewma()
        self.frame_kb = Ewma()
        self.area = Ewma(0.1)   # share of the screen re-encoded per frame
        self.delta = DeltaEncoder()
        self.skipped = 0
        self.error: str | None = None
        self.info: dict = {}
        self.next_t = time.monotonic()
        self.last_grab = 0.0
        self.last_sid = 0       # buffer on screen at the last poll (DRM page flips)
        self.flip_seen = -9.0   # when the game last flipped buffers
        self.tokens = 1.0       # captures we may take now (flip pacing budget)
        self.tok_t = 0.0
        self.flip_paced = False

    POLL_S = 0.002

    def pace(self, fps: int) -> None:
        """Wait for the moment to capture.

        Games that page-flip (double/triple buffering, as most emulators do on
        KMS) are captured right after a flip, once at least one frame interval
        has passed: each capture is one whole new game frame and they keep the
        game's own rhythm. Capturing on a free-running timer instead sampled the
        game at a drifting phase, so frames came uneven (some twice, some
        skipped) and 3D games looked choppy. Without flips (single buffer,
        fbdev, synthetic): a steady timer, as before.

        The rate limit is a budget, not a fixed gap: captures are earned at
        `fps` per second (up to 1.5 banked), and a new flip is taken as soon as
        one is available. A fixed minimum gap of one interval missed frames
        whose spacing is a little under it: the R36S panel runs at 78 Hz, so a
        30 fps game holds each picture for 25.6 ms; with a 27 ms gap every
        second picture was missed and the stream ran at 19 fps.
        """
        interval = 1.0 / fps
        scan = getattr(self.source, "scanout_id", None)
        if scan is None:
            now = time.monotonic()
            if self.next_t > now:
                time.sleep(self.next_t - now)
            now = time.monotonic()
            self.next_t = self.next_t + interval if now - self.next_t < interval else now + interval
            return
        new_flip = False
        while not self.stop_flag and self.app.demand.is_set():
            sid = scan()
            now = time.monotonic()
            self.tokens = min(1.5, self.tokens + (now - self.tok_t) * fps)
            self.tok_t = now
            if sid and sid != self.last_sid:
                if self.last_sid:
                    self.flip_seen = now
                    if self.tokens >= 1.0:
                        new_flip = True
                self.last_sid = sid
            if now - self.flip_seen < 1.0:  # the game is flipping: follow it
                # (no flip for 250 ms = screen not changing; capture anyway, unchanged frames are skipped)
                if new_flip or now - self.last_grab > 0.25:
                    self.flip_paced = True
                    self.next_t = now + interval
                    break
            elif now >= self.next_t:
                self.flip_paced = False
                self.next_t = self.next_t + interval if now - self.next_t < interval else now + interval
                break
            time.sleep(self._idle_wait(now, fps))
        self.last_grab = time.monotonic()
        self.tokens = max(0.0, self.tokens - 1.0)

    def _idle_wait(self, now: float, fps: int) -> float:
        """How long the pace loop may sleep before looking at the screen again.

        While following a game's flips with less than one capture in the
        budget, no flip can be taken until the budget refills (or the 250 ms
        fallback is due), and a flip seen meanwhile would only be noted, not
        captured. So sleep until one poll before that moment instead of
        waking every 2 ms: no capture comes later after the game's flip, with
        a fraction of the wake-ups (each one an ioctl and a turn of Python that competes
        with the network loop for the interpreter)."""
        if now - self.flip_seen >= 1.0 or self.tokens >= 1.0:
            return self.POLL_S
        until = min((1.0 - self.tokens) / fps, self.last_grab + 0.25 - now) - self.POLL_S
        return min(max(self.POLL_S, until), 0.1)

    def refund(self):
        """A capture that brought nothing new costs no budget.

        Some games flip on every panel refresh (78 Hz on the R36S) while the
        picture changes only at 30 fps, so half the flips show the same
        picture. Charging those against the fps cap spent it on duplicates
        and the stream ran at ~10 fps. Half is refunded, so the next flip is
        taken but copies never exceed twice the fps cap (each copy is CPU
        the game could use).
        """
        if self.flip_paced:
            self.tokens = min(1.5, self.tokens + 0.5)

    def _ensure_open(self) -> bool:
        if self.source is not None:
            return True
        try:
            if self.encoder is None:
                self.encoder = create_encoder(self.app.cfg.get("stream", "encoder"))
            self.source = create_source(self.app.cfg, self.app.pointer)
            self.info = self.source.describe()
            self.info["encoder"] = self.encoder.name
            self.error = None
            self.last_crc = None
            return True
        except Exception as e:  # noqa: BLE001
            self.error = str(e)
            log.error("capture/encoder init failed: %s", e)
            self.app.loop.call_soon_threadsafe(self.app.broadcast_json, {"t": "error", "msg": self.error})
            return False

    def _release(self):
        if self.source is not None:
            log.info("no viewers: releasing capture source")
            try:
                self.source.close()
            finally:
                self.source = None
            close = getattr(self.encoder, "close", None)
            if close is not None:  # hardware encoder contexts: memory back while nobody watches
                try:
                    close()
                except OSError:
                    pass

    def run(self):
        app = self.app
        skip_unchanged = app.cfg.getbool("capture", "skip_unchanged")
        idle_release = app.cfg.getfloat("stream", "idle_release_s")
        while not self.stop_flag:
            if not app.demand.wait(0.25):
                if self.source is not None and time.monotonic() - self.idle_since > idle_release \
                        and not app.any_streaming:
                    self._release()
                    app.wifi_ps.idle()  # nobody watching: put Wi-Fi power saving back
                continue
            self.idle_since = time.monotonic()
            if not self._ensure_open():
                time.sleep(2.0)
                continue
            s = app.settings
            self.pace(s.fps)
            if self.stop_flag or not app.demand.is_set():
                continue
            try:
                frame = self.source.grab()
            except Exception as e:  # noqa: BLE001 - e.g. mode change; reopen
                log.warning("grab failed: %s", e)
                self.error = str(e)
                self._release()
                time.sleep(0.5)
                continue
            self.capture_ms.add(frame.capture_ms)
            self.cap_rate.add()
            force = app.force_frame
            # With delta on, the strip comparison below already finds an
            # unchanged frame (encode() returns None); a CRC of the whole frame
            # first would read it once more for nothing. It still guards the
            # paths that encode without comparing (delta off, downscaling).
            if skip_unchanged and (not s.delta or s.scale < 0.999):
                crc = zlib.crc32(frame.data)
                if crc == self.last_crc and not force:
                    self.skipped += 1
                    self.refund()
                    continue
                self.last_crc = crc
            else:
                self.last_crc = None
            app.force_frame = False
            try:
                t0 = time.perf_counter()
                scaled = scale_frame(frame, s.scale)
                if force:
                    self.delta.reset()
                usable = getattr(self.encoder, "usable", None)
                align = self.encoder.align if usable and usable(scaled, s.subsampling) else None
                res = self.delta.encode(scaled, self.seq + 1,
                                        lambda f: self.encoder.encode(f, s.quality, s.subsampling), s.delta, align)
                enc_ms = (time.perf_counter() - t0) * 1000.0
            except Exception as e:  # noqa: BLE001
                self.error = f"encode failed: {e}"
                log.error(self.error)
                self.delta.reset()
                time.sleep(1.0)
                continue
            if res is None:  # no strip changed
                self.skipped += 1
                self.refund()
                continue
            patches, nbytes = res
            self.encode_ms.add(enc_ms)
            self.frame_kb.add(nbytes / 1024.0)
            self.area.add(self.delta.last_area)
            self.seq += 1
            ef = EncodedFrame(self.seq, patches, scaled.width, scaled.height, frame.t_capture,
                              frame.capture_ms, enc_ms, 1 if force else 0)
            self.info.update({"width": frame.width, "height": frame.height})
            app.loop.call_soon_threadsafe(app.publish, ef)
        self._release()


class App:
    def __init__(self, cfg):
        self.cfg = cfg
        self.settings = Settings(cfg)
        self.clients: dict[str, Client] = {}
        self.demand = threading.Event()
        self.force_frame = True
        self.any_streaming = False
        self.paused_game: str | None = None   # a game marked "Pausar o ScreenBridge" runs (gamepause.py)
        self.last_frame: EncodedFrame | None = None
        self.pointer = PointerState()
        self.input = InputManager(cfg, self.pointer)
        self.metrics = SystemMetrics()
        self.sys_sample: dict = {}
        self.token = cfg.get("server", "token")
        self.web_root = cfg.web_root().resolve()
        self.port = cfg.getint("server", "port")
        self.loop: asyncio.AbstractEventLoop | None = None
        self.pump = FramePump(self)
        self.audio = AudioPump(self._audio_packet, str(config_mod.PROJECT_ROOT / "config" / ".audio-muted"))
        self.pairing = Pairing(config_mod.PROJECT_ROOT / "config" / "pairing.json")
        self.room = room_mod.Room(config_mod.PROJECT_ROOT / "config" / "room.json")
        from .friends import Friends
        self.friends = Friends(config_mod.PROJECT_ROOT / "config" / "friends.json")
        from .presence import current_game
        self.friends.playing = current_game   # friends on the same network/Tailscale see the game
        self.start_presence(cfg)
        if sys.platform.startswith("linux"):   # "Pausar o ScreenBridge" while a chosen game runs
            from .gamepause import GamePause
            GamePause(self._game_pause_threadsafe).start()
        self.live = self.make_live(cfg)   # many spectators through Cloudflare (live.py), or None
        if sys.platform.startswith("linux"):  # "Convites dentro do jogo": the port's rule again after a reboot
            from . import ingame
            threading.Thread(target=ingame.boot, daemon=True).start()
        self.guest_port = cfg.getint("room", "guest_port") if cfg.get("room", "guest_port") else 0
        self.funnel = room_mod.Funnel(self.guest_port, cfg.get("room", "tailscale"), cfg.get("room", "public_url"))
        self.funnel_state: dict = {}
        self.in_game: bool | None = None  # None = cannot tell (not Linux)
        self.game_probe = room_mod.game_running
        self.auto_off = room_mod.AutoOff()   # closes the room once the host left the game
        self.funnel_next = 0.0               # next look at the Funnel (the menu may switch it too)
        self.funnel_busy = False
        self.room_closed_at = 0.0
        self.chat_log = collections.deque(maxlen=CHAT_KEEP)
        self.chat_seq = 0
        self.lobby: dict | None = None  # the console's lobby: {"game", "system", "min", "max"}
        self.lobby_go = False           # the owner's page pressed "start" (the console takes it)
        self.lobby_end = ""             # how the last lobby ended: "start" or "close"
        self.own_asks: dict = {}        # client id -> a friend's console asking to play on its own
        self.guest_calls: list = []     # a guest's friends it wants the host to invite ("via")
        self.lobby_slot: dict[str, int] = {}  # guest key -> player the owner left them on (kept across a reconnect)
        self.priority = {}
        self.stop_event: asyncio.Event | None = None
        self.restart_requested = False
        self.learn = None  # running "Detectar stylus" session (input/learn.py)
        # Devices that reached the server lately (shown on the console: tells
        # "the iPad never got here" (router blocking) from "it got here and failed")
        self.visitors = collections.OrderedDict()
        self.alt_port = 0  # also listening on port 80 when it is free
        self.alt_server = None
        # WebRTC offered when the library is there (the console package brings it) and not turned off
        self.rtc_lib = RtcLib.load() if cfg.get("stream", "webrtc") != "off" else None
        from .system.wifi import PowerSaveGuard
        self.wifi_ps = PowerSaveGuard(cfg.getbool("network", "wifi_powersave_off") and sys.platform.startswith("linux"))
        from .net.manager import ConnectionManager
        self.conn = ConnectionManager(
            cfg.get("network", "mode"),
            on_saved=lambda m: settings_store.apply_changes({"network": {"mode": m}}),
            creds=(cfg.get("network", "hotspot_name"), cfg.get("network", "hotspot_password")),
            on_creds=lambda n, p: settings_store.apply_changes(
                {"network": {"hotspot_name": n, "hotspot_password": p}}))

    # -- frame distribution ----------------------------------------------------
    def publish(self, ef: EncodedFrame):
        self.last_frame = ef
        viewers = 0
        for c in list(self.clients.values()):
            if not c.streaming:
                continue
            if c.live:   # its picture comes from Cloudflare: one copy for all of them
                viewers += 1
                continue
            if c.inflight < self.window(c):
                self._send_frame(c, ef)
            else:
                c.pending = ef  # newest wins; older pending frame is dropped
        if self.live is not None:
            self.live.viewers = viewers
            self.live.offer(ef)
        self.update_demand()

    def _send_frame(self, c: Client, ef: EncodedFrame):
        if ef.seq <= c.last_seq:
            return
        if c.ws.buffered() > 512 * 1024:  # socket congested: keep only newest
            c.pending = ef
            return
        # What the viewer already shows: everything sent (in-order, reliable
        # WebSocket), or only what it confirmed (WebRTC may lose frames).
        base = -1 if c.need_all else (c.acked if c.unreliable else c.last_seq)
        data = ef.message(base)
        sent = False
        if c.unreliable and c.rtc is not None:
            if c.rtc.buffered() > 256 * 1024:  # the channel is backed up: keep only newest
                c.pending = ef
                return
            sent = c.rtc.send(data)
        if not sent:  # WebSocket (also for a frame too big for the data channel)
            try:
                c.ws.send_binary(data)
            except Exception:
                return
        c.need_all = False
        c.last_seq = ef.seq
        c.inflight += 1
        c.last_send = time.monotonic()
        if not c.ack_wait:
            c.ack_wait = c.last_send
        c.unacked.append((ef.seq, c.last_send))
        if c.win is not None:
            c.win.on_send(ef.seq, c.last_send, c.inflight)
        c.sent.add(len(data))

    def window(self, c: Client) -> int:
        """Frames this viewer may have unconfirmed: the setting, or a room guest's own window."""
        return c.win.limit() if c.win is not None else self.settings.max_inflight

    def update_audio(self):
        codecs = set() if self.paused_game else {c.audio for c in self.clients.values() if c.streaming and c.audio}
        self.audio.configure(self.settings.audio, codecs)

    def _audio_packet(self, codec: int, data: bytes):  # audio thread -> loop
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self._send_audio, codec, data)

    def _send_audio(self, codec: int, data: bytes):
        for c in list(self.clients.values()):
            if c.streaming and (c.audio == codec or (codec == CODEC_PCM and self.audio.opus_failed)):
                if c.ws.buffered() > AUDIO_BACKLOG:  # not reading (gone?): no endless pile of sound
                    continue
                try:
                    c.ws.send_binary(data)
                except Exception:  # noqa: BLE001 - viewer gone
                    pass

    def update_demand(self):
        # a marked game runs: nobody counts as watching, so the capture and the encoder rest
        streaming = [] if self.paused_game else [c for c in self.clients.values() if c.streaming]
        self.any_streaming = bool(streaming)
        if any(c.inflight < self.window(c) for c in streaming):
            self.demand.set()
        else:
            self.demand.clear()

    # -- messaging -------------------------------------------------------------
    def broadcast_json(self, obj):
        data = json.dumps(obj)
        for c in list(self.clients.values()):
            if not c.authed:
                continue
            try:
                c.ws.send_text(data)
            except Exception:
                pass

    def saw_visitor(self, writer, kind: str, ua: str = "") -> None:
        peer = writer.get_extra_info("peername") or ("?",)
        ip = str(peer[0])
        if ip.startswith("::ffff:"):
            ip = ip[7:]
        if ip.startswith("127.") or ip == "::1":
            return  # the console's own menu
        dev = ua_device(ua)
        old = self.visitors.pop(ip, {})
        self.visitors[ip] = {"ip": ip, "kind": kind if kind != "http" or old.get("kind") != "ws" else "ws",
                             "device": dev or old.get("device", ""), "t": time.time()}
        while len(self.visitors) > 8:
            self.visitors.popitem(last=False)

    def visitors_list(self) -> list:
        now = time.time()
        return [dict(v, ago=round(now - v["t"])) for v in reversed(list(self.visitors.values()))]

    def info(self) -> dict:
        lf = self.last_frame
        cap = dict(self.pump.info)
        w, h = cap.get("width", 640), cap.get("height", 480)
        rot = self.cfg.get("capture", "rotation")
        rotation = (90 if h > w else 0) if rot == "auto" else int(rot)
        return {
            "t": "hello", "server": "ScreenBridge", "version": __version__,
            "name": self.cfg.get("server", "name"), "hostname": socket.gethostname(),
            "port": self.port, "urls": [f"http://{ip}:{self.port}/" for ip in self.split_ips()[0]],
            "tailscale_urls": [f"http://{ip}:{self.port}/" for ip in self.split_ips()[1]],
            "connection": {"mode": self.conn.active_mode(), "extra_ips": self.conn.extra_ips(),
                           **self.conn.hotspot_info()},
            "display": {"width": w, "height": h, "rotation": rotation},
            "settings": self.settings.as_dict(), "capture": cap, "capture_error": self.pump.error,
            "input": self.input.capabilities(), "clients": len(self.clients),
            "token_required": bool(self.token), "last_frame": lf.seq if lf else None,
            "ui": settings_store.current_ui(config_mod.load()),
            "visitors": self.visitors_list(), "alt_port": self.alt_port,
            "webrtc": self.rtc_lib is not None,
            "audio": self.audio.available,
            "pin_required": self.pairing.enabled,
            "viewers": self.viewers(),
            "saves": True,  # /api/saves (copy game saves to the PC/iPad and back)
            # The console menu waits for one of these before it opens a 2P game: RetroArch
            # only sees a virtual pad that already exists when it starts.
            "room_on": self.funnel_state.get("on") if "on" in self.funnel_state else None,
            "room_players": [{"player": c.player, "nick": c.nick or "Convidado"}
                             for c in self.guests() if c.player],
        }

    def split_ips(self) -> tuple:
        from .net.links import split_tailscale
        return split_tailscale(local_ipv4_addresses(self.conn.prefer()) + self.conn.extra_ips())

    def viewers(self) -> list:
        """PCs/iPads connected now (for the console's "Aparelhos" screen)."""
        return [{"id": c.id, "device": c.device or "Navegador", "ip": c.ip, "since": int(c.since),
                 "watching": c.streaming, "pin": c.authed, "app": c.kind == "desktop", "guest": bool(c.guest),
                 "friend": bool(c.friend), "player": c.player or 0, "nick": c.nick or ""}
                for c in self.clients.values() if not c.local]

    def disconnect_viewer(self, cid: str) -> bool:
        """The console menu dropped this PC/iPad. The page is told, then the link is cut,
        so it does not open itself again a moment later."""
        c = self.clients.get(str(cid))
        if c is None or c.local:
            return False
        if c.guest:
            self.kick(c)
            return True
        try:
            c.ws.send_text(json.dumps({"t": "bye", "why": "kicked"}))
        except Exception:  # noqa: BLE001
            pass
        if self.loop is not None:
            self.loop.call_later(0.3, self.drop, c, "desconectado no console")
        else:
            self.drop(c, "desconectado no console")
        return True

    def pin_info(self, **extra) -> dict:
        """What a viewer that has not typed the PIN gets: enough to ask for it."""
        return {"t": "pin", "server": "ScreenBridge", "version": __version__,
                "name": self.cfg.get("server", "name"), "hostname": socket.gethostname(),
                "pin_required": True, "wait": self.pairing.wait_s(), **extra}

    @staticmethod
    def is_local(writer) -> bool:
        peer = writer.get_extra_info("peername") or ("",)
        return str(peer[0]) in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def trusted(self, writer, key: str | None) -> bool:
        if self.is_local(writer):
            return True
        self.pairing.reload()  # a stat(): the console menu may have just changed it
        return self.pairing.allowed(key)

    def lock_out(self, c: Client):
        """PIN turned on or changed: this viewer has to type it (again)."""
        if c.streaming:
            self.handle_message(c, {"t": "stop"})
        c.authed = False
        self.rtc_stop(c)
        c.audio = 0
        self.input.release_client(c.id)
        self.update_demand()
        self.update_audio()
        c.ws.send_text(json.dumps(self.pin_info()))

    def handle_message(self, c: Client, msg: dict):
        t = msg.get("t")
        c.last_rx = time.monotonic()
        if getattr(c, "guest", False):
            if not self.guest_message(c, msg):
                return
        elif t in ROOM_OWNER_MESSAGES and c.authed:
            self.room_owner_message(c, msg)
            return
        if not c.authed:
            if t == "pair":
                self.pair(c, msg)
            elif t == "ping":
                c.ws.send_text(json.dumps({"t": "pong", "id": msg.get("id"), "ts": time.monotonic() * 1000.0}))
            elif t == "hello":
                c.ws.send_text(json.dumps(self.pin_info()))
            return  # nothing else until the PIN is typed
        if t == "ack":
            seq = msg.get("seq")
            c.ack_wait = 0.0
            if isinstance(seq, int):
                if seq > c.acked and msg.get("ok", True):
                    c.acked = seq
                if c.win is not None:
                    dms = msg.get("decode_ms")
                    c.win.on_ack(seq, time.monotonic(), dms / 1000.0 if isinstance(dms, (int, float)) else 0.0)
                # frames sent before this one and never confirmed were lost (WebRTC drops, never resends)
                while c.unacked and c.unacked[0][0] <= seq:
                    c.unacked.popleft()
                c.inflight = len(c.unacked)
            else:
                c.inflight = max(0, c.inflight - 1)
            tc = msg.get("tc")
            if isinstance(tc, (int, float)):
                c.e2e.add(time.monotonic() * 1000.0 - tc)
            if isinstance(msg.get("decode_ms"), (int, float)):
                c.decode.add(msg["decode_ms"])
            if c.pending is not None and c.inflight < self.window(c):
                ef, c.pending = c.pending, None
                self._send_frame(c, ef)
            self.update_demand()
        elif t == "input":
            self.input.handle(c.id, msg)
        elif t == "players":  # local multiplayer: which players this page's controls are
            self.broadcast_json(self.input.players_msg(c.id, msg, label=c.device))
        elif t == "ping":
            c.ws.send_text(json.dumps({"t": "pong", "id": msg.get("id"), "ts": time.monotonic() * 1000.0}))
        elif t == "start":
            if not self.any_streaming and self.loop:  # first viewer: Wi-Fi power saving off (subprocess: off-loop)
                self.loop.run_in_executor(None, self.wifi_ps.watching)
            c.streaming = True
            c.ack_wait = 0.0
            c.need_all = True
            self.force_frame = True
            if self.last_frame is not None and c.inflight < self.window(c) and not c.live and not self.paused_game:
                self._send_frame(c, self.last_frame)
            if self.paused_game:
                c.ws.send_text(json.dumps({"t": "game_pause", "game": self.paused_game}))
            self.update_demand()
            self.update_audio()
        elif t == "audio":  # this viewer plays the sound ("opus" / "pcm") or not
            c.audio = {"opus": CODEC_OPUS, "pcm": CODEC_PCM}.get(msg.get("codec"), 0)
            if c.audio == CODEC_OPUS and c.link.get("kind") in CABLE_LINKS:
                # Over a cable 1.5 Mbit/s of raw sound is nothing, and the
                # console skips the Opus encoder (~5% of a core). Every viewer
                # plays PCM (no decoder either, so no added delay).
                c.audio = CODEC_PCM
            self.update_audio()
        elif t == "stop":
            c.streaming = False
            c.ack_wait = 0.0
            c.pending = None
            c.inflight = 0
            c.unacked.clear()
            self.update_demand()
            self.update_audio()
        elif t == "rtc_start":
            self.rtc_start(c)
        elif t == "rtc_answer" and c.rtc is not None:
            c.rtc.answer(str(msg.get("sdp", "")))
        elif t == "rtc_cand" and c.rtc is not None:
            c.rtc.add_candidate(str(msg.get("cand", "")), msg.get("mid"))
        elif t == "rtc_stop":
            self.rtc_stop(c)
        elif t == "refresh":  # the viewer lost track of the picture: send all of it again
            c.need_all = True
            c.acked = -1
        elif t == "settings":
            self.settings.update(msg)
            self.force_frame = True
            self.update_demand()
            self.update_audio()
            self.broadcast_json({"t": "settings", **self.settings.as_dict()})
        elif t == "hello":
            c.kind = str(msg.get("client", "web"))[:16]
            sid = msg.get("sid")
            if isinstance(sid, str) and sid:
                c.sid = sid[:64]
                for o in list(self.clients.values()):  # the same page reconnected: its old link is dead
                    if o is not c and o.sid == c.sid:
                        self.drop(o, "a mesma página reconectou")
            c.ws.send_text(json.dumps(self.hello_for(c)))
            if c.authed and (c.sid or not c.local):
                self.chat_history(c)

    def hello_for(self, c: Client) -> dict:
        if c.guest:
            return self.guest_info(c)
        return {**self.info(), "link": c.link, "room": {"guests": self.guest_port > 0}}

    # -- online room -------------------------------------------------------------------
    # A guest is a connection on the guest port (only Tailscale Funnel reaches it).
    # It types the room PIN once, plays one virtual pad (P2..P4) and nothing else:
    # no settings, no saves, no touch/mouse, not the console's own pad (P1), and its
    # buttons count only while a game runs (the console's menus belong to the owner).
    def guest_message(self, c: Client, msg: dict) -> bool:
        """A guest's message; True = let the usual handler take it (it is harmless)."""
        t = msg.get("t")
        if not c.authed:
            if t == "room_join":
                self.guest_join(c, msg)
            elif t == "ping":
                c.ws.send_text(json.dumps({"t": "pong", "id": msg.get("id"), "ts": time.monotonic() * 1000.0}))
            elif t == "hello":
                c.ws.send_text(json.dumps(self.join_info()))
            return False
        if t == "input":
            if msg.get("kind") == "pad" and c.player and self.guest_can_play():
                self.input.handle(c.id, {**msg, "player": c.player})
            return False
        if t == "profile":
            self.set_profile(c, msg)
            return False
        if t == "chat":
            self.chat(c, msg)
            return False
        if t == "room_seat":  # the guest's arrows: up = play (a free P2-P4), down = watch
            self.seat_guest(c, bool(msg.get("play")))
            return False
        if t == "room_call":  # a guest asks the host to invite the guest's own friend
            fid = str(msg.get("friend") or "")[:64]
            if c.friend and fid and self.lobby and len(self.guest_calls) < 8:
                self.guest_calls.append({"via": c.friend, "by": c.nick or "Amigo", "friend": fid,
                                         "nick": str(msg.get("nick") or "Amigo")[:24]})
            return False
        if t == "room_own":   # a friend's console with the same file: "jogar no meu console"
            if c.friend and self.lobby and self.lobby.get("sha"):
                self.own_asks[c.id] = {"id": c.id, "friend": c.friend, "nick": c.nick or "Amigo",
                                       "t": time.time()}
            return False
        if t in ("live_on", "live_off"):   # the page watches through Cloudflare, or stopped
            if t == "live_on" and self.watches_live(c) and self.live is not None and self.live.state == "live":
                c.live = True
                self.live.key_now()
                c.pending, c.inflight = None, 0
                c.unacked.clear()
                self.force_frame = True
                self.update_demand()
            elif c.live or t == "live_off":
                self.leave_live(c)
            return False
        if t == "room_leave":
            c.authed = False
            self.input.release_held(c.id)
            self.drop(c, "saiu da sala")
            self.broadcast_room()
            return False
        return t in GUEST_MESSAGES

    def guest_can_play(self) -> bool:
        if self.cfg.get("room", "guest_input") == "always":
            return True
        return self.in_game is not False

    def guests(self, but: Client | None = None) -> list:
        return [o for o in self.clients.values() if o.guest and o.authed and o is not but and not o.dropped]

    def join_info(self, **extra) -> dict:
        """What a guest that has not typed the room PIN gets."""
        full = len(self.guests()) >= max(1, self.cfg.getint("room", "max_guests"))
        return {"t": "room_join", "server": "ScreenBridge", "version": __version__,
                "name": self.cfg.get("server", "name"), "wait": self.room.wait_s(), "full": full, **extra}

    def guest_join(self, c: Client, msg: dict):
        nick = room_mod.clean_nick(msg.get("nick"))
        if not nick:
            c.ws.send_text(json.dumps(self.join_info(error="nick")))
            return
        if len(self.guests(c)) >= max(1, self.cfg.getint("room", "max_guests")):
            c.ws.send_text(json.dumps(self.join_info(error="full")))
            return
        result, val = self.room.join(str(msg.get("invite", ""))[:64], str(msg.get("pin", "")), nick, c.ip)
        if result == "ok":
            log.info("guest %s (%s) joined the room", c.id, nick)
            c.ws.send_text(json.dumps({"t": "room_joined", "key": val}))
            self.admit_guest(c, val, msg)
        elif result == "invite":
            c.ws.send_text(json.dumps(self.join_info(error="invite")))
        elif result == "wait":
            c.ws.send_text(json.dumps(self.join_info(error="wait", wait=val)))
        else:
            c.ws.send_text(json.dumps(self.join_info(error="wrong", left=val)))

    def admit_guest(self, c: Client, gkey: str, profile: dict | None = None):
        for o in list(self.clients.values()):  # the same guest's old link (page reloaded, Wi-Fi blip)
            if o is not c and o.guest and o.gkey == gkey:
                self.drop(o, "o mesmo convidado reconectou")
        c.gkey, c.authed, c.joined = gkey, True, time.time()
        if profile:
            self.apply_profile(c, profile)
        if not c.nick:
            c.nick = (self.room.data["guests"].get(room_mod._hash(gkey)) or {}).get("nick") or "Convidado"
        if not gkey.startswith("friend:"):
            self.room.seen(gkey, c.nick)
        self.assign_player(c)
        c.ws.send_text(json.dumps(self.guest_info(c)))
        self.broadcast_room()
        self.chat_history(c)

    def free_players(self, c: Client | None = None) -> list:
        """P2..P4 that no guest has and no page of the owner's says it plays (a friend's console
        never takes a controller someone is holding)."""
        taken = {o.player for o in self.guests(c)} | set(self.input.claimed())
        return [p for p in range(2, self.input.max_players + 1) if p not in taken]

    def assign_player(self, c: Client):
        """The slot the owner left this guest on, or the first player nobody else has."""
        top = self.input.max_players
        taken = {o.player for o in self.guests(c)}
        if c.friend:   # a console only sends buttons: never share a player with a page
            taken |= set(self.input.claimed())
        want = self.lobby_slot.get(c.gkey, 0)
        if not (2 <= want <= top and want not in taken):
            free = [p for p in range(2, top + 1) if p not in taken]
            if not free:
                c.player = 0  # watches and chats
                self.lobby_slot[c.gkey] = 0
                return
            claimed = self.input.claimed()
            want = ([p for p in free if p not in claimed] or free)[0]
        c.player = want
        self.lobby_slot[c.gkey] = want
        self.input.players_msg(c.id, {"use": [c.player]}, label=c.nick or "Convidado")
        self.broadcast_json(self.input.players_state())

    def guest_queue(self) -> list:
        """Guests in lobby order: P2, then P3, then P4, then whoever is watching."""
        def key(o: Client):
            return (0 if o.player else 1, o.player or 99, o.joined or o.since)
        return sorted(self.guests(), key=key)

    def move_lobby(self, guest_id: str, direction: int) -> None:
        """Move one guest up or down the queue. The first seats are P2, P3 and P4;
        anyone past the last pad watches."""
        if direction not in (-1, 1):
            return
        order = self.guest_queue()
        ids = [o.id for o in order]
        if guest_id not in ids:
            return
        i = ids.index(guest_id)
        j = i + direction
        if j < 0 or j >= len(order):
            return
        order[i], order[j] = order[j], order[i]
        slots = list(range(2, self.input.max_players + 1))
        changes = []
        for n, o in enumerate(order):
            new = slots[n] if n < len(slots) else 0
            if o.player != new:
                changes.append((o, new))
        for o, _new in changes:
            self.input.release_held(o.id)
            self.input.players_msg(o.id, {"use": []}, label=o.nick or "Convidado")
        for o, new in changes:
            o.player = new
            self.lobby_slot[o.gkey] = new
            if new:
                self.input.players_msg(o.id, {"use": [new]}, label=o.nick or "Convidado")
            try:
                o.ws.send_text(json.dumps({"t": "room_player", "player": new}))
            except Exception:  # noqa: BLE001
                pass
        if changes:
            self.broadcast_json(self.input.players_state())
        self.broadcast_room()

    def fill_seats(self) -> bool:
        """A pad nobody holds goes to the first guest in line who wants to play (not one who
        chose to watch, not a friend's console). -> True when someone moved up."""
        moved = False
        while True:
            free = self.free_players()
            waiting = [o for o in self.guest_queue() if not o.player and not o.watch and not o.friend and o.authed]
            if not free or not waiting:
                return moved
            o, new = waiting[0], free[0]
            o.player = new
            self.lobby_slot[o.gkey] = new
            self.input.players_msg(o.id, {"use": [new]}, label=o.nick or "Convidado")
            try:
                o.ws.send_text(json.dumps({"t": "room_player", "player": new}))
            except Exception:  # noqa: BLE001
                pass
            self.broadcast_json(self.input.players_state())
            moved = True

    def seat_guest(self, c: Client, play: bool) -> None:
        """A guest picks playing or watching. Nobody else changes seat: a pad in use keeps its
        number, so the game never swaps who controls whom."""
        c.watch = not play
        new = c.player
        if play and not c.player:
            free = self.free_players(c)
            new = free[0] if free else 0
        elif not play:
            new = 0
        if new == c.player:
            self.broadcast_room()
            return
        self.input.release_held(c.id)
        self.input.players_msg(c.id, {"use": [new] if new else []}, label=c.nick or "Convidado")
        c.player = new
        self.lobby_slot[c.gkey] = new
        try:
            c.ws.send_text(json.dumps({"t": "room_player", "player": new}))
        except Exception:  # noqa: BLE001
            pass
        self.broadcast_json(self.input.players_state())
        self.broadcast_room()

    # -- "Pausar o ScreenBridge" while a chosen game runs (gamepause.py) ----------------------
    def _game_pause_threadsafe(self, name: str | None) -> None:   # gamepause thread -> loop
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.set_game_pause, name)
        else:
            self.paused_game = name

    def set_game_pause(self, name: str | None) -> None:
        if name == self.paused_game:
            return
        log.info("game %s: ScreenBridge picture and sound %s", name or self.paused_game,
                 "paused" if name else "back")
        self.paused_game = name
        if not name:
            self.force_frame = True
            for c in self.clients.values():
                c.need_all = True
        self.broadcast_json({"t": "game_pause", "game": name or ""})
        self.update_demand()
        self.update_audio()

    def start_presence(self, cfg) -> None:
        """'Mostrar o que estou jogando' while a game runs (presence.py; off unless turned on)."""
        url = config_mod.hub_url(cfg)
        if not url or not sys.platform.startswith("linux"):
            return
        from .cloud import Cloud
        from .presence import Presence
        path = config_mod.PROJECT_ROOT / "config" / "cloud.json"

        def cloud():
            # only a console the menu already registered (the server never registers one)
            cl = Cloud(url, path, nick=self.friends.me.get("nick") or "Console")
            return cl if cl._load().get("token") else None
        Presence(self.friends, cloud).start()

    # -- a friend's invitation, answered from the owner's page (client/web/invites.js) -------
    def room_link(self) -> dict:
        """A guest link + PIN for the console's screen (the same as the owner page's invite)."""
        if not self.guest_port:
            return {"ok": False, "error": "Sala desligada na configuração"}
        st = self.funnel.status()
        self.funnel_state = {**self.funnel_state, **st}
        url = st.get("url") or ""
        if not url or not st.get("on"):
            return {"ok": False, "on": bool(st.get("on")), "error": st.get("error") or "A Sala está desligada"}
        token, exp = self.room.new_invite(self.cfg.getfloat("room", "invite_hours") or 24.0)
        return {"ok": True, "url": f"{url}#sala={token}", "pin": self.room.pin, "exp": exp}

    def friend_calls(self) -> list:
        try:
            d = self.friends.reload()
        except OSError:
            return []
        return [{"fid": fid, "nick": c.get("nick", "Amigo"), "t": c.get("t", 0), "link": bool(c.get("link")),
                 "game": (c.get("game") or {}).get("name", "")}
                for fid, c in (d.get("calls") or {}).items()]

    def answer_call(self, fid: str, yes: bool) -> bool:
        """Yes: the menu takes the call (the same as A on its banner). No: the call goes and the
        friend's console hears it at once."""
        from .friends import post
        try:
            d = self.friends.reload()
        except OSError:
            return False
        if fid not in (d.get("calls") or {}):
            return False
        if yes:
            with self.friends.edit() as e:
                e["page_accept"] = {"fid": fid, "t": time.time()}
            return True
        host = ((d.get("friends") or {}).get(fid) or {}).get("host")
        self.friends.drop_call(fid)
        if host:
            post(host, "/friends/hangup", {"id": self.friends.me["id"]})
        return True

    # -- the console's lobby: who is in, the last chat lines, the host's "start" --------------
    def lobby_seated(self) -> int:
        """Players in the lobby: the console (P1) and every guest on a pad."""
        return 1 + sum(1 for o in self.guests() if o.player)

    def lobby_state(self, consume_go: bool = False) -> dict:
        people = []
        for p in self.room_people():
            av = dict(p.get("avatar") or {})
            if av.get("img"):  # the picture comes once, from /api/lobby/avatar
                av = {"img": hashlib.sha1(av["img"].encode()).hexdigest()[:12]}
            people.append({**p, "avatar": av})
        go = self.lobby_go
        if consume_go:
            self.lobby_go = False
        tail = [{k: it[k] for k in ("n", "from", "nick", "text")} for it in list(self.chat_log)[-6:]]
        here = {o.id for o in self.clients.values()}
        for cid in [k for k in self.own_asks if k not in here]:
            self.own_asks.pop(cid, None)   # left meanwhile
        return {"ok": True, "lobby": self.lobby, "people": people, "chat": tail, "go": go,
                "asks": list(self.own_asks.values()), "calls": self._take_guest_calls(),
                "seated": self.lobby_seated(), "max_players": self.input.max_players,
                "room_on": self.funnel_state.get("on") if "on" in self.funnel_state else None,
                "pads": [1] + list(getattr(self.input.backend, "players", lambda: [])() or [])}

    def my_avatar(self, body):
        """GET: {"ref", "png"} of my profile picture. POST {"png": base64} sets my own (square,
        PNG or JPEG up to 96 KB); POST {"clear": true} goes back to the initial. The menu sends
        it to the hub on its next sync (avatar_dirty)."""
        import base64
        import hashlib
        fr = self.friends
        own = fr.path.parent / "avatar.png"
        if body is not None:
            if body.get("clear"):
                ref = ""
            else:
                try:
                    data = base64.b64decode(str(body.get("png") or ""), validate=True)
                except ValueError:
                    raise ValueError("imagem inválida") from None
                if not data or len(data) > 96 * 1024 or not (data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff"):
                    raise ValueError("imagem inválida (PNG ou JPEG até 96 KB)")
                tmp = own.with_suffix(".tmp")
                tmp.write_bytes(data)
                tmp.replace(own)
                ref = "img:" + hashlib.sha1(data).hexdigest()[:16]
                from .friends import keep_photo
                try:
                    keep_photo(fr.photos_dir, data)   # one of the last 5, to choose again on the console
                except OSError:
                    pass
            with fr.edit() as d:
                d["me"]["avatar"], d["me"]["avatar_dirty"] = ref, True
        fr.reload()
        ref = str(fr.me.get("avatar") or "")
        data = fr.own_picture()
        return {"ok": True, "ref": ref, "png": base64.b64encode(data).decode() if data else None}

    def lobby_avatar(self, cid: str):
        o = self.clients.get(cid)
        img = (o.avatar or {}).get("img") if o else ""
        if not img:
            return None, ""
        head, data = img.split(",", 1)
        return base64.b64decode(data), head[5:].split(";", 1)[0]

    def set_lobby(self, body: dict) -> dict:
        """The console opened (or closed) the lobby of a game: the pages show it too."""
        game = body.get("game")
        if not game:
            self.own_asks.clear()
            self.guest_calls = []
            if self.lobby is not None:   # guests tell a game starting from the host giving up
                self.lobby_end = "start" if body.get("start") else "close"
            self.lobby, self.lobby_go = None, False
        else:
            self.lobby_end = ""
            top = max(1, min(int(body.get("max") or 2), 4))
            self.lobby = {"game": str(game)[:80], "system": str(body.get("system") or "")[:20],
                          "max": top, "min": max(1, min(int(body.get("min") or 2), top))}
            sha = str(body.get("sha") or "").lower()
            if len(sha) == 64 and all(ch in "0123456789abcdef" for ch in sha):
                self.lobby["sha"] = sha   # a friend's console with the same file may play on its own
            self.lobby_go = False
        self.broadcast_room()
        return self.lobby_state()

    def _take_guest_calls(self) -> list:
        calls, self.guest_calls = self.guest_calls, []   # only the host's console reads them
        return calls

    def answer_own(self, body: dict) -> dict:
        """Yes: the friend's console leaves the picture and opens its own copy, connected to this
        console's netplay when the host starts. No: it stays as it was."""
        ask = self.own_asks.pop(body.get("id"), None)
        c = self.clients.get(ask["id"]) if ask else None
        if c is None:
            return {"ok": False, "error": "o amigo saiu"}
        try:
            c.ws.send_text(json.dumps({"t": "room_own_ok", "ok": bool(body.get("ok"))}))
        except Exception:  # noqa: BLE001
            return {"ok": False, "error": "o amigo saiu"}
        return {"ok": True, "friend": ask["friend"], "nick": ask["nick"]}

    def prepare_players(self, count: int) -> list:
        """Pads P2..Pcount exist before the game opens: RetroArch only sees a pad that is
        already there, so a guest who joins later still lands on one the game knows."""
        top = min(max(1, count), self.input.max_players)
        for p in range(2, top + 1):
            self.input.backend.ensure_player(p)
        self.broadcast_json(self.input.players_state())
        return [1] + list(getattr(self.input.backend, "players", lambda: [])() or [])

    def guest_info(self, c: Client) -> dict:
        """The "hello" a guest gets: the picture and its own pad, nothing about the console's setup."""
        cap = dict(self.pump.info)
        w, h = cap.get("width", 640), cap.get("height", 480)
        rot = self.cfg.get("capture", "rotation")
        rotation = (90 if h > w else 0) if rot == "auto" else int(rot)
        modes = ["pad"] if "pad" in self.input.backend.modes() and c.player else []
        return {
            "t": "hello", "server": "ScreenBridge", "version": __version__, "name": self.cfg.get("server", "name"),
            "hostname": self.cfg.get("server", "name"), "role": "guest", "player": c.player,
            "display": {"width": w, "height": h, "rotation": rotation}, "settings": self.settings.as_dict(),
            "capture": {"width": w, "height": h, "backend": cap.get("backend")}, "capture_error": self.pump.error,
            "input": {"modes": modes, "max_players": 1}, "audio": self.audio.available, "webrtc": False,
            "ui": settings_store.current_ui(config_mod.load()), "saves": False, "urls": [],
            "link": {"kind": "internet", "label": "Internet"}, "room": {"guests": True},
        }

    def apply_profile(self, c: Client, msg: dict):
        nick = room_mod.clean_nick(msg.get("nick"))
        if nick:
            c.nick = nick
        if "avatar" in msg:
            c.avatar = room_mod.clean_avatar(msg.get("avatar"))

    def set_profile(self, c: Client, msg: dict):
        self.apply_profile(c, msg)
        if c.guest and c.gkey and not c.friend:
            self.room.seen(c.gkey, c.nick)
            if c.player:
                self.input.players_msg(c.id, {"use": [c.player]}, label=c.nick)
                self.broadcast_json(self.input.players_state())
        self.broadcast_room()

    def room_people(self) -> list:
        qpos = {o.id: i for i, o in enumerate(self.guest_queue())}
        out = []
        for o in sorted(self.clients.values(), key=lambda o: (o.guest, qpos.get(o.id, 0), o.joined or o.since)):
            if (o.local and not o.sid) or not o.authed or o.dropped:  # a page on the console itself still counts
                continue
            row = {"id": o.id, "nick": o.nick or ("Convidado" if o.guest else o.device or "Navegador"),
                   "avatar": o.avatar, "role": "guest" if o.guest else "host",
                   "player": o.player if o.guest else 0, "since": int(o.joined or o.since)}
            if o.guest:
                row["queue"] = qpos.get(o.id, 0)
                row["watch"] = bool(o.watch)
                if o.friend:   # a friend's console: the lobby shows that friend's own picture
                    row["friend"] = o.friend
            out.append(row)
        return out

    def make_live(self, cfg):
        """The room's stream through Cloudflare: only with the friends hub, the WebRTC library
        and a console the menu registered there. The Worker says whether Realtime is set up."""
        url = config_mod.hub_url(cfg)
        if not url or not sys.platform.startswith("linux"):
            return None
        from .streaming.rtc import RtcLib
        rtc = RtcLib.load()
        if rtc is None:
            return None
        from .cloud import Cloud
        from .live import Publisher, SfuPeer
        cl = Cloud(url, config_mod.PROJECT_ROOT / "config" / "cloud.json", nick=self.friends.me.get("nick") or "Console")
        if not cl._load().get("token"):
            return None
        pub = Publisher(cl, lambda on_event: SfuPeer(rtc, on_event))

        def changed():
            if self.loop is not None:
                self.loop.call_soon_threadsafe(self.broadcast_room)
        pub.on_change = changed
        return pub

    def live_tick(self, guests: int) -> dict:
        """Guests in the room: the stream is up (or being tried); none: it ends. -> what pages need."""
        if self.live is None:
            return {}
        if guests and self.guest_port:
            self.live.start()
        elif self.live.state != "off":
            self.live.stop()
            for c in self.clients.values():
                c.live = False
        if self.live.state != "live":
            for c in self.clients.values():
                if c.live:          # Cloudflare went away: back to the WebSocket
                    c.live, c.need_all = False, True
        return self.live.info()

    def watches_live(self, c: Client) -> bool:
        """Who takes the picture from Cloudflare: room guests who only watch.

        A player gets it from the console, with acks: Cloudflare hands every frame on to
        the page on a reliable channel and nothing from the page reaches the console, so
        when the guest's link carries less than the stream (4G, a far relay) the frames
        wait in a queue at Cloudflare and the picture falls seconds behind the pad
        (tools/remote_link_bench.py --path live). Over the WebSocket the console sends
        only what the guest's link takes (streaming/window.py), always the newest frame."""
        return c.guest and not c.friend and not c.player

    def leave_live(self, c: Client) -> None:
        """This page's picture comes from the WebSocket again: the next frame whole."""
        c.live, c.need_all = False, True
        c.pending, c.inflight = None, 0
        c.unacked.clear()
        if c.win is not None:
            c.win.reset()
        self.force_frame = True
        self.update_demand()

    def broadcast_room(self):
        self.fill_seats()   # someone left or stopped playing: the next in line plays
        people = self.room_people()
        base = {"t": "room", "people": people, "max_guests": self.cfg.getint("room", "max_guests"),
                "auto_off": self.room.auto_off, "closing_in": self.auto_off.left(),
                "max_players": self.input.max_players, "lobby": self.lobby, "seated": self.lobby_seated(),
                "in_game": self.in_game, "guest_input": self.cfg.get("room", "guest_input"),
                "lobby_end": self.lobby_end,
                "guests_here": sum(1 for p in people if p["role"] == "guest")}
        live = self.live_tick(base["guests_here"])
        for c in list(self.clients.values()):
            if not c.authed or (c.local and not c.sid):
                continue
            if c.live and c.player:   # just got a pad: its picture comes from here now
                self.leave_live(c)
            try:
                c.ws.send_text(json.dumps({**base, "me": c.id, "owner": not c.guest,
                                           **({"live": live} if self.watches_live(c) else {})}))
            except Exception:  # noqa: BLE001
                pass

    # -- chat: everyone in the room (owner's pages and guests); never on the console's screen ----
    def chat(self, c: Client, msg: dict):
        if c.local and not c.sid:
            return
        text = "".join(ch for ch in str(msg.get("text") or "") if ch.isprintable() or ch == "\n").strip()[:CHAT_MAX]
        if not text:
            return
        now = time.monotonic()
        while c.chat_times and now - c.chat_times[0] > CHAT_WINDOW_S:
            c.chat_times.popleft()
        if len(c.chat_times) >= CHAT_BURST:
            c.ws.send_text(json.dumps({"t": "chat_wait", "wait": round(CHAT_WINDOW_S - (now - c.chat_times[0]), 1)}))
            return
        c.chat_times.append(now)
        self.chat_seq += 1
        item = {"n": self.chat_seq, "from": c.id, "nick": c.nick or ("Convidado" if c.guest else c.device or "Navegador"),
                "role": "guest" if c.guest else "host", "player": c.player if c.guest else 0,
                "device": c.device, "text": text, "ts": int(time.time() * 1000), "avatar": c.avatar}
        self.chat_send(item)

    def chat_send(self, item: dict):
        """One message into the room: the pages get it, the console's history keeps it, and
        the console's screen shows it (chatnote) unless the console itself sent it."""
        self.chat_log.append(item)
        # a photo is up to ~20 KB: pages take it from the room list (sender is here), not from every message
        av = item.get("avatar") or {}
        out = json.dumps({"t": "chat", **{k: v for k, v in item.items() if k != "device"},
                          "avatar": {} if av.get("img") else av})
        for o in list(self.clients.values()):
            if o.authed and not o.dropped and (o.sid or not o.local):
                try:
                    o.ws.send_text(out)
                except Exception:  # noqa: BLE001
                    pass
        try:
            from . import chatnote
            chatnote.incoming(item)
        except Exception as e:  # noqa: BLE001 - the chat itself never depends on the console's notice
            log.warning("chat no console: %s", e)

    def console_chat(self, text: str) -> dict:
        """A message the console's menu sends into the room (POST /api/chat)."""
        text = "".join(ch for ch in str(text or "") if ch.isprintable()).strip()[:CHAT_MAX]
        if not text:
            return {"ok": False, "error": "mensagem vazia"}
        nick = "Console"
        try:
            nick = (self.friends.me.get("nick") if getattr(self, "friends", None) else None) or nick
        except Exception:  # noqa: BLE001
            pass
        self.chat_seq += 1
        self.chat_send({"n": self.chat_seq, "from": "console", "nick": nick, "role": "console", "player": 1,
                        "device": "console", "text": text, "ts": int(time.time() * 1000), "avatar": {}})
        return {"ok": True}

    def chat_history(self, c: Client):
        """The last messages for a page that just arrived (each picture once)."""
        avatars, items = {}, []
        for it in self.chat_log:
            avatars[it["from"]] = it["avatar"]
            items.append({k: v for k, v in it.items() if k not in ("avatar", "device")})
        try:
            c.ws.send_text(json.dumps({"t": "chat_history", "items": items, "avatars": avatars}))
        except Exception:  # noqa: BLE001
            pass

    def room_owner_message(self, c: Client, msg: dict):
        """Room actions from the owner's own pages (home network / Tailscale, PIN rules apply)."""
        t = msg.get("t")
        if t == "profile":
            self.set_profile(c, msg)
            return
        if t == "chat":
            self.chat(c, msg)
            return
        if not self.guest_port:
            c.ws.send_text(json.dumps({"t": "room_net", "error": "Sala desligada na configuração (guest_port = 0)."}))
            return
        if t == "room_status":
            self.room_net(c)
        elif t == "room_open":
            self.room_net(c, bool(msg.get("on")))
        elif t == "room_connect":   # install / start / sign in to Tailscale, whatever is missing
            loop = self.loop

            def say(text):
                if loop is not None:
                    loop.call_soon_threadsafe(lambda: c.ws.send_text(json.dumps({"t": "room_net", "busy": text})))
            self.room_net(c, fn=lambda: self.funnel.connect(say))
        elif t == "room_invite":
            def done(st):
                url = st.get("url") or ""
                if not url:
                    c.ws.send_text(json.dumps({"t": "room_invite", "error": st.get("error") or
                                               "O console ainda não tem endereço na internet."}))
                    return
                token, exp = self.room.new_invite(self.cfg.getfloat("room", "invite_hours") or 24.0)
                link = f"{url}#sala={token}"
                c.ws.send_text(json.dumps({"t": "room_invite", "url": link, "pin": self.room.pin, "exp": exp,
                                           "on": st.get("on", False), "qr": qr_rows(link)}))
            self.in_executor(self.funnel.status, done)
        elif t == "room_kick":
            o = self.clients.get(str(msg.get("id", "")))
            if o is not None and o.guest:
                self.kick(o)
        elif t == "room_order":
            try:
                direction = int(msg.get("dir"))
            except (TypeError, ValueError):
                return
            self.move_lobby(str(msg.get("id", "")), direction)
        elif t == "lobby_start":  # the owner's page starts the game (the console opens it)
            if self.lobby and self.lobby_seated() >= self.lobby["min"]:
                self.lobby_go = True
                self.broadcast_room()
        elif t == "room_pin_new":
            self.room.change_pin()
            self.room_net(c)
        elif t == "room_auto_off":
            self.room.set_auto_off(msg.get("minutes"))
            self.room_auto_off()
            self.write_close_file()
            self.broadcast_room()

    def room_net(self, c: Client, on: bool | None = None, fn=None):
        fn = fn or (self.funnel.status if on is None else (lambda: self.funnel.set(on)))

        def done(st):
            self.funnel_state = st
            self.funnel_next = time.monotonic() + 20.0
            if st.get("login"):
                st = dict(st, login_qr=qr_rows(st["login"]))
            c.ws.send_text(json.dumps({"t": "room_net", **st, "pin": self.room.pin,
                                       "max_guests": self.cfg.getint("room", "max_guests")}))
        self.in_executor(fn, done)

    def in_executor(self, fn, done):
        """Run fn (it may wait on a subprocess) off the loop, then done(result) on the loop."""
        if self.loop is None:
            done(fn())
            return
        fut = self.loop.run_in_executor(None, fn)

        def back(f):
            try:
                done(f.result())
            except Exception as e:  # noqa: BLE001
                log.warning("room: %s", e)
        fut.add_done_callback(back)

    def kick(self, o: Client):
        log.info("guest %s (%s) disconnected by the owner", o.id, o.nick)
        self.room.revoke(o.gkey)
        self.lobby_slot.pop(o.gkey, None)
        o.authed, o.player = False, 0
        self.input.release_held(o.id)
        try:
            o.ws.send_text(json.dumps({"t": "room_bye", "why": "kicked"}))
        except Exception:  # noqa: BLE001
            pass
        if self.loop is not None:
            self.loop.call_later(0.3, self.drop, o, "desconectado pela sala")
        else:
            self.drop(o, "desconectado pela sala")
        self.broadcast_room()

    async def watch_game(self):
        """While guests are here: is a game running? (their buttons count only then)."""
        was = self.in_game
        self.poll_funnel()
        if self.guests() or (self.funnel_state.get("on") and self.room.auto_off):
            try:
                self.in_game = await self.loop.run_in_executor(None, self.game_probe)
            except Exception:  # noqa: BLE001
                self.in_game = None
        if self.in_game != was:
            if self.in_game is False and self.cfg.get("room", "guest_input") != "always":
                for o in self.guests():
                    self.input.release_held(o.id)
            self.broadcast_room()
        self.room_auto_off()

    # -- the room closes by itself when the host left the game ----------------------------
    def poll_funnel(self, every: float = 20.0):
        """Is the room open? The page and the console's menu both switch it, so look now and then
        (two short tailscale calls), only while it can close by itself."""
        now = time.monotonic()
        if self.funnel_busy or now < self.funnel_next or not self.room.auto_off:
            return
        self.funnel_busy, self.funnel_next = True, now + every

        def done(st):
            self.funnel_busy = False
            self.funnel_state = {**self.funnel_state, **st}
        try:
            self.in_executor(self.funnel.status, done)
        except Exception:  # noqa: BLE001
            self.funnel_busy = False

    def room_busy(self):
        """For the room's closing by itself: a game, the console's lobby or anyone in the room
        keeps it open (people waiting in a lobby are not "the host left"). None = cannot tell."""
        if self.in_game is not False:
            return self.in_game
        return bool(self.lobby is not None or self.guests())

    def room_auto_off(self):
        act = self.auto_off.update(self.room.auto_off, bool(self.funnel_state.get("on")), self.room_busy())
        if act in ("start", "cancel"):
            log.info("room: %s", f"no game, no lobby, nobody in: closes in {self.room.auto_off} min" if act == "start"
                     else "closing cancelled")
            self.write_close_file()
            self.broadcast_room()
        elif act == "close":
            self.close_room("O anfitrião saiu do jogo. A sala foi fechada.")

    def close_room(self, why: str):
        """Funnel off, a new PIN (old links stop working), guests told and sent away."""
        log.info("room: closed by itself (%s)", why)
        self.room.change_pin()
        self.room_closed_at = time.time()
        self.funnel_state = {**self.funnel_state, "on": False}
        self.write_close_file()
        for o in self.guests():
            try:
                o.ws.send_text(json.dumps({"t": "room_closed", "text": why}))
            except Exception:  # noqa: BLE001
                pass
            if self.loop is not None:
                self.loop.call_later(1.0, self.drop, o, "sala fechada")
            else:
                self.drop(o, "sala fechada")

        def done(st):
            self.funnel_state = st
            for c in list(self.clients.values()):
                if c.authed and not c.guest and not c.local:
                    try:
                        c.ws.send_text(json.dumps({"t": "room_net", **st, "pin": self.room.pin, "closed": why,
                                                   "max_guests": self.cfg.getint("room", "max_guests")}))
                    except Exception:  # noqa: BLE001
                        pass
            self.broadcast_room()
        self.in_executor(lambda: self.funnel.set(False), done)

    def write_close_file(self):
        """For the console's menu: when the room closes (unix time) and when it last closed alone."""
        left = self.auto_off.left()
        try:
            with open(room_mod.AUTO_OFF_FILE, "w") as f:
                json.dump({"close_at": time.time() + left if left is not None else None,
                           "closed_at": self.room_closed_at, "pin": self.room.pin}, f)
        except OSError:
            pass

    def pair(self, c: Client, msg: dict):
        name = str(msg.get("device", "") or c.device or c.kind)
        result, val = self.pairing.pair(str(msg.get("pin", "")), name, c.ip)
        if result == "ok":
            c.authed, c.key, c.device = True, val, name
            log.info("client %s paired with the PIN", c.id)
            c.ws.send_text(json.dumps({"t": "paired", "key": val}))
            c.ws.send_text(json.dumps(self.hello_for(c)))
        elif result == "off":
            c.authed = True
            c.ws.send_text(json.dumps(self.hello_for(c)))
        elif result == "wait":
            log.info("client %s: wrong PIN, pairing paused %ss", c.id, val)
            c.ws.send_text(json.dumps(self.pin_info(error="wait", wait=val)))
        else:
            log.info("client %s: wrong PIN (%s tries before a pause)", c.id, val)
            c.ws.send_text(json.dumps(self.pin_info(error="wrong", left=val)))

    # -- WebRTC ------------------------------------------------------------------
    def rtc_start(self, c: Client):
        if self.rtc_lib is None or c.rtc is not None:
            return
        loop = self.loop
        holder = {}

        def on_event(ev):  # libdatachannel thread -> loop
            loop.call_soon_threadsafe(self._rtc_event, c, holder.get("peer"), ev)
        try:
            holder["peer"] = c.rtc = RtcPeer(self.rtc_lib, on_event)
        except Exception as e:  # noqa: BLE001
            log.warning("WebRTC for %s failed: %s", c.id, e)
            c.ws.send_text(json.dumps({"t": "rtc_state", "state": "failed", "why": str(e)}))

    def _rtc_event(self, c: Client, peer, ev):
        if peer is None or c.rtc is not peer:
            return  # an old connection of this viewer
        t = ev.get("t")
        try:
            if t == "offer":
                c.ws.send_text(json.dumps({"t": "rtc_offer", "sdp": ev["sdp"]}))
            elif t == "open":
                c.unreliable = True
                log.info("client %s: frames over WebRTC", c.id)
                c.ws.send_text(json.dumps({"t": "rtc_state", "state": "open"}))
            elif t == "closed":
                self.rtc_stop(c, ev.get("why"))
        except Exception:  # noqa: BLE001 - viewer gone
            pass

    def rtc_stop(self, c: Client, why=None):
        peer, c.rtc = c.rtc, None
        if c.unreliable:
            log.info("client %s: back to WebSocket (%s)", c.id, why or "pedido")
        c.unreliable = False
        if peer is not None:
            peer.close()
            try:
                c.ws.send_text(json.dumps({"t": "rtc_state", "state": "closed", "why": why or ""}))
            except Exception:  # noqa: BLE001
                pass

    async def rtc_watchdog(self):
        """Frames lost on the data channel are never confirmed: count them as
        lost after a short wait so the console keeps capturing."""
        while True:
            await asyncio.sleep(0.05)
            self.expire_lost(time.monotonic())

    def expire_lost(self, now: float) -> None:
        for c in list(self.clients.values()):
            if not c.unreliable or not c.unacked:
                continue
            limit = min(0.5, max(0.15, 3 * c.e2e.get(50.0) / 1000.0))
            changed = False
            while c.unacked and now - c.unacked[0][1] > limit:
                c.unacked.popleft()
                changed = True
            if changed:
                c.inflight = len(c.unacked)
                if c.pending is not None and c.inflight < self.window(c):
                    ef, c.pending = c.pending, None
                    self._send_frame(c, ef)
                self.update_demand()

    # -- dead viewers ------------------------------------------------------------
    # A viewer can vanish without closing its connection: the USB cable pulled
    # out (the console gets a new address when it comes back), Wi-Fi gone, an
    # iPad put to sleep. TCP alone notices only after many minutes, and until
    # then the console kept capturing, encoding and sending to it (seen: two
    # such links from old cable addresses next to the live one, one CPU core
    # at 99 %, the game slowed down and the CPU throttled).
    def drop(self, c: Client, why: str) -> None:
        """Forget a viewer at once and cut its connection (handle_ws cleans up)."""
        if c.dropped:
            return
        c.dropped = why
        log.warning("client %s (%s, %s) dropped: %s", c.id, c.ip, c.device or c.kind, why)
        c.streaming = False
        c.pending = None
        c.inflight = 0
        c.unacked.clear()
        self.clients.pop(c.id, None)
        abort = getattr(c.ws, "abort", None)
        if abort is not None:
            abort()
        self.update_demand()
        self.update_audio()

    def reap(self, now: float, local_ips: set | None = None) -> None:
        """Drop viewers that stopped answering, stopped confirming frames, or
        reached the console at an address it no longer has. Called every second."""
        srv = self.cfg
        quiet_max = max(3.0, srv.getfloat("server", "client_timeout_s"))
        ack_max = max(2.0, srv.getfloat("server", "ack_timeout_s"))
        for c in list(self.clients.values()):
            if c.local:  # the console's own menu/tools
                continue
            quiet = now - c.heard()
            if local_ips and c.local_ip and c.local_ip not in local_ips and not c.local_ip.startswith("127."):
                self.drop(c, f"o console não tem mais o endereço {c.local_ip}")
            elif quiet > quiet_max:
                self.drop(c, f"sem resposta há {quiet:.0f} s")
            elif c.streaming and c.ack_wait and now - c.ack_wait > ack_max:
                self.drop(c, f"nenhum quadro confirmado há {now - c.ack_wait:.0f} s")
            elif quiet > PING_AFTER_S and now - c.last_ping > PING_AFTER_S:
                c.last_ping = now
                ping = getattr(c.ws, "ping", None)
                try:
                    if ping is not None:
                        ping()
                except Exception:  # noqa: BLE001 - closing already
                    pass

    @staticmethod
    def console_addresses() -> set | None:
        if not sys.platform.startswith("linux"):
            return None
        from .net.links import local_addresses
        return local_addresses()

    def make_room(self, newcomer: Client) -> None:
        """At most `max_clients` PC/iPad connections: the one quiet the longest goes."""
        cap = max(1, self.cfg.getint("server", "max_clients"))
        others = [c for c in self.clients.values() if not c.local and not c.guest and c is not newcomer]
        others.sort(key=lambda c: c.heard())
        while len(others) >= cap:
            self.drop(others.pop(0), f"limite de {cap} conexões")

    # -- stats -------------------------------------------------------------------
    async def stats_loop(self):
        while True:
            await asyncio.sleep(1.0)
            if self.pairing.reload():  # PIN turned on or changed in the console menu
                for c in list(self.clients.values()):
                    if c.authed and not c.local and not c.guest and not self.pairing.allowed(c.key):
                        self.lock_out(c)
            self.sys_sample = self.metrics.sample()
            p = self.pump
            p.cap_rate.roll()
            now = time.monotonic()
            self.reap(now, self.console_addresses())
            if self.guest_port:
                await self.watch_game()
            lv = self.live
            if lv is not None and lv.state in ("failed", "refused") and now >= lv.retry_at and self.guests():
                self.broadcast_room()   # try Cloudflare again (live_tick)
            for c in list(self.clients.values()):
                c.sent.roll()
                # Lost ack watchdog: never stall forever. A guest's acks come back slower
                # (a round trip through the Funnel), and on its WebSocket nothing is lost: wait longer.
                if c.inflight and now - c.last_send > (c.win.stall_s() if c.win is not None else 1.0):
                    c.inflight = 0
                    c.unacked.clear()
                    if c.pending is not None:
                        ef, c.pending = c.pending, None
                        self._send_frame(c, ef)
                if not c.streaming:
                    continue
                stats = {
                    "t": "stats",
                    "capture_fps": round(p.cap_rate.rate, 1), "sent_fps": round(c.sent.rate, 1),
                    "kbps": round(c.sent.bps / 1000.0), "capture_ms": round(p.capture_ms.get(), 2),
                    "encode_ms": round(p.encode_ms.get(), 2), "frame_kb": round(p.frame_kb.get(), 1),
                    "skipped_unchanged": p.skipped, "area_pct": round(p.area.get() * 100), "e2e_ms": round(c.e2e.get(), 1),
                    "client_decode_ms": round(c.decode.get(), 2), "clients": len(self.clients),
                    "backend": p.info.get("backend"), "encoder": p.info.get("encoder"),
                    "error": p.error, "paced": "flip" if p.flip_paced else "timer",
                    "torn_retries": getattr(p.source, "torn_retries", 0),
                    "channel": "webrtc" if c.unreliable else "websocket", **self.sys_sample,
                }
                try:
                    c.ws.send_text(json.dumps(stats))
                except Exception:
                    pass
            self.update_demand()

    # -- HTTP ----------------------------------------------------------------------
    async def handle_guest_conn(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        await self.handle_conn(reader, writer, guest=True)

    async def handle_conn(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, guest: bool = False):
        sock = writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            tcp_dead_peer_limits(sock)
        try:
            first = await asyncio.wait_for(reader.readexactly(1), timeout=10)
            if first == b"\x16":
                # TLS handshake: Safari on iPhone/iPad (and some browsers) first try
                # https://. Waiting for an HTTP request here made it hang ~10 s and
                # report "the server stopped responding"; closing at once makes it
                # fall back to http:// straight away.
                log.info("HTTPS attempt from %s: closed so the browser uses http://",
                         writer.get_extra_info("peername"))
                self.saw_visitor(writer, "https")
                writer.close()
                return
            head = first + await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10)
        except Exception:
            writer.close()
            return
        lines = head.decode("latin-1").split("\r\n")
        try:
            method, target, _ = lines[0].split(" ", 2)
        except ValueError:
            writer.close()
            return
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        url = urlsplit(target)
        query = parse_qs(url.query)
        if guest:  # the public link: the picture and the room, nothing else
            if url.path == "/ws" and headers.get("upgrade", "").lower() == "websocket":
                await self.handle_ws(reader, writer, headers, guest=True, gkey=query.get("gkey", [""])[0])
            elif url.path.startswith("/api/"):
                self._respond(writer, 403, b'{"ok": false, "error": "convidado"}', "application/json")
            elif method not in ("GET", "HEAD"):
                self._respond(writer, 405, b"method not allowed", "text/plain")
            else:
                self._serve_static(writer, url.path, method == "HEAD")
            return
        self.saw_visitor(writer, "ws" if url.path == "/ws" else "http", headers.get("user-agent", ""))
        if url.path.startswith("/friends/"):  # another console (friends.py): its own pass, not the owner's
            await self.handle_friends(reader, writer, method, url.path, headers)
            return
        if url.path == "/ws" and query.get("play") and headers.get("upgrade", "").lower() == "websocket":
            # a friend's console joining as player 2 with the key of a call (not the owner's token or PIN)
            who = await asyncio.get_running_loop().run_in_executor(None, self.friends.use_key, query["play"][0])
            if not who:
                self._respond(writer, 403, b"invalid play key", "text/plain")
                return
            await self.handle_ws(reader, writer, headers, guest=True, play=who)
            return
        if url.path == "/ws" and headers.get("upgrade", "").lower() == "websocket":
            if self.token and query.get("token", [""])[0] != self.token:
                self._respond(writer, 403, b"invalid token", "text/plain")
                return
            await self.handle_ws(reader, writer, headers, query.get("key", [""])[0])
            return
        if url.path.startswith("/api/") and url.path != "/api/info":
            await self.handle_api(reader, writer, method, url.path, headers, query)
            return
        if method not in ("GET", "HEAD"):
            self._respond(writer, 405, b"method not allowed", "text/plain")
            return
        if url.path == "/api/info":
            key = headers.get("x-screenbridge-key") or query.get("key", [""])[0]
            body = self.info() if self.trusted(writer, key) else self.pin_info()
            self._respond(writer, 200, json.dumps(body).encode(), "application/json")
            return
        self._serve_static(writer, url.path, method == "HEAD")

    async def handle_friends(self, reader, writer, method, path, headers):
        """friends.py routes for another console (see friends.Friends.handle)."""
        if method != "POST":
            return self._respond(writer, 405, b"method not allowed", "text/plain")
        n = int(headers.get("content-length", "0") or 0)
        if n > 4096:
            return self._respond(writer, 400, b"{}", "application/json")
        try:
            raw = await asyncio.wait_for(reader.readexactly(n), 5) if n else b"{}"
            body = json.loads(raw or b"{}")
        except (ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            return self._respond(writer, 400, b"{}", "application/json")
        ip = str((writer.get_extra_info("peername") or ("",))[0])
        status, reply = await asyncio.get_running_loop().run_in_executor(
            None, self.friends.handle, path, body, ip)
        self._respond(writer, status, json.dumps(reply).encode(), "application/json")
        if path == "/friends/call" and status == 200:
            # a game may be open: one line inside it (when RetroArch's command port is on)
            from .ingame import notify
            cl = (self.friends.data.get("calls") or {}).get(str(body.get("id", ""))) or {}
            notify(f"{cl.get('nick') or 'Um amigo'} chamou para jogar. Saia do jogo para responder.")

    # -- configuration API (used by the web UI's "Console" section) -------------
    async def handle_api(self, reader, writer, method, path, headers, query):
        def reply(obj, status=200):
            self._respond(writer, status, json.dumps(obj).encode(), "application/json")
        if method == "OPTIONS":  # CORS preflight from the PC app's page
            return self._respond(writer, 200, b"", "text/plain")
        if self.token and headers.get("x-screenbridge-token") != self.token \
                and query.get("token", [""])[0] != self.token:
            return reply({"ok": False, "error": "token inválido"}, 403)
        if not self.trusted(writer, headers.get("x-screenbridge-key") or query.get("key", [""])[0]):
            return reply({"ok": False, "error": "digite o PIN do console", "pin_required": True}, 403)
        if path.startswith("/api/saves"):
            return await self.handle_saves(reader, writer, method, path, headers, query, reply)
        body = {}
        if method == "POST":
            n = int(headers.get("content-length", "0") or 0)
            if n > 256 * 1024:
                return reply({"ok": False, "error": "corpo muito grande"}, 400)
            try:
                raw = await asyncio.wait_for(reader.readexactly(n), 10) if n else b"{}"
                body = json.loads(raw or b"{}")
            except (ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError):
                return reply({"ok": False, "error": "JSON inválido"}, 400)
        try:
            if path == "/api/pairing":  # PIN on/off and new PIN (the PIN itself shows only on the console)
                if method == "POST":
                    if "enabled" in body:
                        self.pairing.set_enabled(bool(body["enabled"]))
                    if body.get("change_pin"):
                        self.pairing.change_pin()
                    out = {"ok": True}
                    if self.pairing.enabled and not self.is_local(writer):
                        # the device that changed it stays in; the others type the (new) PIN
                        peer = writer.get_extra_info("peername") or ("",)
                        out["key"] = self.pairing.add_device(str(body.get("device", "") or "aparelho"), str(peer[0]))
                    self.pairing.reload()
                    for c in list(self.clients.values()):
                        if c.authed and not c.local and not c.guest and not self.pairing.allowed(c.key):
                            self.lock_out(c)
                    return reply({**out, "enabled": self.pairing.enabled, "devices": self.pairing.devices})
                return reply({"ok": True, "enabled": self.pairing.enabled, "devices": self.pairing.devices})
            if path == "/api/config" and method == "GET":
                return reply(self.config_state())
            if path == "/api/config" and method == "POST":
                if "raw" in body:
                    settings_store.write_raw(str(body["raw"]))
                    restart = True
                else:
                    changes = {}
                    for key in ("preset", "stylus"):
                        if body.get(key):
                            for sec, vals in settings_store.preset_changes(body[key]).items():
                                changes.setdefault(sec, {}).update(vals)
                    for sec, vals in (body.get("set") or {}).items():
                        changes.setdefault(sec, {}).update(vals)
                    restart = settings_store.apply_changes(changes) if changes else False
                    if "stream" in changes:  # applies live, no restart needed
                        self.settings.update(changes["stream"])
                        self.force_frame = True
                        self.broadcast_json({"t": "settings", **self.settings.as_dict()})
                    if "ui" in changes:  # theme: PC/iPad pages follow it live, and the Ports cover
                        ui = settings_store.current_ui(config_mod.load())
                        self.broadcast_json({"t": "ui", **ui})
                        from . import cover
                        cover.update_async(ui)
                if restart:
                    self.schedule_restart()
                return reply({"ok": True, "restart": restart})
            if path == "/api/autostart" and method == "POST":
                ok, msg = platforms.detect().set_autostart(bool(body.get("enabled")))
                if ok and sys.platform.startswith("linux"):
                    from . import ingame
                    ingame.autostart_changed(bool(body.get("enabled")))
                return reply({"ok": ok, "message": msg}, 200 if ok else 500)
            if path == "/api/connection":
                if method == "POST":
                    ok, msg = await asyncio.get_running_loop().run_in_executor(
                        None, self.conn.set_mode, str(body.get("mode", "")))
                    st = self.conn.status()
                    st["status_message"] = st.pop("message")  # "message" answers this request
                    return reply({"ok": ok, **st, "message": msg}, 200 if ok else 400)
                return reply({"ok": True, **self.conn.status()})
            if path == "/api/stylus/learn":
                if method == "POST":
                    if self.learn:
                        self.learn.cancel()
                    if not body.get("cancel"):
                        self.learn = self.start_learn()
                if not self.learn:
                    return reply({"ok": True, "state": "idle"})
                return reply({"ok": True, **self.learn.status()})
            if path == "/api/viewers/drop" and method == "POST":
                ok = self.disconnect_viewer(str(body.get("id", "")))
                return reply({"ok": ok, "viewers": self.viewers()}, 200 if ok else 404)
            if path == "/api/players/prepare" and method == "POST":
                return reply({"ok": True, "pads": self.prepare_players(int(body.get("count") or 0))})
            if path == "/api/chat" and method == "POST":   # the console's menu answers the room
                return reply(self.console_chat(body.get("text")))
            if path == "/api/chat/read" and method == "POST":
                from . import chatnote
                chatnote.mark_read(body.get("n"))
                return reply({"ok": True})
            if path == "/api/lobby/own" and method == "POST":   # the host's answer to "room_own"
                return reply(self.answer_own(body))
            if path == "/api/lobby":
                if method == "POST":
                    return reply(self.set_lobby(body))
                return reply(self.lobby_state(consume_go=query.get("take", [""])[0] == "1"))
            if path == "/api/room/invite" and method == "POST":   # the console's "Sala por link"
                return reply(await asyncio.get_running_loop().run_in_executor(None, self.room_link))
            if path == "/api/friends/calls":
                return reply({"ok": True, "calls": await asyncio.get_running_loop().run_in_executor(
                    None, self.friend_calls)})
            if path == "/api/friends/answer" and method == "POST":
                ok = await asyncio.get_running_loop().run_in_executor(
                    None, self.answer_call, str(body.get("fid", "")), bool(body.get("ok")))
                return reply({"ok": ok}, 200 if ok else 404)
            if path == "/api/friends/avatar":   # "Minha foto" on the phone/PC page
                return reply(await asyncio.get_running_loop().run_in_executor(
                    None, self.my_avatar, body if method == "POST" else None))
            if path == "/api/lobby/avatar":
                data, kind = self.lobby_avatar(query.get("id", [""])[0])
                if not data:
                    return reply({"ok": False}, 404)
                return self._respond(writer, 200, data, kind)
            if path == "/api/restart" and method == "POST":
                self.schedule_restart()
                return reply({"ok": True, "restart": True})
        except ValueError as e:
            return reply({"ok": False, "error": str(e)}, 400)
        except OSError as e:
            return reply({"ok": False, "error": str(e)}, 500)
        return reply({"ok": False, "error": "não encontrado"}, 404)

    def config_state(self) -> dict:
        cfg = config_mod.load()
        plat = platforms.detect()
        return {
            "ok": True, "raw": settings_store.read_raw(), "path": str(settings_store.conf_path()),
            "presets": {k: v["label"] for k, v in settings_store.PRESETS.items()},
            "stylus_modes": {k: v["label"] for k, v in settings_store.STYLUS.items()},
            "profile": settings_store.current_profile(cfg), "ui": settings_store.current_ui(cfg),
            "themes": settings_store.THEMES, "appearances": settings_store.APPEARANCES,
            "platform": plat.describe(), "autostart": plat.autostart_enabled(),
        }

    def start_learn(self):
        """Watch the console's pad for the stylus stick + button; save and restart when found."""
        from .input.learn import LearnSession
        sess = None

        def done(st):
            if st["state"] != "done":
                return
            settings_store.apply_changes(settings_store.learned_changes(st["result"]))
            sess.extra["applied"] = True
            log.info("stylus detected: %s", st["result"]["label"])
            if self.loop:  # let the page show the result before the restart
                self.loop.call_soon_threadsafe(lambda: self.loop.call_later(1.5, self.schedule_restart))
        sess = LearnSession(timeout=30.0, on_done=done)
        return sess.start()

    def schedule_restart(self):
        """Restart so input/capture changes take effect (re-exec, same PID)."""
        self.restart_requested = True
        self.broadcast_json({"t": "restarting"})
        if self.loop and self.stop_event:
            self.loop.call_later(0.4, self.stop_event.set)

    # -- saves: copy game saves to the PC/iPad and back -----------------------------------
    # The work (scanning the cards, zipping, writing) runs in its own process
    # (python3 -m screenbridge.saves) at the lowest CPU and disk priority, one
    # request at a time, and only while no game is running.
    SAVES_UPLOAD_MAX = 256 * 1024 * 1024

    async def saves_worker(self, *args, timeout=180.0) -> bytes:
        # subprocess.run in a helper thread, not asyncio's subprocesses: on Python 3.7
        # those need the loop in the main thread to notice the child ending.
        import subprocess
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parent.parent),
                   SCREENBRIDGE_CONSOLE_NAME=str(self.cfg.get("server", "name") or ""))  # backups say which console

        def run():
            return subprocess.run([sys.executable, "-m", "screenbridge.saves", *args], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        try:
            res = await asyncio.get_running_loop().run_in_executor(None, run)
        except subprocess.TimeoutExpired:
            raise SavesFailed("O console demorou demais. Tente de novo.")
        if res.returncode != 0:
            err = res.stderr.decode("utf-8", "replace").strip().splitlines()
            raise SavesFailed(err[-1] if err else "não deu certo")
        return res.stdout

    def saves_tmp(self) -> Path:
        d = config_mod.PROJECT_ROOT / "tmp"
        d.mkdir(exist_ok=True)
        now = time.time()
        for f in d.glob("saves-upload-*"):  # older than an hour: the page was closed
            try:
                if now - f.stat().st_mtime > 3600:
                    f.unlink()
            except OSError:
                pass
        return d

    async def handle_saves(self, reader, writer, method, path, headers, query, reply):
        writes = method == "POST" and path in ("/api/saves/upload", "/api/saves/apply")
        if writes and getattr(self, "saves_busy", False):  # reading may overlap, writing never
            return reply({"ok": False, "error": "O console ainda está gravando o envio anterior."}, 409)
        if writes:
            self.saves_busy = True
        try:
            if path == "/api/saves/upload" and method == "POST":
                n = int(headers.get("content-length", "0") or 0)
                if n <= 0 or n > self.SAVES_UPLOAD_MAX:
                    return reply({"ok": False, "error": "Arquivo vazio ou grande demais (até 256 MB)."}, 400)
                name = os.path.basename(str(query.get("name", ["save"])[0]))[:200] or "save"
                token = secrets.token_hex(8)
                dest = self.saves_tmp() / f"saves-upload-{token}"
                try:
                    with open(dest, "wb") as f:
                        left = n
                        while left:
                            chunk = await asyncio.wait_for(reader.read(min(left, 256 * 1024)), 30)
                            if not chunk:
                                raise asyncio.IncompleteReadError(b"", left)
                            f.write(chunk)
                            left -= len(chunk)
                    (dest.parent / (dest.name + ".name")).write_text(name)
                except (asyncio.IncompleteReadError, asyncio.TimeoutError, OSError):
                    try:
                        dest.unlink()
                    except OSError:
                        pass
                    return reply({"ok": False, "error": "O envio foi interrompido."}, 400)
                plan = json.loads(await self.saves_worker("plan", str(dest), name))
                return reply({"ok": True, "upload": token, "name": name, "rows": plan["rows"]})
            body = {}
            if method == "POST":
                n = int(headers.get("content-length", "0") or 0)
                if n > 256 * 1024:
                    return reply({"ok": False, "error": "corpo muito grande"}, 400)
                try:
                    raw = await asyncio.wait_for(reader.readexactly(n), 10) if n else b"{}"
                    body = json.loads(raw or b"{}")
                except (ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError):
                    return reply({"ok": False, "error": "JSON inválido"}, 400)
            if path == "/api/saves" and method == "GET":
                ports = ["--ports"] if str(query.get("ports", [""])[0]) == "1" else []  # pages that keep port subfolders
                return reply({"ok": True, **json.loads(await self.saves_worker("list", *ports))})
            if path == "/api/saves/image" and method == "GET":
                data = await self.saves_worker("image", str(query.get("ref", [""])[0])[:400], timeout=20)
                ctype = "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"
                return self._respond(writer, 200, data, ctype)
            if path == "/api/saves/download" and method == "POST":
                refs = [str(i)[:400] for i in body.get("refs") or [] if ":" in str(i)][:5000]
                if not refs and not body.get("all"):
                    return reply({"ok": False, "error": "Nenhum save escolhido."}, 400)
                every = ["--all"] + (["--ports"] if body.get("ports") else [])
                data = await self.saves_worker("pack", *(every if body.get("all") else refs), timeout=300)
                return self._respond(writer, 200, data, "application/zip")
            if path == "/api/saves/apply" and method == "POST":
                token = str(body.get("upload", ""))
                if not token.isalnum():
                    return reply({"ok": False, "error": "envio desconhecido"}, 400)
                src = self.saves_tmp() / f"saves-upload-{token}"
                if not src.is_file():
                    return reply({"ok": False, "error": "O arquivo enviado expirou. Mande de novo."}, 400)
                name = (src.parent / (src.name + ".name")).read_text()
                picks = [str(int(p)) for p in body.get("picks") or [] if str(p).isdigit()]
                try:
                    res = json.loads(await self.saves_worker("apply", str(src), name, *picks))
                finally:
                    for f in (src, src.parent / (src.name + ".name")):
                        try:
                            f.unlink()
                        except OSError:
                            pass
                log.info("saves sent from %s: %d written", writer.get_extra_info("peername"), len(res["done"]))
                return reply(res)
            return reply({"ok": False, "error": "não encontrado"}, 404)
        except SavesFailed as e:
            return reply({"ok": False, "error": str(e)}, 409)
        finally:
            if writes:
                self.saves_busy = False

    def _respond(self, writer, status: int, body: bytes, ctype: str, head_only=False):
        reason = {200: "OK", 400: "Bad Request", 403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed",
                  409: "Conflict"}.get(status, "OK")
        hdr = (f"HTTP/1.1 {status} {reason}\r\nContent-Type: {ctype}\r\nContent-Length: {len(body)}\r\n"
               "Cache-Control: no-cache\r\nAccess-Control-Allow-Origin: *\r\n"
               "Access-Control-Allow-Headers: Content-Type, X-ScreenBridge-Token, X-ScreenBridge-Key\r\n"
               "Access-Control-Allow-Methods: GET, POST, OPTIONS\r\nConnection: close\r\n\r\n")
        writer.write(hdr.encode() + (b"" if head_only else body))
        writer.close()

    def _serve_static(self, writer, path: str, head_only: bool):
        rel = path.lstrip("/") or "index.html"
        f = (self.web_root / rel).resolve()
        if self.web_root not in f.parents or not f.is_file():
            self._respond(writer, 404, b"not found", "text/plain")
            return
        ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._respond(writer, 200, f.read_bytes(), ctype, head_only)

    async def handle_ws(self, reader, writer, headers, device_key: str = "", guest: bool = False, gkey: str = "",
                        play: dict | None = None):
        key = headers.get("sec-websocket-key")
        if not key:
            self._respond(writer, 400, b"bad request", "text/plain")
            return
        writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Accept: {accept_key(key)}\r\n\r\n").encode())
        ws = WebSocket(reader, writer)
        c = Client(ws, writer.get_extra_info("peername"))
        from .net.links import KIND_LABELS, kind_of_ip
        try:
            kind = kind_of_ip((writer.get_extra_info("sockname") or ("",))[0])
        except Exception:  # noqa: BLE001 - not Linux
            kind = "other"
        c.link = {"kind": kind, "label": KIND_LABELS.get(kind, "Rede")}  # how this PC/iPad reaches the console
        c.local, c.key = self.is_local(writer), device_key or ""
        c.local_ip = str((writer.get_extra_info("sockname") or ("",))[0])
        if c.local_ip.startswith("::ffff:"):
            c.local_ip = c.local_ip[7:]
        if guest:
            c.guest, c.local, c.key, c.authed = True, False, "", False
            c.win = FrameWindow()
            c.link = {"kind": "internet", "label": "Internet"}
            c.device = ua_device(headers.get("user-agent", ""))
            fwd = headers.get("x-forwarded-for", "").split(",")[0].strip()
            if fwd:
                c.ip = fwd[:45]  # Funnel tells who is on the other end
            self.clients[c.id] = c
            log.info("guest %s connected (%s)", c.id, c.ip)
            if play:  # a friend's console: straight in, on the next free player (no room PIN)
                c.friend = play["id"]
                c.device = play["nick"] or "Amigo"
                c.link = {"kind": "friend", "label": "Amigo"}
                for o in [o for o in list(self.clients.values()) if o is not c and o.friend == play["id"]]:
                    # the same friend again: the hub relay handing over to a direct link, or a
                    # reconnect. The new link takes the seat; the old one goes.
                    self.drop(o, "aberta de novo")
                    self.input.release_client(o.id)
                if not self.free_players(c):
                    log.info("friend %s: no free player", play["nick"])
                    ws.send_text(json.dumps({"t": "room_full", "error": "Sala cheia: P2, P3 e P4 já têm dono."}))
                    await asyncio.sleep(0.3)   # let the message leave before the link is cut
                    self.drop(c, "sala cheia")
                    return
                self.admit_guest(c, "friend:" + play["id"], {"nick": play["nick"]})
            elif gkey and self.room.guest_ok(gkey) and len(self.guests(c)) < max(1, self.cfg.getint("room", "max_guests")):
                self.admit_guest(c, gkey)
            else:
                ws.send_text(json.dumps(self.join_info(**({"error": "full"} if gkey and self.room.guest_ok(gkey) else {}))))
        else:
            self.pairing.reload()
            c.authed = self.trusted(writer, c.key)
            c.device = self.pairing.name_of(c.key) or ua_device(headers.get("user-agent", ""))
            if c.authed and c.key:
                self.pairing.seen(c.key, c.ip)
            if not c.local:
                self.make_room(c)
            self.clients[c.id] = c
            log.info("client %s connected from %s%s", c.id, c.addr, "" if c.authed else " (waiting for the PIN)")
        try:
            if not guest:
                ws.send_text(json.dumps(self.hello_for(c) if c.authed else self.pin_info()))
            while True:
                m = await ws.recv()
                if m is None or c.dropped:
                    break
                op, payload = m
                if op != OP_TEXT:
                    continue
                try:
                    msg = json.loads(payload)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    try:
                        self.handle_message(c, msg)
                    except Exception as e:  # noqa: BLE001 - never let one bad message kill the server
                        log.warning("bad message from %s: %s", c.id, e)
        finally:
            self.rtc_stop(c)
            if self.clients.get(c.id) is c:
                self.clients.pop(c.id)
            if self.input.release_client(c.id):
                self.broadcast_json(self.input.players_state())
            if c.guest or c.nick:
                self.broadcast_room()
            self.update_demand()
            self.update_audio()
            await ws.close()
            log.info("client %s disconnected", c.id)

    # -- lifecycle -------------------------------------------------------------------
    async def port80_watch(self):
        """The system's own service turned on later (Arch-R file manager): give port 80 back."""
        while self.alt_server is not None:
            await asyncio.sleep(10)
            owner = port80_owner()
            if owner:
                self.alt_server.close()
                self.alt_server, self.alt_port = None, 0
                log.info("port 80 given back to %s", owner)

    async def run(self):
        self.loop = asyncio.get_running_loop()
        self.priority = priority.apply(self.cfg)
        host = self.cfg.get("server", "host")
        server = await asyncio.start_server(self.handle_conn, host, self.port, reuse_address=True)
        alt = None
        extra = self.cfg.getint("server", "extra_port") if self.cfg.get("server", "extra_port") else 0
        owner = port80_owner() if extra == 80 else ""
        if owner:
            log.info("port 80 left to %s; only %d", owner, self.port)
        elif extra and extra != self.port and (extra >= 1024 or (sys.platform.startswith("linux") and os.geteuid() == 0)):
            # Port 80 too (http://IP/ with no number): some networks and filters pass
            # only the usual web ports. Optional: skipped if it is taken or not allowed.
            try:
                alt = await asyncio.start_server(self.handle_conn, host, extra, reuse_address=True)
                self.alt_port = extra
                log.info("also listening on port %d", extra)
            except OSError as e:
                log.info("port %d not available (%s); only %d", extra, e.strerror or e, self.port)
        guest_srv = None
        if self.guest_port:
            try:  # 127.0.0.1 only: reached through Tailscale Funnel, never straight from the network
                guest_srv = await asyncio.start_server(self.handle_guest_conn, "127.0.0.1", self.guest_port,
                                                       reuse_address=True)
                log.info("online room: guests on 127.0.0.1:%d", self.guest_port)
                # ScreenBridge's own tailscaled (if it had to run one) comes back with it
                self.loop.run_in_executor(None, self.funnel.autostart)
            except OSError as e:
                log.warning("online room off: port %d (%s)", self.guest_port, e.strerror or e)
                self.guest_port = 0
        disc = None
        if self.cfg.getbool("system", "discovery"):
            try:
                disc = await start_responder(self.cfg.getint("system", "discovery_port"), self.discovery_info)
            except OSError as e:
                log.warning("discovery disabled: %s", e)
        self.pump.start()
        self.audio.start()
        self.conn.start()
        asyncio.create_task(self.stats_loop())
        if alt and extra == 80:
            self.alt_server = alt
            asyncio.create_task(self.port80_watch())
        if self.rtc_lib is not None:
            asyncio.create_task(self.rtc_watchdog())
        urls = ", ".join(f"http://{ip}:{self.port}/" for ip in local_ipv4_addresses(self.conn.prefer())) \
            or f"http://<ip>:{self.port}/"
        log.info("ScreenBridge %s listening on %s:%d  ->  open %s", __version__, host, self.port, urls)
        stop = self.stop_event = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                self.loop.add_signal_handler(sig, stop.set)
            except (NotImplementedError, RuntimeError):
                pass
        async with server:
            await stop.wait()
            # First, before anything that can wait: systemd kills us 5 s after SIGTERM, and
            # leaving "async with server" waits for every open connection (Python 3.12+).
            if sys.platform.startswith("linux"):
                try:  # RetroArch's command port goes back off with ScreenBridge (ingame.py)
                    from . import ingame
                    ingame.rest()
                except Exception as e:  # noqa: BLE001
                    log.warning("ingame: %s", e)
            server.close()
            close_clients = getattr(server, "close_clients", None)  # Python 3.13+
            if close_clients is not None:
                close_clients()
            else:
                for c in list(self.clients.values()):
                    try:
                        getattr(c.ws, "writer", None) and c.ws.writer.close()
                    except Exception:  # noqa: BLE001
                        pass
        if self.alt_server is not None:
            self.alt_server.close()
        if guest_srv is not None:
            guest_srv.close()
        log.info("shutting down")
        if self.live is not None:
            self.live.stop()
        if self.guest_port and self.room.auto_off and self.funnel_state.get("on"):
            # ScreenBridge stopping closes the room too (nobody would answer the link)
            try:
                self.room.change_pin()
                self.funnel.set(False)
                log.info("room: closed with ScreenBridge")
            except Exception as e:  # noqa: BLE001
                log.warning("room: could not close: %s", e)
        self.pump.stop_flag = True
        self.demand.set()
        self.pump.join(timeout=2)
        self.audio.stop()
        self.input.close()
        self.conn.close()  # undo cable addresses / USB mode
        self.wifi_ps.idle()
        if disc:
            disc.close()

    def discovery_info(self) -> dict:
        return {"service": "screenbridge", "version": __version__, "name": self.cfg.get("server", "name"),
                "hostname": socket.gethostname(), "port": self.port, "token_required": bool(self.token),
                "pin_required": self.pairing.enabled}


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog="screenbridge", description="ScreenBridge server (runs on the R36S)")
    ap.add_argument("--config", help="path to screenbridge.conf")
    ap.add_argument("--port", type=int)
    ap.add_argument("--capture", choices=["auto", "drm", "fbdev", "synthetic"])
    ap.add_argument("--fps", type=int)
    ap.add_argument("--quality", type=int)
    ap.add_argument("--scale", type=float)
    ap.add_argument("--input", choices=["auto", "uinput", "simulated", "none"])
    ap.add_argument("--no-discovery", action="store_true")
    ap.add_argument("--diagnose", action="store_true", help="probe capture/encode/input and exit")
    ap.add_argument("-v", "--verbose", action="store_true")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname).1s %(name)s: %(message)s", datefmt="%H:%M:%S")
    overrides = {
        "server": {"port": args.port},
        "capture": {"backend": args.capture},
        "stream": {"fps": args.fps, "quality": args.quality, "scale": args.scale},
        "input": {"backend": args.input},
        "system": {"discovery": "false" if args.no_discovery else None},
    }
    cfg = config_mod.load(args.config, overrides)
    if args.diagnose:
        from .diagnose import run as run_diag
        return run_diag(cfg)
    log.info("config sources: %s", cfg.sources or ["built-in defaults"])
    try:
        if settings_store.upgrade_old_defaults(cfg):
            cfg = config_mod.load(args.config, overrides)
            log.info("Equilibrado updated (quality 80, 3 frames in flight)")
    except (OSError, ValueError) as e:
        log.warning("could not update the config: %s", e)
    try:
        if config_mod.migrate_hub():   # installs from before 0.2.41 had no friends hub
            cfg = config_mod.load(args.config, overrides)
            log.info("friends hub set to %s", config_mod.DEFAULT_HUB_URL)
    except Exception as e:  # noqa: BLE001 - friends through Tailscale still work
        log.warning("could not set the friends hub: %s", e)
    app = App(cfg)
    try:
        asyncio.run(app.run())
    except KeyboardInterrupt:
        pass
    except OSError as e:
        log.error("%s", e)
        return 1
    if app.restart_requested:
        log.info("restarting to apply new settings")
        server_dir = str(config_mod.PROJECT_ROOT / "server")
        os.environ["PYTHONPATH"] = server_dir + os.pathsep + os.environ.get("PYTHONPATH", "")
        os.chdir(server_dir)
        os.execv(sys.executable, [sys.executable, "-m", "screenbridge"] + list(argv if argv is not None else sys.argv[1:]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
