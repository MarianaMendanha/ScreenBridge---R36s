"""End-to-end test: real server (synthetic capture, simulated input) over TCP."""

import asyncio
import json
import os
import socket
import sys
import threading
import time
import unittest
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import config as config_mod  # noqa: E402
from screenbridge.app import App  # noqa: E402
from screenbridge.streaming.delta import parse_patches  # noqa: E402
from screenbridge.streaming.protocol import BASE_ALL, KIND_JPEG, KIND_PATCHES, unpack_frame_header  # noqa: E402
from screenbridge.streaming.websocket import OP_BINARY, WebSocket  # noqa: E402


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class ServerThread:
    def __init__(self, **server_over):
        self.port = free_port()
        over = {"server": {"port": self.port, "host": "127.0.0.1", **server_over},
                "capture": {"backend": "synthetic"}, "input": {"backend": "simulated"},
                "system": {"discovery": "false", "nice": ""}, "stream": {"fps": 60}}
        self.app = App(config_mod.load(None, over))
        self.loop = asyncio.new_event_loop()
        self.t = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self.app.run())

    def __enter__(self):
        self.t.start()
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.1).close()
                return self
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("server did not start")

    def __exit__(self, *a):
        self.app.pump.stop_flag = True
        self.app.demand.set()


async def ws_connect(port, path="/ws"):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write((f"GET {path} HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
             "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    status = (await r.readuntil(b"\r\n\r\n")).split(b"\r\n")[0]
    return status, WebSocket(r, w, client_side=True)


async def next_json(ws, t):
    while True:
        op, p = await asyncio.wait_for(ws.recv(), 5)
        if op != OP_BINARY:
            m = json.loads(p)
            if m["t"] == t:
                return m


class TestEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ServerThread().__enter__()

    def test_static_and_info(self):
        base = f"http://127.0.0.1:{self.srv.port}"
        html = urllib.request.urlopen(base + "/").read()
        self.assertIn(b"ScreenBridge", html)
        info = json.loads(urllib.request.urlopen(base + "/api/info").read())
        self.assertEqual(info["server"], "ScreenBridge")
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/../../server/screenbridge/app.py")

    def test_https_attempt_is_refused_at_once(self):
        """Safari tries https:// first: closing right away lets it fall back to http://."""
        import ssl
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        t0 = time.monotonic()
        with socket.create_connection(("127.0.0.1", self.srv.port), timeout=8) as s:
            with self.assertRaises((ssl.SSLError, OSError)):
                ctx.wrap_socket(s, server_hostname="127.0.0.1")
        self.assertLess(time.monotonic() - t0, 1.0)
        # and plain http keeps working afterwards
        html = urllib.request.urlopen(f"http://127.0.0.1:{self.srv.port}/").read()
        self.assertIn(b"ScreenBridge", html)

    def test_stream_ack_settings_input(self):
        async def run():
            status, ws = await ws_connect(self.srv.port)
            self.assertIn(b"101", status)
            hello = await next_json(ws, "hello")
            self.assertIn("touch", hello["input"]["modes"])
            ws.send_text(json.dumps({"t": "start"}))
            seqs, kinds = [], []
            t0 = time.monotonic()
            while len(seqs) < 20:
                op, p = await asyncio.wait_for(ws.recv(), 5)
                if op == OP_BINARY:
                    h = unpack_frame_header(p)
                    kinds.append(h["kind"])
                    if h["kind"] == KIND_JPEG:
                        self.assertEqual(p[28:30], b"\xff\xd8")
                    else:  # only the strips that changed, each a JPEG, inside the frame
                        self.assertEqual(h["kind"], KIND_PATCHES)
                        base, parts = parse_patches(p[28:])
                        self.assertTrue(parts)
                        self.assertTrue(base == BASE_ALL or base < h["seq"])
                        for y, ph, jpeg in parts:
                            self.assertEqual(jpeg[:2], b"\xff\xd8")
                            self.assertLessEqual(y + ph, h["height"])
                            self.assertEqual(y % 16, 0)
                    seqs.append(h["seq"])
                    ws.send_text(json.dumps({"t": "ack", "seq": h["seq"], "tc": h["t_capture"]}))
            self.assertEqual(seqs, sorted(seqs))
            self.assertEqual(kinds[0], KIND_JPEG)          # a new viewer gets the whole picture first
            self.assertIn(KIND_PATCHES, kinds)              # then only what moves (the synthetic block)
            self.assertLess(time.monotonic() - t0, 5)
            # settings are clamped and broadcast
            ws.send_text(json.dumps({"t": "settings", "quality": 500, "scale": 0.5, "fps": 20}))
            s = await next_json(ws, "settings")
            self.assertEqual((s["quality"], s["scale"], s["fps"]), (95, 0.5, 20))
            # a half-scale frame arrives
            while True:
                op, p = await asyncio.wait_for(ws.recv(), 5)
                if op == OP_BINARY:
                    h = unpack_frame_header(p)
                    ws.send_text(json.dumps({"t": "ack", "seq": h["seq"], "tc": h["t_capture"]}))
                    if h["width"] == 320:
                        break
            # touch reaches the input backend
            ws.send_text(json.dumps({"t": "input", "kind": "touch", "action": "down", "x": 0.25, "y": 0.8}))
            await asyncio.sleep(0.2)
            self.assertEqual((self.srv.app.pointer.x, self.srv.app.pointer.y, self.srv.app.pointer.down),
                             (0.25, 0.8, True))
            stats = await next_json(ws, "stats")
            self.assertIn("e2e_ms", stats)
            ws.send_text(json.dumps({"t": "settings", "quality": 70, "scale": 1.0, "fps": 60}))
            await ws.close()
            await asyncio.sleep(0.3)
            self.assertFalse(self.srv.app.pointer.down, "touch must be released when the client leaves")
        asyncio.run(run())

    def test_no_capture_without_viewers(self):
        time.sleep(0.5)
        app = self.srv.app
        if not any(c.streaming for c in app.clients.values()):
            n = app.pump.seq
            time.sleep(0.5)
            self.assertEqual(app.pump.seq, n, "pump must idle with no streaming clients")


class TestToken(unittest.TestCase):
    def test_token_required(self):
        with ServerThread(token="s3cret") as srv:
            async def run():
                status, rejected = await ws_connect(srv.port)
                self.assertIn(b"403", status)
                rejected.writer.close()
                status, ws = await ws_connect(srv.port, "/ws?token=s3cret")
                self.assertIn(b"101", status)
                await ws.close()
            asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
