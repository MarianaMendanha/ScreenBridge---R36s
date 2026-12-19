#!/usr/bin/env python3
"""How the picture reaches a room guest over a bad link (development machine, no console).

Runs the real server (in this process, a game-like moving picture instead of the console's
screen) and one room guest that behaves like the browser page: it acks every frame a few ms
after it arrives (the decode). Between them, a simulated link:

  ws    the guest's WebSocket through Tailscale Funnel: TCP behind a relay. Every byte the
        console writes is taken at once (tailscaled sits on the console's loopback, so the
        server never sees its socket back up) and waits in the relay's queue; the link then
        delivers it in order at `--mbit`, `--rtt`/2 later. A lost packet is sent again one
        RTT later, and everything behind it waits (head-of-line).
  live  the picture through Cloudflare Realtime (live.py): the console puts every frame on
        its channel to the SFU and the SFU hands it to the page on a reliable, ordered
        channel. Nothing from the page goes back to the console: it never slows down.
        The guest sits on P2 (a player) unless --watch.

Prints, per run: frames/s the guest got, frame size, the delay capture -> arrival (median,
p95, last 3 s), the longest gap between two frames, and how much waited in the link.

    python3 tools/remote_link_bench.py --path ws --rtt 120 --mbit 4 --loss 2 --secs 20
"""

from __future__ import annotations

import argparse
import collections
import asyncio
import json
import os
import random
import socket
import statistics
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import app as app_mod  # noqa: E402
from screenbridge import config as config_mod  # noqa: E402
from screenbridge.capture.base import CaptureSource, Frame  # noqa: E402
from screenbridge.streaming.protocol import unpack_frame_header  # noqa: E402
from screenbridge.streaming.websocket import OP_BINARY, WebSocket  # noqa: E402

MSS = 1400


