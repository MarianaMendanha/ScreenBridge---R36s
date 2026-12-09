"""Frames over WebRTC (optional: each viewer turns it on in its settings).

Why: the WebSocket runs on TCP, which delivers everything in order. When the
Wi-Fi loses a packet, every frame behind it waits for the resend (tens to
hundreds of ms): a hitch. A WebRTC data channel set to unordered, no resends
just drops that frame and the next one shows on time. Signalling (offer,
answer, candidates) and the viewer's acks keep using the WebSocket.

Uses libdatachannel (MPL-2.0) through ctypes. The library ships only in the
"com WebRTC" console package (vendor/linux-aarch64/libdatachannel.so.0.24, see
tools/build_libdatachannel.sh); without it `RtcLib.load()` returns None and the
server simply never offers WebRTC.

Threads: libdatachannel calls back from its own thread; every callback here
only hands the event to `on_event`, which the server marshals onto its loop.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
import platform
import threading

log = logging.getLogger("screenbridge.rtc")

RTC_CONNECTED, RTC_DISCONNECTED, RTC_FAILED, RTC_CLOSED = 2, 3, 4, 5
RTC_GATHERING_COMPLETE = 2
RTC_LOG_WARNING = 3

_DESC_CB = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p)
_STATE_CB = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_int, ctypes.c_void_p)
_ID_CB = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_void_p)
_ERR_CB = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p)
_MSG_CB = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
_LOG_CB = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p)


class _Config(ctypes.Structure):  # rtcConfiguration (libdatachannel 0.24)
    _fields_ = [
        ("iceServers", ctypes.POINTER(ctypes.c_char_p)), ("iceServersCount", ctypes.c_int),
        ("proxyServer", ctypes.c_char_p), ("bindAddress", ctypes.c_char_p),
        ("certificateType", ctypes.c_int), ("iceTransportPolicy", ctypes.c_int),
        ("enableIceTcp", ctypes.c_bool), ("enableIceUdpMux", ctypes.c_bool),
        ("disableAutoNegotiation", ctypes.c_bool), ("forceMediaTransport", ctypes.c_bool),
        ("portRangeBegin", ctypes.c_uint16), ("portRangeEnd", ctypes.c_uint16),
        ("mtu", ctypes.c_int), ("maxMessageSize", ctypes.c_int),
    ]


class _Reliability(ctypes.Structure):
    _fields_ = [("unordered", ctypes.c_bool), ("unreliable", ctypes.c_bool),
                ("maxPacketLifeTime", ctypes.c_uint), ("maxRetransmits", ctypes.c_uint)]


class _DcInit(ctypes.Structure):
    _fields_ = [("reliability", _Reliability), ("protocol", ctypes.c_char_p),
                ("negotiated", ctypes.c_bool), ("manualStream", ctypes.c_bool), ("stream", ctypes.c_uint16)]


def _candidates() -> list:
    env = os.environ.get("SCREENBRIDGE_RTC_LIB")
    arch = {"arm64": "aarch64"}.get(platform.machine(), platform.machine())
    d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor",
                     f"{platform.system().lower()}-{arch}")
    out = [env] if env else []
    out += [os.path.join(d, "libdatachannel.so.0.24")]
    found = ctypes.util.find_library("datachannel")
    if found:
        out.append(found)
    return out


class RtcLib:
    """The loaded library and the C callbacks (shared by every peer)."""

    _instance = None

    def __init__(self, lib: ctypes.CDLL, path: str):
        self.lib, self.path = lib, path
        self.peers: dict[int, "RtcPeer"] = {}   # pc id and dc id -> peer
        self.lock = threading.Lock()
        L = lib
        L.rtcCreatePeerConnection.argtypes = [ctypes.POINTER(_Config)]
        L.rtcCreateDataChannelEx.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.POINTER(_DcInit)]
        L.rtcSetRemoteDescription.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_char_p]
        L.rtcAddRemoteCandidate.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_char_p]
        L.rtcGetLocalDescription.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        L.rtcSendMessage.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        for name in ("rtcGetBufferedAmount", "rtcClose", "rtcDeleteDataChannel", "rtcClosePeerConnection",
                     "rtcDeletePeerConnection", "rtcGetRemoteMaxMessageSize"):
            getattr(L, name).argtypes = [ctypes.c_int]
        # keep the C callbacks alive for the life of the process
        self._cb = {
            "gather": _STATE_CB(self._on_gather), "state": _STATE_CB(self._on_state),
            "open": _ID_CB(self._on_open), "closed": _ID_CB(self._on_closed),
            "error": _ERR_CB(self._on_error), "msg": _MSG_CB(self._on_msg), "log": _LOG_CB(self._on_log),
        }
        L.rtcInitLogger(RTC_LOG_WARNING, self._cb["log"])
        # one worker thread is plenty for one or two viewers and leaves the
        # console's other cores to the game
        if hasattr(L, "rtcSetThreadPoolSize"):
            L.rtcSetThreadPoolSize(1)

    @classmethod
    def load(cls, path: str | None = None) -> "RtcLib | None":
        if cls._instance is not None:
            return cls._instance
        for cand in ([path] if path else _candidates()):
            if not cand or (os.sep in cand and not os.path.exists(cand)):
                continue
            try:
                lib = ctypes.CDLL(cand)
                lib.rtcCreatePeerConnection  # noqa: B018 - is it really libdatachannel?
            except (OSError, AttributeError) as e:
                log.info("WebRTC library %s not usable: %s", cand, e)
                continue
            cls._instance = cls(lib, cand)
            log.info("WebRTC: %s", cand)
            return cls._instance
        return None

    # -- C callbacks (libdatachannel thread) ----------------------------------
    def _peer(self, i):
        with self.lock:
            return self.peers.get(i)

    def _on_log(self, level, msg):
        log.debug("libdatachannel: %s", (msg or b"").decode(errors="replace"))

    def _on_gather(self, pc, state, _ptr):
        p = self._peer(pc)
        if p and state == RTC_GATHERING_COMPLETE:
            p._offer_ready()

    def _on_state(self, pc, state, _ptr):
        p = self._peer(pc)
        if p and state in (RTC_DISCONNECTED, RTC_FAILED, RTC_CLOSED):
            p._emit({"t": "closed", "why": {RTC_DISCONNECTED: "desconectou", RTC_FAILED: "falhou"}.get(state, "fechou")})

    def _on_open(self, dc, _ptr):
        p = self._peer(dc)
        if p:
            p.open = True
            mx = self.lib.rtcGetRemoteMaxMessageSize(p.pc)
            p.max_message = mx if mx > 0 else 65536
            p._emit({"t": "open"})

    def _on_closed(self, dc, _ptr):
        p = self._peer(dc)
        if p:
            p.open = False
            p._emit({"t": "closed", "why": "fechou"})

    def _on_error(self, dc, err, _ptr):
        p = self._peer(dc)
        if p:
            p._emit({"t": "closed", "why": (err or b"erro").decode(errors="replace")})

    def _on_msg(self, dc, data, size, _ptr):
        pass  # viewers answer over the WebSocket


class RtcPeer:
    """One viewer's connection: a data channel the server offers."""

    def __init__(self, rtc: RtcLib, on_event):
        self.rtc, self.on_event = rtc, on_event
        self.open = False
        self.closed = False
        self.max_message = 65536
        L = rtc.lib
        cfg = _Config()  # no STUN/TURN: console and viewer are on the same network
        self.pc = L.rtcCreatePeerConnection(ctypes.byref(cfg))
        if self.pc < 0:
            raise RuntimeError(f"rtcCreatePeerConnection: {self.pc}")
        with rtc.lock:
            rtc.peers[self.pc] = self
        L.rtcSetGatheringStateChangeCallback(self.pc, rtc._cb["gather"])
        L.rtcSetStateChangeCallback(self.pc, rtc._cb["state"])
        init = _DcInit()
        init.reliability.unordered = True     # a late frame is useless: never wait for one
        init.reliability.unreliable = True
        init.reliability.maxRetransmits = 0   # and never resend a lost one
        self.dc = L.rtcCreateDataChannelEx(self.pc, b"frames", ctypes.byref(init))
        if self.dc < 0:
            self.close()
            raise RuntimeError(f"rtcCreateDataChannelEx: {self.dc}")
        with rtc.lock:
            rtc.peers[self.dc] = self
        for name, cb in (("rtcSetOpenCallback", "open"), ("rtcSetClosedCallback", "closed"),
                         ("rtcSetErrorCallback", "error"), ("rtcSetMessageCallback", "msg")):
            getattr(L, name)(self.dc, rtc._cb[cb])
        # creating the channel starts the offer; _offer_ready() sends it once
        # all local addresses are in it (no trickle needed on a LAN)

    def _emit(self, ev):
        if not self.closed or ev.get("t") == "closed":
            self.on_event(ev)

    def _offer_ready(self):
        buf = ctypes.create_string_buffer(16384)
        n = self.rtc.lib.rtcGetLocalDescription(self.pc, buf, len(buf))
        if n > 0:
            self._emit({"t": "offer", "sdp": buf.value.decode()})

    def answer(self, sdp: str) -> None:
        rc = self.rtc.lib.rtcSetRemoteDescription(self.pc, sdp.encode(), b"answer")
        if rc < 0:
            raise RuntimeError(f"rtcSetRemoteDescription: {rc}")

    def add_candidate(self, cand: str, mid: str | None) -> None:
        # Browsers hide their address behind a random name.local; the console
        # cannot resolve it, and does not need to: the browser's first check
        # tells it the real address (peer-reflexive candidate).
        if not cand or ".local" in cand:
            return
        self.rtc.lib.rtcAddRemoteCandidate(self.pc, cand.encode(), (mid or "0").encode())

    def buffered(self) -> int:
        n = self.rtc.lib.rtcGetBufferedAmount(self.dc)
        return n if n > 0 else 0

    def send(self, data: bytes) -> bool:
        if not self.open or self.closed or len(data) > self.max_message:
            return False
        return self.rtc.lib.rtcSendMessage(self.dc, data, len(data)) >= 0

    def close(self) -> None:
        if self.closed:
            return
        self.closed, self.open = True, False
        L = self.rtc.lib
        with self.rtc.lock:
            self.rtc.peers.pop(self.pc, None)
            if getattr(self, "dc", -1) >= 0:
                self.rtc.peers.pop(self.dc, None)
        if getattr(self, "dc", -1) >= 0:
            L.rtcDeleteDataChannel(self.dc)
        L.rtcDeletePeerConnection(self.pc)
