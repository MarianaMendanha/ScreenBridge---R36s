"""v0.2.17 console CPU savings: same picture, same resolution, same timing.

Each saving is checked against what it must not change:
  * strip comparison with memcmp     -> finds exactly the strips slicing found
  * patches read in place (no copy)  -> byte-identical JPEGs, full-size frame
  * patches widened for the hardware -> every viewer still rebuilds the exact frame
  * no CRC when the delta compares   -> unchanged frames are still skipped
  * pace loop sleeps when it can     -> as many captures, each no later after the game's flip
  * PCM over a cable                 -> cable viewers get PCM, Wi-Fi viewers keep Opus
"""

import os
import random
import sys
import threading
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
sys.path.insert(0, os.path.dirname(__file__))

from screenbridge.capture.base import Frame, frame_address  # noqa: E402
from screenbridge.streaming import delta as delta_mod  # noqa: E402
from screenbridge.streaming.delta import DeltaEncoder, build_message  # noqa: E402
from screenbridge.streaming.hwjpeg import HantroJpegEncoder  # noqa: E402
from screenbridge.streaming.protocol import unpack_frame_header  # noqa: E402
from test_delta import apply  # noqa: E402
from test_units import FakeClock, FakeFlipSource  # noqa: E402

W, H, BPP = 640, 480, 4
PITCH = W * BPP


def rbytes(rnd, n):
    return rnd.getrandbits(8 * n).to_bytes(n, "little")  # Random.randbytes needs Python 3.9


def raw(f: Frame) -> bytes:
    """Stand-in encoder: the rows themselves, so the viewer's picture can be compared byte for byte."""
    return b"".join(bytes(f.data[y * f.pitch:y * f.pitch + f.width * BPP]) for y in range(f.height))


def paint(buf, y0, y1, v):
    for y in range(y0, y1):
        buf[y * PITCH:(y + 1) * PITCH] = bytes([v]) * PITCH


def hantro_align():
    e = HantroJpegEncoder.__new__(HantroJpegEncoder)
    e.disabled = None
    return e.align


