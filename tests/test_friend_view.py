"""The friend's picture on this console: full frames, patches, refresh, acks."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge.capture.base import Frame  # noqa: E402
try:  # the console side (evdev, fcntl): Linux only
    from screenbridge.console_ui import friend_view
    from screenbridge.console_ui.friend_pad import FriendPad, WSClient
except ImportError as e:  # pragma: no cover
    raise unittest.SkipTest(f"console only: {e}")
from screenbridge.streaming.protocol import BASE_ALL, KIND_AUDIO, pack_frame_header  # noqa: E402


def _encoder():
    from screenbridge.streaming.encoder import create_encoder
    try:
        return create_encoder("turbojpeg")
    except Exception:  # noqa: BLE001
        return None


ENC = _encoder()
W, H = 64, 48


def picture(color):
    b, g, r = color
    return Frame(bytearray(bytes((b, g, r, 255)) * (W * H)), W, H, W * 4, "BGRX")


def near(buf, x, y, color, tol=12):
    o = (y * W + x) * 4
    return all(abs(buf[o + i] - color[i]) <= tol for i in range(3)) and buf[o + 3] == 255


@unittest.skipUnless(ENC is not None and friend_view.available(), "needs libturbojpeg")
class TestFrameView(unittest.TestCase):
    def setUp(self):
        self.view = friend_view.FrameView()

    def test_full_frame_then_patch(self):
        red = (20, 20, 220)
        res = self.view.feed(pack_frame_header(1, 5.0, 0, 0, W, H) + ENC.encode(picture(red), 90))
        self.assertEqual(res, ("ack", 1, 5.0))
        self.assertTrue(near(self.view.buf, 10, 10, red))
        self.assertTrue(self.view.fresh)
        # a strip of rows 16..31 turns green
        green = (20, 200, 20)
        strip = Frame(bytearray(bytes((20, 200, 20, 255)) * (W * 16)), W, 16, W * 4, "BGRX")
        import struct
        jpeg = ENC.encode(strip, 90)
        body = struct.pack("<IH", 1, 1) + struct.pack("<HHI", 16, 16, len(jpeg)) + jpeg
        res = self.view.feed(pack_frame_header(2, 6.0, 0, 0, W, H, kind=2) + body)
        self.assertEqual(res[:2], ("ack", 2))
        self.assertTrue(near(self.view.buf, 5, 20, green))
        self.assertTrue(near(self.view.buf, 5, 5, red))
        # a patch for a picture we never had: ask for everything
        body = struct.pack("<IH", 7, 1) + struct.pack("<HHI", 16, 16, len(jpeg)) + jpeg
        self.assertEqual(self.view.feed(pack_frame_header(9, 7.0, 0, 0, W, H, kind=2) + body)[0], "refresh")
        # patches over the whole picture apply whatever we had
        body = struct.pack("<IH", BASE_ALL, 0)
        self.assertEqual(self.view.feed(pack_frame_header(10, 8.0, 0, 0, W, H, kind=2) + body)[0], "ack")

    def test_other_messages_and_garbage(self):
        self.assertIsNone(self.view.feed(pack_frame_header(1, 0, 0, 0, 2, 960, kind=3) + b"x"))
        self.assertIsNone(self.view.feed(b"nope"))
        self.assertEqual(self.view.feed(pack_frame_header(1, 0, 0, 0, W, H) + b"not a jpeg")[0], "refresh")
        self.assertEqual(self.view.feed(pack_frame_header(1, 0, 0, 0, 9999, H) + b"x")[0], "refresh")
        self.assertEqual(self.view.frames, 0)

    def test_show_hands_the_buffer_to_the_screen(self):
        self.view.feed(pack_frame_header(1, 0, 0, 0, W, H) + ENC.encode(picture((1, 2, 3)), 90))
        got = []

        class Disp:
            def show_frame(self, buf, w, h):
                got.append((len(buf), w, h))
        self.view.show(Disp())
        self.assertEqual(got, [(W * H * 4, W, H)])
        self.assertFalse(self.view.fresh)


class FakeWS:
    def __init__(self):
        self.sent, self.closed, self.on_binary = [], False, None

    def send_text(self, t):
        import json
        self.sent.append(json.loads(t))

    def drain_forever(self):
        pass

    def close(self):
        self.closed = True


class TestPadVideo(unittest.TestCase):
    def test_only_direct_links_ask_for_the_picture(self):
        hub = FriendPad("Lia", "", 0, "", connect=lambda h, p, path: FakeWS())
        self.assertIsNone(hub.view)
        direct = FriendPad("Lia", "100.1.2.3", 8090, "k")
        self.assertIs(direct.connect, WSClient)
        self.assertEqual(direct.view is not None, friend_view.available())

    @unittest.skipUnless(ENC is not None and friend_view.available(), "needs libturbojpeg")
    def test_start_ack_refresh(self):
        ws = FakeWS()
        pad = FriendPad("Lia", "h", 1, "k", connect=lambda h, p, path: ws, video=True)
        pad._open()
        self.assertEqual([m["t"] for m in ws.sent][:2], ["hello", "start"])
        ws.on_binary(pack_frame_header(4, 3.0, 0, 0, W, H) + ENC.encode(picture((9, 9, 9)), 80))
        self.assertEqual(ws.sent[-1], {"t": "ack", "seq": 4, "tc": 3.0, "ok": True})
        pad.state = "playing"
        self.assertTrue(pad.showing)
        ws.on_binary(pack_frame_header(5, 3.5, 0, 0, W, H) + b"broken")
        self.assertEqual([m["t"] for m in ws.sent[-2:]], ["refresh", "ack"])
        self.assertFalse(ws.sent[-1]["ok"])
        ws.on_binary(pack_frame_header(6, 4.0, 0, 0, 2, 960, kind=KIND_AUDIO) + b"pcm")
        self.assertEqual(ws.sent[-1]["seq"], 5)  # sound is not acked


if __name__ == "__main__":
    unittest.main()
