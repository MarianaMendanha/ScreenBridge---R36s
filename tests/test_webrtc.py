"""Frames over a channel that loses some (WebRTC, unordered, no resends).

Uses a fake data channel: what matters here is the server's bookkeeping,
not libdatachannel itself (see tests/linux_webrtc_check.py for the real one).
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import config as config_mod  # noqa: E402
from screenbridge.app import App, Client, EncodedFrame  # noqa: E402
from screenbridge.capture.base import Frame  # noqa: E402
from screenbridge.streaming.delta import DeltaEncoder, parse_patches  # noqa: E402
from screenbridge.streaming.protocol import BASE_ALL, KIND_JPEG, unpack_frame_header  # noqa: E402

W, H = 32, 64
PITCH = W * 4


class FakeWs:
    def __init__(self):
        self.binary, self.text = [], []

    def send_binary(self, d):
        self.binary.append(d)

    def send_text(self, t):
        self.text.append(json.loads(t))

    def buffered(self):
        return 0


class LossyChannel:
    """Drops every `drop`-th message."""

    def __init__(self, drop=3):
        self.drop, self.n, self.delivered = drop, 0, []
        self.closed = False

    def send(self, data):
        self.n += 1
        if self.n % self.drop:
            self.delivered.append(data)
        return True

    def buffered(self):
        return 0

    def close(self):
        self.closed = True


def raw(f):
    return b"".join(bytes(f.data[y * f.pitch:y * f.pitch + f.width * 4]) for y in range(f.height))


class Viewer:
    """What app.js does: apply in order, ask for everything if a base is missing."""

    def __init__(self, app, c):
        self.app, self.c = app, c
        self.screen, self.seq = None, -1

    def receive(self, msg):
        h = unpack_frame_header(msg)
        if h["seq"] <= self.seq:
            return
        if h["kind"] == KIND_JPEG:
            self.screen = bytearray(msg[28:])
        else:
            base, parts = parse_patches(msg[28:])
            if base != BASE_ALL and (self.screen is None or self.seq < base):
                self.app.handle_message(self.c, {"t": "refresh"})
                return
            if self.screen is None:
                self.screen = bytearray(PITCH * H)
            for y, ph, data in parts:
                self.screen[y * PITCH:(y + ph) * PITCH] = data
        self.seq = h["seq"]
        self.app.handle_message(self.c, {"t": "ack", "seq": h["seq"], "tc": 0})


class TestUnreliableChannel(unittest.TestCase):
    def setUp(self):
        over = {"capture": {"backend": "synthetic"}, "input": {"backend": "simulated"},
                "system": {"discovery": "false", "nice": ""}, "stream": {"max_inflight": 3}}
        self.app = App(config_mod.load(None, over))
        self.c = Client(FakeWs(), ("127.0.0.1", 1))
        self.app.clients[self.c.id] = self.c
        self.c.streaming = True
        self.ch = self.c.rtc = LossyChannel()
        self.c.unreliable = True
        self.d = DeltaEncoder()
        self.buf = bytearray(PITCH * H)

    def frame(self, seq, rows):
        for y in rows:
            self.buf[y * PITCH:(y + 1) * PITCH] = bytes([seq % 251]) * PITCH
        snap, _ = self.d.encode(Frame(bytes(self.buf), W, H, PITCH, "BGRX"), seq, raw)
        return EncodedFrame(seq, snap, W, H, 0.0)

    def test_lost_frames_never_corrupt_the_picture(self):
        v = Viewer(self.app, self.c)
        for seq in range(1, 60):
            ef = self.frame(seq, [(seq * 7) % H, (seq * 13) % H])
            self.app.publish(ef)
            for m in self.ch.delivered:
                v.receive(m)
            self.ch.delivered.clear()
            self.app.expire_lost(1e9)  # anything unconfirmed by now is lost
        self.assertGreater(v.seq, 50)         # most frames got through, a third were dropped
        # the last frame may itself have been dropped: one more frame always repairs it
        ef = self.frame(60, [1])
        self.ch.drop = 10 ** 9
        self.app.publish(ef)
        for m in self.ch.delivered:
            v.receive(m)
        self.assertEqual(v.seq, 60)
        self.assertEqual(bytes(v.screen), bytes(self.buf))

    def test_patches_are_relative_to_what_the_viewer_confirmed(self):
        v = Viewer(self.app, self.c)
        self.ch.drop = 10 ** 9
        self.app.publish(self.frame(1, [0]))
        v.receive(self.ch.delivered.pop())
        self.assertEqual(self.c.acked, 1)
        self.ch.drop = 1                      # frame 2 is lost
        self.app.publish(self.frame(2, [20]))
        self.ch.drop = 10 ** 9
        self.app.expire_lost(1e9)
        self.app.publish(self.frame(3, [40]))
        msg = self.ch.delivered.pop()
        base, parts = parse_patches(msg[28:])
        self.assertEqual(base, 1)             # not 2: frame 2 was never confirmed
        self.assertEqual(sorted(y for y, _, _ in parts), [16, 32])
        v.receive(msg)
        self.assertEqual(bytes(v.screen), bytes(self.buf))

    def test_an_ack_counts_older_unconfirmed_frames_as_lost(self):
        self.ch.drop = 10 ** 9
        for seq in (1, 2, 3):
            self.app.publish(self.frame(seq, [seq]))
        self.assertEqual(self.c.inflight, 3)
        self.app.handle_message(self.c, {"t": "ack", "seq": 3, "tc": 0})
        self.assertEqual(self.c.inflight, 0)
        self.assertEqual(len(self.c.unacked), 0)

    def test_stop_closes_channel_and_falls_back_to_websocket(self):
        self.app.rtc_stop(self.c, "teste")
        self.assertTrue(self.ch.closed)
        self.assertFalse(self.c.unreliable)
        self.assertEqual(self.c.ws.text[-1]["t"], "rtc_state")
        self.app.publish(self.frame(1, [0]))
        self.assertEqual(len(self.c.ws.binary), 1)

    def test_server_without_library_does_not_offer_webrtc(self):
        self.app.rtc_lib = None
        self.assertFalse(self.app.info()["webrtc"])
        c2 = Client(FakeWs(), ("127.0.0.1", 2))
        self.app.rtc_start(c2)
        self.assertIsNone(c2.rtc)


if __name__ == "__main__":
    unittest.main()
