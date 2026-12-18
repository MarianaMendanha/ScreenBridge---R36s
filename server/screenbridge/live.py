"""Many spectators: the room's picture through Cloudflare Realtime (cloud/friends-worker/src/live.js).

Without this, every spectator's page gets its own copy of every frame from the console,
over the console's upload: a few people at most. With it, the console sends each frame
once, on one WebRTC DataChannel to Cloudflare's SFU, and every spectator's page pulls that
channel from Cloudflare. The friends Worker holds the Realtime secret and opens the SFU
sessions; the console only sees session ids and SDP.

What goes on the channel is the same binary frame message the WebSocket carries
(streaming/protocol.py): a whole JPEG every KEY_S seconds (so a page that just joined, or
lost a message, has a picture soon) and patches on the last frame in between.

Data: the free allowance is 1,000 GB a month. Every REPORT_S the console tells the Worker
how much it sent times how many pages watch through Cloudflare; past the cap the Worker
says no and the pages fall back to the WebSocket.

Uses the WebRTC library of the "com WebRTC" console package (streaming/rtc.py); without it
nothing here starts.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time

from .streaming.rtc import RTC_GATHERING_COMPLETE, RtcLib, _Config, _DcInit  # noqa: F401

log = logging.getLogger("screenbridge.live")

KEY_S = 2.0               # a whole picture at least this often
REPORT_S = 60.0
RETRY_S = 600.0           # after a refusal (not set up, cap reached) try again this much later
STUN = b"stun:stun.cloudflare.com:3478"
OVERHEAD = 1.08           # SCTP/DTLS/UDP headers on top of the message bytes


class SfuPeer:
    """The console's side of one SFU session: answers the SFU's offer, then opens the
    negotiated channel the Worker allocated. Same callback shape as rtc.RtcPeer."""

    def __init__(self, rtc: RtcLib, on_event):
        self.rtc, self.on_event = rtc, on_event
        self.open = self.closed = False
        self.max_message = 65536
        self.dc = -1
        self.answer_sdp = None
        self.gathered = threading.Event()
        L = rtc.lib
        servers = (ctypes.c_char_p * 1)(STUN)
        cfg = _Config()
        cfg.iceServers, cfg.iceServersCount = servers, 1
        self._servers = servers
        self.pc = L.rtcCreatePeerConnection(ctypes.byref(cfg))
        if self.pc < 0:
            raise RuntimeError(f"rtcCreatePeerConnection: {self.pc}")
        with rtc.lock:
            rtc.peers[self.pc] = self
        L.rtcSetGatheringStateChangeCallback(self.pc, rtc._cb["gather"])
        L.rtcSetStateChangeCallback(self.pc, rtc._cb["state"])

    def _emit(self, ev):
        if not self.closed or ev.get("t") == "closed":
            self.on_event(ev)

    def _offer_ready(self):  # gathering complete: our answer has every address in it
        buf = ctypes.create_string_buffer(16384)
        n = self.rtc.lib.rtcGetLocalDescription(self.pc, buf, len(buf))
        if n > 0:
            self.answer_sdp = buf.value.decode()
        self.gathered.set()

    def take_offer(self, sdp: str, wait: float = 10.0) -> str:
        rc = self.rtc.lib.rtcSetRemoteDescription(self.pc, sdp.encode(), b"offer")
        if rc < 0:
            raise RuntimeError(f"rtcSetRemoteDescription: {rc}")
        if not self.gathered.wait(wait) or not self.answer_sdp:
            raise RuntimeError("sem resposta local")
        return self.answer_sdp

    def open_channel(self, stream: int, name: str = "frames", life_ms: int = 1500) -> None:
        L = self.rtc.lib
        init = _DcInit()
        init.reliability.unordered = False
        init.reliability.unreliable = True       # partial reliability: give up after life_ms
        init.reliability.maxPacketLifeTime = life_ms
        init.negotiated = True
        init.manualStream = True
        init.stream = stream
        self.dc = L.rtcCreateDataChannelEx(self.pc, name.encode(), ctypes.byref(init))
        if self.dc < 0:
            raise RuntimeError(f"rtcCreateDataChannelEx: {self.dc}")
        with self.rtc.lock:
            self.rtc.peers[self.dc] = self
        for fn, cb in (("rtcSetOpenCallback", "open"), ("rtcSetClosedCallback", "closed"),
                       ("rtcSetErrorCallback", "error"), ("rtcSetMessageCallback", "msg")):
            getattr(L, fn)(self.dc, self.rtc._cb[cb])

    def buffered(self) -> int:
        if self.dc < 0:
            return 0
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
            if self.dc >= 0:
                self.rtc.peers.pop(self.dc, None)
        if self.dc >= 0:
            L.rtcDeleteDataChannel(self.dc)
        L.rtcDeletePeerConnection(self.pc)


class Publisher:
    """One stream of the room. start() connects in a thread; offer(ef, viewers) is called
    by the server for every new frame; stop() ends it and tells the Worker.

    cloud: a cloud.Cloud of this console; peer_factory(on_event) -> SfuPeer-like."""

    def __init__(self, cloud, peer_factory, clock=time.monotonic):
        self.cloud, self.peer_factory, self.clock = cloud, peer_factory, clock
        self.state = "off"        # off / connecting / live / refused / failed
        self.error = ""
        self.watch = ""           # the key spectators' pages use (given to guests over the WebSocket)
        self.peer = None
        self.seq = -1             # last frame on the channel
        self.last_key = 0.0
        self.sent = 0             # message bytes since the last report
        self.viewers = 0          # pages watching through Cloudflare (the server keeps it current)
        self.egress = 0           # estimated bytes Cloudflare sent to pages since the last report
        self.last_report = clock()
        self.retry_at = 0.0
        self.on_change = lambda: None
        self.lock = threading.Lock()

    # -- connection ---------------------------------------------------------------------------
    def start(self) -> None:
        if self.state in ("connecting", "live") or self.clock() < self.retry_at:
            return
        self.state, self.error = "connecting", ""
        threading.Thread(target=self._connect, daemon=True).start()

    def _event(self, ev) -> None:
        if ev.get("t") == "open":
            self.state = "live"
            self.seq, self.last_key = -1, 0.0
            log.info("live: on Cloudflare (max message %d)", getattr(self.peer, "max_message", 0))
            self.on_change()
        elif ev.get("t") == "closed" and self.state in ("live", "connecting"):
            self._fail(ev.get("why") or "fechou")

    def _fail(self, why: str, refused: bool = False) -> None:
        log.info("live: %s", why)
        self.error = why
        self.state = "refused" if refused else "failed"
        self.retry_at = self.clock() + (RETRY_S if refused else 30.0)
        self.watch = ""
        if self.peer is not None:
            try:
                self.peer.close()
            except Exception:  # noqa: BLE001
                pass
            self.peer = None
        self.on_change()

    def _connect(self) -> None:
        from .cloud import CloudError
        try:
            st = self.cloud.call("POST", "/v1/live/start", {})
            self.peer = self.peer_factory(self._event)
            answer = self.peer.take_offer(st["sdp"])
            rd = self.cloud.call("POST", "/v1/live/ready", {"sessionId": st["sessionId"], "sdp": answer})
            self.watch = rd["watch"]
            self.peer.open_channel(int(rd["id"]), rd.get("channel") or "frames", int(rd.get("maxPacketLifeTime") or 1500))
            self.on_change()
        except CloudError as e:
            self._fail(str(e), refused=e.status in (501, 503))
        except Exception as e:  # noqa: BLE001 - no library, no network: the WebSocket keeps working
            self._fail(str(e) or type(e).__name__)

    def stop(self) -> None:
        was = self.state
        self.state, self.watch = "off", ""
        if self.peer is not None:
            try:
                self.peer.close()
            except Exception:  # noqa: BLE001
                pass
            self.peer = None
        if was in ("connecting", "live"):
            self._report()
            threading.Thread(target=self._quiet, args=("/v1/live/stop", {}), daemon=True).start()

    def _quiet(self, path, body):
        try:
            return self.cloud.call("POST", path, body)
        except Exception:  # noqa: BLE001
            return None

    # -- frames ------------------------------------------------------------------------------
    def offer(self, ef) -> bool:
        """Put this frame on the channel when someone watches through Cloudflare."""
        if self.state != "live" or self.viewers <= 0 or self.peer is None:
            return False
        if ef.seq <= self.seq:
            return False
        if self.peer.buffered() > 512 * 1024:   # Cloudflare is not taking it fast enough: skip
            return False
        now = self.clock()
        key = self.seq < 0 or now - self.last_key >= KEY_S
        data = ef.message(-1 if key else self.seq)
        if not self.peer.send(data):
            if not key:                        # too big as patches? the next one goes whole
                self.last_key = 0.0
            return False
        if key:
            self.last_key = now
        self.seq = ef.seq
        with self.lock:
            self.sent += len(data)
            self.egress += int(len(data) * self.viewers * OVERHEAD)
        if now - self.last_report >= REPORT_S:
            self._report()
        return True

    def key_now(self) -> None:
        """A page just started watching: the next frame goes whole."""
        self.last_key = 0.0

    def _report(self) -> None:
        with self.lock:
            n, self.egress, self.sent = self.egress, 0, 0
        self.last_report = self.clock()
        if n <= 0:
            return

        def go():
            r = self._quiet("/v1/live/report", {"bytes": n})
            if r is not None and r.get("allowed") is False:
                self._fail("limite de dados do mês atingido", refused=True)
        threading.Thread(target=go, daemon=True).start()

    def info(self) -> dict:
        """What a guest's page needs to watch through Cloudflare ({} when it cannot)."""
        if self.state != "live" or not self.watch:
            return {}
        return {"hub": self.cloud.url, "watch": self.watch}
