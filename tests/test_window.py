"""A room guest's frame window (streaming/window.py) and how the server uses it."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge.streaming.window import BASE_S, MAX_W, FrameWindow  # noqa: E402


class Path:
    """Frames over a link: `rtt` with nothing queued, `tx` seconds per frame on the
    bottleneck. Sends whenever the window has room, as the server does."""

    def __init__(self, win, rtt, tx, capture_every=1 / 30):
        self.win, self.rtt, self.tx, self.every = win, rtt, tx, capture_every
        self.now, self.seq, self.free_at = 0.0, 0, 0.0
        self.flight = []        # (ack time, seq)
        self.delays = []
        self.acked_at = []

    def run(self, secs):
        next_cap = 0.0
        end = self.now + secs
        while self.now < end:
            # acks due
            self.flight.sort()
            while self.flight and self.flight[0][0] <= self.now:
                _, seq, sent = self.flight.pop(0)
                self.win.on_ack(seq, self.now)
                self.delays.append(self.now - sent)
                self.acked_at.append(self.now)
            if self.now >= next_cap:
                next_cap += self.every
                if len(self.flight) < self.win.limit():
                    self.seq += 1
                    self.win.on_send(self.seq, self.now, len(self.flight) + 1)
                    start = max(self.now, self.free_at)
                    self.free_at = start + self.tx
                    self.flight.append((self.free_at + self.rtt, self.seq, self.now))
            self.now += 0.001
        return self


class TestFrameWindow(unittest.TestCase):
    def test_fast_link_opens_to_the_capture_rate(self):
        # 150 ms away, 10 ms a frame: 2 frames a round trip gave ~12 fps; the window opens
        p = Path(FrameWindow(), rtt=0.150, tx=0.010).run(10)
        self.assertGreaterEqual(p.win.limit(), 5)
        fps = sum(1 for t in p.acked_at if t > p.now - 5) / 5
        self.assertGreaterEqual(fps, 28)                      # was 2 / 0.16 s = 12.5
        self.assertLess(max(p.delays[-50:]), 0.150 + 0.010 * 3)   # nothing piles up

    def test_slow_link_keeps_only_about_one_frame_waiting(self):
        # 4 Mbit/s and 56 KB frames: 112 ms a frame; capture is faster than the link
        p = Path(FrameWindow(), rtt=0.150, tx=0.112).run(20)
        late = p.delays[-30:]
        self.assertLess(sum(late) / len(late), 0.150 + 0.112 * 2.6)
        fps = sum(1 for t in p.acked_at if t > p.now - 10) / 10
        self.assertGreater(fps, 0.9 / 0.112)                  # nearly all the link carries (8.9)

    def test_a_window_not_in_use_does_not_grow(self):
        w = FrameWindow()
        for i in range(1, 200):  # one frame at a time (a still screen): never full
            w.on_send(i, i * 0.2, 1)
            w.on_ack(i, i * 0.2 + 0.1)
        self.assertEqual(w.limit(), 2)

    def test_a_queue_shrinks_it_and_one_resent_packet_does_not(self):
        w = FrameWindow(start=6.0)
        t = 0.0
        for i in range(1, 9):              # learn the path: 100 ms
            w.on_send(i, t, 6)
            w.on_ack(i, t + 0.1)
            t += 0.2
        w6 = w.w
        w.on_send(9, t, 6)
        w.on_ack(9, t + 0.25)              # one frame waited for a resent packet
        self.assertEqual(w.w, w6)
        for i in range(10, 20):            # a real queue: every ack late
            t += 0.3
            w.on_send(i, t, 6)
            w.on_ack(i, t + 0.3)
        self.assertLess(w.w, w6 - 2)

    def test_limits_and_stall(self):
        w = FrameWindow()
        self.assertEqual(w.stall_s(), 1.0)  # nothing known yet: as everyone else
        t = 0.0
        for i in range(1, 400):
            w.on_send(i, t, w.limit())
            w.on_ack(i, t + 0.05)
            t += 0.06
        self.assertEqual(w.limit(), int(MAX_W))
        w.srtt = 0.5
        self.assertEqual(w.stall_s(), 2.0)
        w.srtt = 5.0
        self.assertEqual(w.stall_s(), 3.0)

    def test_base_follows_a_longer_path(self):
        w = FrameWindow()
        w.on_send(1, 0.0, 1)
        w.on_ack(1, 0.05)
        t = 1.0
        for i in range(2, 80):
            w.on_send(i, t, 1)
            w.on_ack(i, t + 0.2)
            t += 0.5
        self.assertGreater(t, BASE_S)
        self.assertAlmostEqual(w.base, 0.2, places=3)

    def test_unknown_and_old_acks(self):
        w = FrameWindow()
        w.on_ack(5, 1.0)                    # never sent (page from before a restart)
        for i in range(1, 100):
            w.on_send(i, 0.0, 1)
        self.assertLessEqual(len(w.sent), 64)
        w.on_ack(99, 0.1)
        self.assertEqual(w.sent, {})


class TestServerWindow(unittest.TestCase):
    def setUp(self):
        from screenbridge import config as config_mod
        from screenbridge.app import App
        over = {"server": {"port": "9", "host": "127.0.0.1"},
                "capture": {"backend": "synthetic"}, "input": {"backend": "simulated"},
                "system": {"discovery": "false", "nice": ""}, "stream": {"webrtc": "off", "max_inflight": 2}}
        self.app = App(config_mod.load(None, over))

    def client(self, guest):
        from screenbridge.app import Client
        from screenbridge.streaming.window import FrameWindow as FW

        class Sent:
            def __init__(self):
                self.out, self.bin = [], []

            def send_text(self, text):
                self.out.append(json.loads(text))

            def send_binary(self, data):
                self.bin.append(data)

            def buffered(self):
                return 0
        c = Client(Sent(), ("127.0.0.1", 1))
        c.authed = c.streaming = True
        if guest:
            c.guest, c.win = True, FW(start=4.0)
        self.app.clients[c.id] = c
        return c

    def test_guests_use_their_window_the_owner_keeps_the_setting(self):
        from screenbridge.app import EncodedFrame
        owner, guest = self.client(False), self.client(True)
        for seq in range(1, 7):
            ef = EncodedFrame(seq, [], 4, 4, 0.0)
            ef._msgs[-1] = ef._msgs[seq - 1] = b"x"
            self.app.publish(ef)
        self.assertEqual(len(owner.ws.bin), 2)        # max_inflight, unchanged
        self.assertEqual(len(guest.ws.bin), 4)        # its own window
        self.assertEqual(guest.pending.seq, 6)        # the newest waits, nothing queues
        guest.ws.bin.clear()
        self.app.handle_message(guest, {"t": "ack", "seq": 1, "tc": 0.0, "decode_ms": 3})
        self.assertEqual(len(guest.ws.bin), 1)        # the newest, at once
        self.assertIsNone(guest.pending)
        self.assertNotIn(1, guest.win.sent)


if __name__ == "__main__":
    unittest.main()