class TestStripCompare(unittest.TestCase):
    def test_memcmp_finds_the_same_strips_as_slicing(self):
        self.assertIsNotNone(delta_mod._memcmp, "libc memcmp should load on Linux")
        rnd = random.Random(3)
        d = DeltaEncoder()
        for _ in range(200):
            a = bytearray(rbytes(rnd, PITCH * H // 8) * 8)
            b = bytearray(a)
            for _ in range(rnd.randint(0, 6)):
                b[rnd.randrange(len(b))] ^= 1 + rnd.randrange(255)   # single bytes anywhere, edges included
            a, b = bytes(a), bytes(b)
            n = (H + 15) // 16
            fast = d._changed(a, b, n, H, PITCH)
            with mock.patch.object(delta_mod, "_memcmp", None):
                slow = d._changed(a, b, n, H, PITCH)
            self.assertEqual(fast, slow)


class TestPatchesInPlace(unittest.TestCase):
    def test_patch_is_a_view_with_its_source_address(self):
        buf = bytearray(PITCH * H)
        seen = []
        d = DeltaEncoder()
        d.encode(Frame(bytes(buf), W, H, PITCH, "BGRX"), 1, lambda f: b"x")
        paint(buf, 100, 120, 9)
        data = bytes(buf)
        d.encode(Frame(data, W, H, PITCH, "BGRX"), 2, lambda f: seen.append(f) or b"x")
        (p,) = seen
        self.assertIsInstance(p.data, memoryview)                    # no copy of the rows
        self.assertEqual((p.width, p.height, p.pitch), (W, 32, PITCH))  # full width, strips 96..127
        addr, _ = frame_address(p)
        base, _ = frame_address(Frame(data, W, H, PITCH, "BGRX"))
        self.assertEqual(addr - base, 96 * PITCH)                    # points into the captured frame
        self.assertEqual(bytes(p.data), data[96 * PITCH:128 * PITCH])

    def test_turbojpeg_output_identical_to_copied_rows(self):
        from screenbridge.streaming.encoder import EncoderError, TurboJpegEncoder
        try:
            tj = TurboJpegEncoder()
        except EncoderError:
            self.skipTest("libturbojpeg not installed")
        rnd = random.Random(5)
        data = rbytes(rnd, PITCH * H)
        y0, y1 = 64, 192
        view = Frame(memoryview(data)[y0 * PITCH:y1 * PITCH], W, y1 - y0, PITCH, "BGRX", src=data, src_off=y0 * PITCH)
        copy = Frame(data[y0 * PITCH:y1 * PITCH], W, y1 - y0, PITCH, "BGRX")
        for q in (60, 80, 95):
            self.assertEqual(tj.encode(view, q), tj.encode(copy, q))
        whole = tj.encode(Frame(data, W, H, PITCH, "BGRX"), 80)
        self.assertEqual(whole[:2], b"\xff\xd8")


class TestHardwareHeights(unittest.TestCase):
    def test_align(self):
        al = hantro_align()
        self.assertEqual(al(16, 32, 480), (16, 32))        # one strip: software
        self.assertEqual(al(16, 48, 480), (16, 48))        # two strips: software
        self.assertEqual(al(0, 48, 480), (0, 48))          # 48 rows is a hardware height
        self.assertEqual(al(32, 112, 480), (32, 128))      # 80 rows -> 96
        self.assertEqual(al(400, 480, 480), (384, 480))    # at the bottom: widened upwards
        self.assertEqual(al(0, 400, 480), (0, 400))        # bigger than every height: as it was
        e = HantroJpegEncoder.__new__(HantroJpegEncoder)
        e.disabled = "driver error"
        self.assertEqual(e.align(32, 112, 480), (32, 112))  # hardware off: nothing widened

    def test_every_viewer_rebuilds_the_exact_frame_with_widened_patches(self):
        rnd = random.Random(11)
        heights = []

        def enc(f):
            heights.append(f.height)
            return raw(f)
        d = DeltaEncoder()
        buf = bytearray(PITCH * H)
        history = {}
        for seq in range(1, 60):
            for _ in range(rnd.randint(0, 3)):
                y = rnd.randrange(H)
                paint(buf, y, min(H, y + rnd.randint(1, 150)), rnd.randrange(256))
            r = d.encode(Frame(bytes(buf), W, H, PITCH, "BGRX"), seq, enc, True, hantro_align())
            if r is not None:
                history[seq] = (r[0], bytes(buf))
        self.assertTrue(any(h in HantroJpegEncoder.BUCKETS for h in heights[1:]), heights)
        seqs = sorted(history)
        last = seqs[-1]
        snap, want = history[last]
        for base in [-1] + seqs[:-1]:
            screen = bytearray(history[base][1]) if base >= 0 else bytearray(PITCH * H)
            msg = build_message(snap, base, last, 0.0, 0.0, 0.0, W, H)
            hdr = unpack_frame_header(msg)
            self.assertEqual((hdr["width"], hdr["height"]), (W, H))  # resolution untouched
            screen, _ = apply_full(screen, msg)
            self.assertEqual(bytes(screen), want, f"viewer at {base}")

    def test_hardware_takes_the_widened_heights(self):
        e = HantroJpegEncoder.__new__(HantroJpegEncoder)
        e.disabled, e.largest = None, 0

        def f(w, h):
            return Frame(b"", w, h, w * 4, "BGRX")
        self.assertTrue(e.wants(f(640, 480), "420"))
        for h in HantroJpegEncoder.BUCKETS:
            self.assertTrue(e.wants(f(640, h), "420"), h)
        self.assertFalse(e.wants(f(640, 32), "420"))
        self.assertFalse(e.wants(f(640, 96), "444"))


def apply_full(screen, msg):
    """test_delta.apply for a 640-wide frame."""
    import test_delta
    with mock.patch.object(test_delta, "PITCH", PITCH):
        return apply(screen, msg)


class TestPaceTiming(unittest.TestCase):
    """The pace loop now sleeps while no capture is allowed. Run it beside the
    old loop (a poll every 2 ms) on the same simulated game: at least as many
    captures, each taken no later after the game showed it than before."""

    def run_pace(self, period, fps, sleeping, seconds=3.0, stop_at=None):
        import screenbridge.app as app_mod
        clock = FakeClock()
        polls = [0]
        flips = FakeFlipSource(period, clock)

        def scanout():
            polls[0] += 1
            if stop_at is not None and clock.t - flips.t0 > stop_at:
                return 1   # the game stopped flipping
            return flips.scanout_id()
        src = types.SimpleNamespace(scanout_id=scanout)
        with mock.patch.object(app_mod, "time", types.SimpleNamespace(
                monotonic=clock.monotonic, sleep=clock.sleep, perf_counter=clock.monotonic)):
            p = app_mod.FramePump.__new__(app_mod.FramePump)
            p.app = types.SimpleNamespace(demand=threading.Event())
            p.app.demand.set()
            p.source, p.stop_flag = src, False
            p.next_t, p.last_grab, p.last_sid, p.flip_seen, p.flip_paced = clock.t, 0.0, 0, -9.0, False
            p.tokens, p.tok_t = 1.0, clock.t
            if not sleeping:
                p._idle_wait = lambda now, fps: app_mod.FramePump.POLL_S
            caps = []
            while clock.t - flips.t0 < seconds:
                p.pace(fps)
                caps.append((clock.t - flips.t0, flips.frame_no()))
        return caps, polls[0]

    def check(self, period, fps, seconds=3.0, **kw):
        old, old_polls = self.run_pace(period, fps, False, seconds=seconds, **kw)
        new, new_polls = self.run_pace(period, fps, True, seconds=seconds, **kw)
        # never fewer captures, never above the fps cap
        self.assertGreaterEqual(len(new), len(old), (period, fps))
        self.assertLessEqual(len(new), fps * seconds + 2, (period, fps))
        # age of the captured picture (capture time - when the game flipped to it)
        if kw.get("stop_at") is None:
            age_old = [t - f * period for t, f in old[5:]]
            age_new = [t - f * period for t, f in new[5:]]
            self.assertLessEqual(max(age_new), 0.0021, (period, fps))      # within one 2 ms poll, as before
            self.assertLessEqual(sum(age_new) / len(age_new), sum(age_old) / len(age_old) + 0.0002, (period, fps))
        return old_polls, new_polls

    def test_no_capture_later_than_before(self):
        cases = [(1 / 60, 30), (2 / 78.2, 30), (1 / 78.2, 30), (1 / 30, 30), (1 / 60, 60), (1 / 20, 30),
                 (1 / 50, 25), (1 / 78.2, 60)]
        for period, fps in cases:
            old_polls, new_polls = self.check(period, fps)
            # fewer looks at the screen whenever the game flips faster than the cap
            if 1 / period > fps * 1.2:
                self.assertLess(new_polls, old_polls * 0.6, (period, fps, old_polls, new_polls))

    def test_game_stops_flipping(self):
        self.check(1 / 60, 30, stop_at=1.0)  # 250 ms fallback, then the timer


class TestNoCrcWithDelta(unittest.TestCase):
    def test_unchanged_frames_skipped_without_crc(self):
        import screenbridge.app as app_mod
        from test_server_e2e import ServerThread
        calls = []
        real = app_mod.zlib.crc32
        with mock.patch.object(app_mod.zlib, "crc32", lambda b: calls.append(1) or real(b)):
            static = Frame(bytes(PITCH * H), W, H, PITCH, "BGRX")
            with mock.patch("screenbridge.capture.synthetic.SyntheticCapture.grab", lambda self: static):
                with ServerThread() as st:
                    import asyncio
                    from test_server_e2e import ws_connect
                    got = asyncio.run(self._watch(st.port, ws_connect))
                    skipped = st.app.pump.skipped
        self.assertEqual(calls, [])                     # delta on: no CRC pass
        self.assertGreaterEqual(got, 1)                 # the first (whole) frame arrived
        self.assertGreater(skipped, 5)                  # and the identical ones were skipped

    async def _watch(self, port, ws_connect):
        import asyncio
        import json
        _status, ws = await ws_connect(port)
        await ws.recv()
        ws.send_text(json.dumps({"t": "start"}))
        frames = 0
        end = asyncio.get_running_loop().time() + 1.0
        while asyncio.get_running_loop().time() < end:
            try:
                m = await asyncio.wait_for(ws.recv(), 0.2)
            except asyncio.TimeoutError:
                continue
            if m and m[0] == 2:
                frames += 1
                seq = unpack_frame_header(m[1])["seq"]
                ws.send_text(json.dumps({"t": "ack", "seq": seq}))
        await ws.close()
        return frames


class TestPcmOverCable(unittest.TestCase):
    def test_cable_viewers_get_pcm(self):
        from screenbridge.app import CODEC_OPUS, CODEC_PCM, App
        app = App.__new__(App)
        app.update_audio = lambda: None
        for kind, want in (("usb", CODEC_PCM), ("ethernet", CODEC_PCM), ("wifi", CODEC_OPUS), ("other", CODEC_OPUS)):
            c = types.SimpleNamespace(authed=True, last_rx=0, link={"kind": kind}, audio=0)
            App.handle_message(app, c, {"t": "audio", "codec": "opus"})
            self.assertEqual(c.audio, want, kind)
            App.handle_message(app, c, {"t": "audio", "codec": "pcm"})
            self.assertEqual(c.audio, CODEC_PCM, kind)
            App.handle_message(app, c, {"t": "audio", "codec": None})
            self.assertEqual(c.audio, 0, kind)


if __name__ == "__main__":
    unittest.main()
