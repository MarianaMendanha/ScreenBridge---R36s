"""Only the changed strips are encoded; any viewer gets a correct picture."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge.capture.base import Frame  # noqa: E402
from screenbridge.streaming.delta import DeltaEncoder, build_message, parse_patches, patches_since  # noqa: E402
from screenbridge.streaming.protocol import BASE_ALL, KIND_JPEG, KIND_PATCHES, unpack_frame_header  # noqa: E402

W, H, BPP = 64, 100, 4   # 100 rows: the last strip is short (4 rows)
PITCH = W * BPP


def raw(f: Frame) -> bytes:
    """Stand-in 'encoder': the rows themselves (lets the test rebuild pixels exactly)."""
    return b"".join(bytes(f.data[y * f.pitch:y * f.pitch + f.width * BPP]) for y in range(f.height))


def frame(buf) -> Frame:
    return Frame(bytes(buf), W, H, PITCH, "BGRX")


def paint(buf, y0, y1, v):
    for y in range(y0, y1):
        buf[y * PITCH:(y + 1) * PITCH] = bytes([v]) * PITCH


def apply(screen, msg):
    h = unpack_frame_header(msg)
    if h["kind"] == KIND_JPEG:
        return bytearray(msg[28:]), None
    base, parts = parse_patches(msg[28:])
    for y, ph, data in parts:
        screen[y * PITCH:(y + ph) * PITCH] = data
    return screen, base


class TestDelta(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.d = DeltaEncoder()

    def enc(self, f):
        self.calls.append(f.height)
        return raw(f)

    def test_first_frame_whole_then_only_changed_strips(self):
        buf = bytearray(PITCH * H)
        snap, n = self.d.encode(frame(buf), 1, self.enc)
        self.assertEqual(self.calls, [H])
        paint(buf, 20, 25, 7)          # rows 20-24: strip 1 (16-31)
        paint(buf, 98, 100, 9)         # last, short strip (96-99)
        snap, n = self.d.encode(frame(buf), 2, self.enc)
        self.assertEqual(self.calls[1:], [16, 4])
        self.assertEqual(n, (16 + 4) * PITCH)
        self.assertAlmostEqual(self.d.last_area, 0.2)
        self.assertIsNone(self.d.encode(frame(buf), 3, self.enc))   # unchanged: nothing to send

    def test_adjacent_strips_are_one_patch_and_big_change_is_whole_frame(self):
        buf = bytearray(PITCH * H)
        self.d.encode(frame(buf), 1, self.enc)
        paint(buf, 10, 40, 3)           # strips 0..2 in one run
        self.d.encode(frame(buf), 2, self.enc)
        self.assertEqual(self.calls[1:], [48])
        paint(buf, 0, 90, 5)            # most of the screen: one whole JPEG is cheaper
        self.d.encode(frame(buf), 3, self.enc)
        self.assertEqual(self.calls[2:], [H])

    def test_disabled_reset_and_size_change_send_whole_frames(self):
        buf = bytearray(PITCH * H)
        self.d.encode(frame(buf), 1, self.enc)
        paint(buf, 0, 2, 1)
        self.d.encode(frame(buf), 2, self.enc, enabled=False)
        self.d.reset()
        paint(buf, 0, 2, 2)
        self.d.encode(frame(buf), 3, self.enc)
        self.assertEqual(self.calls, [H, H, H])

    def test_any_viewer_rebuilds_the_exact_frame(self):
        """Viewers that saw different older frames all end up with the newest one."""
        rnd = random.Random(7)
        buf = bytearray(PITCH * H)
        history = {}
        for seq in range(1, 40):
            for _ in range(rnd.randint(0, 3)):
                y = rnd.randrange(H)
                paint(buf, y, min(H, y + rnd.randint(1, 30)), rnd.randrange(256))
            r = self.d.encode(frame(buf), seq, self.enc)
            if r is None:
                continue
            snap, _ = r
            history[seq] = (snap, bytes(buf))
        seqs = sorted(history)
        last = seqs[-1]
        snap, want = history[last]
        for base in [-1] + seqs[:-1]:
            screen = bytearray(history[base][1]) if base >= 0 else bytearray(PITCH * H)
            msg = build_message(snap, base, last, 0.0, 0.0, 0.0, W, H)
            screen, b = apply(screen, msg)
            self.assertEqual(bytes(screen), want, f"viewer at {base}")
            if b is not None:
                self.assertEqual(b, BASE_ALL if base < 0 else base)

    def test_message_is_plain_jpeg_when_one_patch_covers_all(self):
        buf = bytearray(PITCH * H)
        snap, _ = self.d.encode(frame(buf), 1, self.enc)
        msg = build_message(snap, -1, 1, 0.0, 0.0, 0.0, W, H)
        self.assertEqual(unpack_frame_header(msg)["kind"], KIND_JPEG)
        paint(buf, 0, 3, 1)
        snap, _ = self.d.encode(frame(buf), 2, self.enc)
        self.assertEqual(unpack_frame_header(build_message(snap, 1, 2, 0.0, 0.0, 0.0, W, H))["kind"], KIND_PATCHES)
        self.assertEqual(len(patches_since(snap, 1)), 1)
        self.assertEqual(len(patches_since(snap, -1)), 2)   # newest strip + the rest of frame 1


if __name__ == "__main__":
    unittest.main()
