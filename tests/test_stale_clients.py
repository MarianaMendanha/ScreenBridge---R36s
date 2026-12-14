"""Viewers that vanish without closing (USB cable pulled out, Wi-Fi gone, iPad
asleep) are dropped, so the console stops capturing and sending for them."""

import asyncio
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "server"))
sys.path.insert(0, os.path.join(ROOT, "client", "desktop"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from screenbridge import config as config_mod  # noqa: E402
from screenbridge.app import App, Client, EncodedFrame  # noqa: E402
from screenbridge.net.links import local_addresses  # noqa: E402

from test_server_e2e import ServerThread, ws_connect, next_json  # noqa: E402


class FakeWs:
    def __init__(self):
        self.binary, self.text = [], []
        self.pings = 0
        self.aborted = False
        self.backlog = 0
        self.last_rx = time.monotonic()

    def send_binary(self, d):
        self.binary.append(d)

    def send_text(self, t):
        self.text.append(json.loads(t))

    def buffered(self):
        return self.backlog

    def ping(self):
        self.pings += 1

    def abort(self):
        self.aborted = True


def make_app(**server):
    over = {"capture": {"backend": "synthetic"}, "input": {"backend": "simulated"},
            "system": {"discovery": "false", "nice": ""}, "server": server}
    return App(config_mod.load(None, over))


def add(app, ip="192.168.137.1", local_ip="192.168.137.238"):
    c = Client(FakeWs(), (ip, 50000))
    c.local_ip = local_ip
    app.clients[c.id] = c
    return c


def quiet(c, seconds, now):
    """Pretend nothing was heard from the viewer for `seconds`."""
    c.last_rx = c.ws.last_rx = now - seconds


class TestReap(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.now = time.monotonic()

    def test_quiet_viewer_is_pinged_then_dropped(self):
        c = add(self.app)
        quiet(c, 6, self.now)
        self.app.reap(self.now)
        self.assertEqual(c.ws.pings, 1)
        self.assertIn(c.id, self.app.clients)
        self.app.reap(self.now + 1)  # pinged a moment ago: not again yet
        self.assertEqual(c.ws.pings, 1)
        quiet(c, 21, self.now)
        self.app.reap(self.now)
        self.assertNotIn(c.id, self.app.clients)
        self.assertTrue(c.ws.aborted)
        self.assertIn("sem resposta", c.dropped)

    def test_a_pong_counts_as_an_answer(self):
        c = add(self.app)
        quiet(c, 30, self.now)
        c.ws.last_rx = self.now  # the browser answered the protocol ping
        self.app.reap(self.now)
        self.assertIn(c.id, self.app.clients)

    def test_viewer_on_an_address_the_console_lost_is_dropped(self):
        old = add(self.app, local_ip="192.168.137.50")
        live = add(self.app, local_ip="192.168.137.238")
        self.app.reap(self.now, {"127.0.0.1", "192.168.137.238"})
        self.assertNotIn(old.id, self.app.clients)
        self.assertIn(live.id, self.app.clients)
        self.assertIn("192.168.137.50", old.dropped)

    def test_unknown_addresses_drop_nobody(self):
        c = add(self.app, local_ip="10.0.0.9")
        self.app.reap(self.now, None)
        self.app.reap(self.now, set())
        self.assertIn(c.id, self.app.clients)

    def test_console_own_clients_are_never_dropped(self):
        c = add(self.app, ip="127.0.0.1", local_ip="127.0.0.1")
        c.local = True
        quiet(c, 999, self.now)
        self.app.reap(self.now, {"192.168.137.238"})
        self.assertIn(c.id, self.app.clients)

    def test_streaming_viewer_that_stops_confirming_is_dropped(self):
        c = add(self.app)
        self.app.handle_message(c, {"t": "start"})
        self.app.publish(EncodedFrame(1, [], 4, 4, 0.0))
        self.assertTrue(c.ack_wait)
        # still talking (pings) but no frame confirmed
        self.app.reap(c.ack_wait + 5)
        self.assertIn(c.id, self.app.clients)
        c.ws.last_rx = c.ack_wait + 11
        self.app.reap(c.ack_wait + 11)
        self.assertNotIn(c.id, self.app.clients)
        self.assertIn("confirmado", c.dropped)

    def test_still_screen_is_not_a_missing_ack(self):
        c = add(self.app)
        self.app.handle_message(c, {"t": "start"})
        self.app.publish(EncodedFrame(1, [], 4, 4, 0.0))
        self.app.handle_message(c, {"t": "ack", "seq": 1, "tc": 0})
        self.assertEqual(c.ack_wait, 0.0)
        later = time.monotonic() + 60  # screen unchanged for a minute: nothing waits for an ack
        c.ws.last_rx = later
        self.app.reap(later)
        self.assertIn(c.id, self.app.clients)
        self.app.publish(EncodedFrame(2, [], 4, 4, 0.0))  # then a new frame: the wait starts now
        self.app.reap(c.ack_wait + 1)
        self.assertIn(c.id, self.app.clients)

    def test_dropping_the_last_viewer_stops_capture(self):
        c = add(self.app)
        self.app.handle_message(c, {"t": "start"})
        self.assertTrue(self.app.demand.is_set())
        self.app.drop(c, "teste")
        self.assertFalse(self.app.demand.is_set())
        self.assertFalse(self.app.any_streaming)

    def test_same_page_reconnecting_replaces_its_old_link(self):
        old, other = add(self.app), add(self.app)
        self.app.handle_message(old, {"t": "hello", "sid": "abc"})
        self.app.handle_message(other, {"t": "hello", "sid": "xyz"})
        new = add(self.app)
        self.app.handle_message(new, {"t": "hello", "sid": "abc"})
        self.assertNotIn(old.id, self.app.clients)
        self.assertIn(other.id, self.app.clients)
        self.assertIn(new.id, self.app.clients)

    def test_connection_cap_drops_the_quietest(self):
        app = make_app(max_clients=2)
        a, b = add(app), add(app)
        quiet(a, 8, self.now)
        n = Client(FakeWs(), ("192.168.137.1", 1))
        app.make_room(n)
        self.assertNotIn(a.id, app.clients)
        self.assertIn(b.id, app.clients)
        self.assertIn("limite", a.dropped)

    def test_no_sound_piles_up_for_a_viewer_not_reading(self):
        c = add(self.app)
        c.streaming, c.audio = True, 1
        self.app._send_audio(1, b"x" * 100)
        c.ws.backlog = 10 << 20
        self.app._send_audio(1, b"x" * 100)
        self.assertEqual(len(c.ws.binary), 1)


class TestLocalAddresses(unittest.TestCase):
    def test_reads_every_local_address(self):
        trie = """Main:
  +-- 0.0.0.0/0 3 0 5
     |-- 0.0.0.0
        /0 universe UNICAST
     +-- 127.0.0.0/8 2 0 2
        +-- 127.0.0.0/31 1 0 0
           |-- 127.0.0.0
              /8 host LOCAL
           |-- 127.0.0.1
              /32 host LOCAL
     +-- 192.168.137.0/24 2 0 2
        |-- 192.168.137.238
           /32 host LOCAL
        |-- 192.168.137.61
           /32 host LOCAL
        |-- 192.168.137.255
           /32 link BROADCAST
"""
        with tempfile.NamedTemporaryFile("w", suffix=".trie", delete=False) as f:
            f.write(trie)
        try:
            self.assertEqual(local_addresses(f.name), {"127.0.0.1", "192.168.137.238", "192.168.137.61"})
        finally:
            os.unlink(f.name)
        self.assertIsNone(local_addresses("/nonexistent/fib_trie"))


class TestOverTheWire(unittest.TestCase):
    def test_old_link_of_a_reconnected_page_is_closed(self):
        with ServerThread() as srv:
            async def go():
                _, ws1 = await ws_connect(srv.port)
                await next_json(ws1, "hello")
                ws1.send_text(json.dumps({"t": "hello", "sid": "page-1"}))
                await asyncio.sleep(0.2)
                _, ws2 = await ws_connect(srv.port)
                await next_json(ws2, "hello")
                ws2.send_text(json.dumps({"t": "hello", "sid": "page-1"}))
                closed = None
                end = time.monotonic() + 5
                while time.monotonic() < end:
                    m = await asyncio.wait_for(ws1.recv(), 5)
                    if m is None:
                        closed = True
                        break
                ws2.send_text(json.dumps({"t": "ping", "id": 1}))
                ok = await next_json(ws2, "pong")
                await ws2.close()
                return closed, ok, len(srv.app.clients)
            closed, ok, _ = asyncio.run(go())
            self.assertTrue(closed)
            self.assertEqual(ok["id"], 1)  # the new link works


class TestBridgeFollowsTheConsole(unittest.TestCase):
    def test_links_to_the_old_address_are_cut(self):
        import screenbridge_desktop as desk
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(2)
        held = []
        threading.Thread(target=lambda: held.append(srv.accept()[0]), daemon=True).start()
        other = socket.socket()
        other.bind(("127.0.0.1", 0))
        other.listen(1)
        br = desk.Bridge()
        port = br.start(f"127.0.0.1:{srv.getsockname()[1]}", port=47880)
        try:
            c = socket.create_connection(("127.0.0.1", port), timeout=3)
            for _ in range(50):
                if br.links:
                    break
                time.sleep(0.05)
            self.assertEqual(len(br.links), 1)
            br.start(f"127.0.0.1:{other.getsockname()[1]}")  # console came back on a new address
            c.settimeout(3)
            self.assertEqual(c.recv(10), b"")  # the page sees the link drop and reconnects
        finally:
            br.stop()
            srv.close()
            other.close()


if __name__ == "__main__":
    unittest.main()