class GameLike(CaptureSource):
    """640x480 that scrolls sideways (a platformer / a racing game): most of the screen
    changes every frame, with tiles and gradients so the JPEG is as heavy as a game's."""
    name = "gamelike"

    def __init__(self, width=640, height=480, speed=3, seed=7):
        self.width, self.height, self.pitch = width, height, width * 4
        self.speed, self.n = speed, 0
        rnd = random.Random(seed)
        tw = width * 2
        pal = [(rnd.randrange(40, 220), rnd.randrange(40, 220), rnd.randrange(40, 220)) for _ in range(6)]
        tiles = {(tx, ty): pal[rnd.randrange(len(pal))] for ty in range(height // 32) for tx in range(tw // 32)}
        hills = [int(height * 0.45 + 40 * ((x * 37 // 64) % 7) / 7) for x in range(tw)]
        rows = []
        for y in range(height):
            row = bytearray(tw * 4)
            for x in range(tw):
                if y < hills[x]:  # sky: a gradient, clouds as lighter blocks
                    b, g, r = 230 - y // 4, 160 - y // 6, 90 - y // 8
                    if ((x // 48) * 5 + (y // 24) * 3) % 11 == 0:
                        b, g, r = 245, 240, 235
                    d = 0
                else:             # ground: tiles with a 2x2-pixel pattern (scaled-up retro art)
                    b, g, r = tiles[(x // 32, y // 32)]
                    d = (((x // 2) * 7 + (y // 2) * 13) % 9) * 3 - 12
                o = x * 4
                row[o] = max(0, min(255, b + d))
                row[o + 1] = max(0, min(255, g + d))
                row[o + 2] = max(0, min(255, r + d))
            rows.append(bytes(row))
        self.rows, self.tw = rows, tw

    def grab(self) -> Frame:
        t0 = time.monotonic()
        self.n += 1
        off = (self.n * self.speed) % (self.tw - self.width) * 4
        data = b"".join(r[off:off + self.pitch] for r in self.rows)
        return Frame(data, self.width, self.height, self.pitch, "BGRX", t_capture=t0 * 1000.0,
                     capture_ms=(time.monotonic() - t0) * 1000.0)

    def describe(self):
        return {"backend": self.name, "width": self.width, "height": self.height, "fmt": "BGRX"}


class Link:
    """One direction of a simulated path: in-order delivery at a byte rate, a fixed
    one-way delay, and lost packets resent one RTT later (holding what follows)."""

    def __init__(self, loop, deliver, owd_s, rate_bps, loss, rtt_s, rnd):
        self.loop, self.deliver = loop, deliver
        self.owd, self.rate, self.loss, self.rtt, self.rnd = owd_s, rate_bps, loss, rtt_s, rnd
        self.free_at = 0.0       # when the bottleneck finishes what it already has
        self.last_out = 0.0      # in order: nothing arrives before what was sent earlier
        self.queued = 0          # bytes taken but not delivered yet
        self.max_queued = 0
        self.fifo = collections.deque()

    def put(self, data: bytes):
        now = self.loop.time()
        for i in range(0, len(data), MSS):
            seg = data[i:i + MSS]
            start = max(now, self.free_at)
            self.free_at = start + (len(seg) * 8 / self.rate if self.rate else 0.0)
            out = self.free_at + self.owd
            if self.loss and self.rnd.random() < self.loss:
                out += self.rtt + 0.2 * self.rtt  # noticed by dup acks, sent again
            out = max(out, self.last_out)
            self.last_out = out
            self.queued += len(seg)
            self.max_queued = max(self.max_queued, self.queued)
            self.fifo.append((out, seg))
            self.loop.call_at(out, self._out)

    def _out(self):  # FIFO: timers due at the same moment may fire in any order
        now = self.loop.time()
        while self.fifo and self.fifo[0][0] <= now + 1e-9:
            _, seg = self.fifo.popleft()
            self.queued -= len(seg)
            self.deliver(seg)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start_server(args):
    app_mod.create_source = lambda cfg, pointer: GameLike()
    port, gport = free_port(), free_port()
    over = {"server": {"port": port, "host": "127.0.0.1"}, "capture": {"backend": "synthetic"},
            "input": {"backend": "simulated"}, "system": {"discovery": "false", "nice": ""},
            "stream": {"fps": args.fps, "quality": args.quality, "subsampling": args.sub,
                       "max_inflight": args.inflight, "webrtc": "off"},
            "room": {"public_url": "https://bench.example.test"}}
    import tempfile
    from screenbridge import room as room_mod
    app = app_mod.App(config_mod.load(None, over))
    app.guest_port = gport
    app.funnel = room_mod.Funnel(gport, public_url="https://bench.example.test")
    app.room = room_mod.Room(os.path.join(tempfile.mkdtemp(), "room.json"))
    app.game_probe = lambda: True
    loop = asyncio.new_event_loop()
    threading.Thread(target=lambda: (asyncio.set_event_loop(loop), loop.run_until_complete(app.run())),
                     daemon=True).start()
    for _ in range(200):
        try:
            socket.create_connection(("127.0.0.1", gport), 0.1).close()
            break
        except OSError:
            time.sleep(0.05)
    return app, loop, gport


async def proxy(listen_port, target_port, args, stats):
    """Guest <-> server through the simulated link (down = console -> guest)."""
    loop = asyncio.get_event_loop()
    rnd = random.Random(args.seed)
    owd, rtt = args.rtt / 2000.0, args.rtt / 1000.0

    async def handle(cr, cw):
        sr, sw = await asyncio.open_connection("127.0.0.1", target_port)
        down = Link(loop, cw.write, owd, args.mbit * 1e6, args.loss / 100.0, rtt, rnd)
        up = Link(loop, sw.write, owd, 0, args.loss / 100.0, rtt, rnd)
        stats["down"] = down

        async def pump(r, link):
            try:
                while True:
                    d = await r.read(65536)
                    if not d:
                        break
                    link.put(d)
            except (ConnectionError, OSError):
                pass
        await asyncio.gather(pump(sr, down), pump(cr, up))

    return await asyncio.start_server(handle, "127.0.0.1", listen_port)


async def recv_json(ws, t):
    while True:
        op, p = await asyncio.wait_for(ws.recv(), 10)
        if op != OP_BINARY:
            m = json.loads(p)
            if m.get("t") == t:
                return m


async def guest(args, app, srv_loop, gport):
    loop = asyncio.get_event_loop()
    stats: dict = {}
    port = gport
    if args.path == "ws":
        port = free_port()
        await proxy(port, gport, args, stats)
    token, _ = app.room.new_invite(24.0)
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(("GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
             "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    await r.readuntil(b"\r\n\r\n")
    ws = WebSocket(r, w, client_side=True)
    await recv_json(ws, "room_join")
    ws.send_text(json.dumps({"t": "room_join", "invite": token, "pin": app.room.pin, "nick": "Bench"}))
    await recv_json(ws, "room_joined")
    await recv_json(ws, "hello")

    got = []   # (arrival ms, capture ms, bytes)
    if args.path == "live":
        # Cloudflare: the real Publisher, its channel to the SFU taken at once (the console's
        # upload is not the problem here), the SFU -> page leg as a reliable ordered link.
        from screenbridge.live import Publisher
        rnd = random.Random(args.seed)
        down = Link(loop, lambda b: None, args.rtt / 2000.0, args.mbit * 1e6, args.loss / 100.0,
                    args.rtt / 1000.0, rnd)
        stats["down"] = down

        class Peer:
            open, closed, max_message = True, False, 262144

            def buffered(self):
                return 0

            def send(self, data):
                tc, n = unpack_frame_header(data)["t_capture"], len(data)
                loop.call_soon_threadsafe(_sfu, data, tc, n)
                return True

            def close(self):
                pass

        def _sfu(data, tc, n):  # the whole message arrives with its last byte
            down.put(data)
            loop.call_at(down.last_out, lambda: got.append((time.monotonic() * 1000.0, tc, n)))

        pub = Publisher(type("Cloud", (), {"url": "https://hub.example.test"})(), None)
        pub.state, pub.peer, pub.watch = "live", Peer(), "bench"
        app.live = pub
        if args.watch:  # a spectator (a player's picture comes over the WebSocket since 0.2.40)
            ws.send_text(json.dumps({"t": "room_seat", "play": False}))
            await asyncio.sleep(0.3)
        ws.send_text(json.dumps({"t": "live_on"}))
    ws.send_text(json.dumps({"t": "start"}))

    async def reader():
        while True:
            m = await ws.recv()
            if m is None:
                return
            op, p = m
            if op != OP_BINARY or p[1] == 3:  # json, sound
                continue
            h = unpack_frame_header(p)
            now = time.monotonic() * 1000.0
            got.append((now, h["t_capture"], len(p)))
            await asyncio.sleep(args.decode_ms / 1000.0)
            ws.send_text(json.dumps({"t": "ack", "seq": h["seq"], "tc": h["t_capture"], "decode_ms": args.decode_ms}))

    async def pinger():
        while True:  # the page's ping every second (keeps the link alive)
            ws.send_text(json.dumps({"t": "ping", "id": 1}))
            await asyncio.sleep(1.0)

    tasks = [asyncio.ensure_future(reader()), asyncio.ensure_future(pinger())]
    await asyncio.sleep(args.secs)
    for t in tasks:
        t.cancel()
    return got, stats


def report(args, got, stats, app):
    t0 = got[0][0] if got else 0
    warm = [g for g in got if g[0] - t0 > 2000]  # first 2 s: start-up
    if len(warm) < 2:
        return {"error": "few frames", "frames": len(got)}
    dur = (warm[-1][0] - warm[0][0]) / 1000.0
    lat = [a - c for a, c, _ in warm]
    tail = [a - c for a, c, _ in warm if a > warm[-1][0] - 3000]
    gaps = [b[0] - a[0] for a, b in zip(warm, warm[1:])]
    q = sorted(lat)
    down = stats.get("down")
    return {
        "path": args.path, "rtt_ms": args.rtt, "mbit": args.mbit, "loss_pct": args.loss,
        "inflight": args.inflight, "quality": args.quality,
        "fps": round((len(warm) - 1) / dur, 1),
        "kb_frame": round(statistics.mean(n for *_, n in warm) / 1024, 1),
        "mbit_used": round(sum(n for *_, n in warm) * 8 / dur / 1e6, 2),
        "delay_ms_median": round(statistics.median(lat)),
        "delay_ms_p95": round(q[int(len(q) * 0.95) - 1]),
        "delay_ms_last3s": round(statistics.mean(tail)) if tail else None,
        "gap_ms_max": round(max(gaps)),
        "gap_ms_p95": round(sorted(gaps)[int(len(gaps) * 0.95) - 1]),
        "link_max_queued_kb": round(down.max_queued / 1024) if down else None,
        "capture_fps": round(app.pump.cap_rate.rate, 1),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", choices=("ws", "live"), default="ws")
    ap.add_argument("--rtt", type=float, default=120.0, help="ms, round trip")
    ap.add_argument("--mbit", type=float, default=4.0, help="console -> guest, Mbit/s")
    ap.add_argument("--loss", type=float, default=0.0, help="%% of packets lost (each way)")
    ap.add_argument("--secs", type=float, default=15.0)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--quality", type=int, default=85)
    ap.add_argument("--sub", default="444")
    ap.add_argument("--inflight", type=int, default=2)
    ap.add_argument("--decode-ms", type=float, default=4.0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--watch", action="store_true", help="the guest only watches (live: Cloudflare)")
    args = ap.parse_args()
    app, srv_loop, gport = start_server(args)
    got, stats = asyncio.new_event_loop().run_until_complete(guest(args, app, srv_loop, gport))
    print(json.dumps(report(args, got, stats, app)))
    app.pump.stop_flag = True
    app.demand.set()


if __name__ == "__main__":
    main()
