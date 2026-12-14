"""Unit tests (stdlib unittest). Run: python3 -m unittest discover -s tests -v"""

import asyncio
import io
import os
import sys
import threading
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import config as config_mod  # noqa: E402
from screenbridge.capture import drm  # noqa: E402
from screenbridge.capture.base import Frame  # noqa: E402
from screenbridge.capture.synthetic import SyntheticCapture  # noqa: E402
from screenbridge.input import uinput  # noqa: E402
from screenbridge.input.manager import InputManager, _rot_delta, rotate_point  # noqa: E402
from screenbridge.input.simulated import PointerState  # noqa: E402
from screenbridge.input.stick import StickMapper, to_axis  # noqa: E402
from screenbridge.streaming import encoder as enc  # noqa: E402
from screenbridge.streaming.protocol import HEADER, pack_frame_header, unpack_frame_header  # noqa: E402
from screenbridge.streaming.websocket import OP_TEXT, WebSocket, accept_key, build_frame  # noqa: E402



class Port80Test(unittest.TestCase):
    def test_left_to_the_system_file_manager(self):
        import tempfile
        from screenbridge import app as app_mod
        with tempfile.TemporaryDirectory() as d:
            marker = os.path.join(d, "simplehttp.conf")
            saved = app_mod.PORT80_OWNERS
            app_mod.PORT80_OWNERS = ((marker, "file manager"),)
            try:
                self.assertEqual(app_mod.port80_owner(), "")
                open(marker, "w").close()
                self.assertEqual(app_mod.port80_owner(), "file manager")
            finally:
                app_mod.PORT80_OWNERS = saved

class TestKernelABI(unittest.TestCase):
    """Struct sizes / ioctl numbers must match the Linux UAPI headers exactly."""

    def test_drm_struct_sizes(self):
        self.assertEqual(drm._CARD_RES.size, 64)
        self.assertEqual(drm._CRTC.size, 104)
        self.assertEqual(drm._FB_CMD.size, 28)
        self.assertEqual(drm._FB_CMD2.size, 104)
        self.assertEqual(drm._GET_PLANE.size, 32)
        self.assertEqual(drm._PLANE_RES.size, 16)
        self.assertEqual(drm._PRIME.size, 12)

    def test_drm_ioctl_numbers(self):
        self.assertEqual(drm.DRM_IOCTL_MODE_GETRESOURCES, 0xC04064A0)
        self.assertEqual(drm.DRM_IOCTL_MODE_GETCRTC, 0xC06864A1)
        self.assertEqual(drm.DRM_IOCTL_MODE_GETFB, 0xC01C64AD)
        self.assertEqual(drm.DRM_IOCTL_MODE_GETFB2, 0xC06864CE)
        self.assertEqual(drm.DRM_IOCTL_MODE_GETPLANE, 0xC02064B6)
        self.assertEqual(drm.DRM_IOCTL_MODE_GETPLANERESOURCES, 0xC01064B5)
        self.assertEqual(drm.DRM_IOCTL_PRIME_HANDLE_TO_FD, 0xC00C642D)
        self.assertEqual(drm.DRM_IOCTL_SET_CLIENT_CAP, 0x4010640D)
        self.assertEqual(drm.DRM_IOCTL_MODE_MAP_DUMB, 0xC01064B3)
        self.assertEqual(drm.DMA_BUF_IOCTL_SYNC, 0x40086200)

    def test_uinput_abi(self):
        self.assertEqual(uinput.UINPUT_USER_DEV.size, 1116)
        self.assertEqual(uinput.UI_SET_EVBIT, 0x40045564)
        self.assertEqual(uinput.UI_DEV_CREATE, 0x5501)
        self.assertEqual(uinput.EVIOCGRAB, 0x40044590)
        self.assertEqual(uinput.EVIOCGABS(0), 0x80184540)
        if sys.maxsize > 2**32:
            self.assertEqual(uinput.INPUT_EVENT.size, 24)

    def test_fourcc(self):
        self.assertEqual(drm.fourcc_str(drm.fourcc("XR24")), "XR24")
        self.assertEqual(drm.FOURCC_TO_FMT[drm.fourcc("XR24")][0], "BGRX")
        self.assertEqual(uinput.code_from_name("btn_thumbr"), 0x13E)
        self.assertEqual(uinput.code_from_name("ABS_RX"), 3)


class TestProtocol(unittest.TestCase):
    def test_header_roundtrip(self):
        self.assertEqual(HEADER.size, 28)
        h = unpack_frame_header(pack_frame_header(7, 1234.5, 1.5, 3.25, 640, 480, flags=1))
        self.assertEqual((h["seq"], h["width"], h["height"], h["flags"]), (7, 640, 480, 1))
        self.assertAlmostEqual(h["t_capture"], 1234.5)
        self.assertAlmostEqual(h["encode_ms"], 3.25)

    def test_accept_key_rfc6455(self):
        self.assertEqual(accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")

    def test_masked_frames_parse(self):
        async def run():
            r = asyncio.StreamReader()
            payload = b'{"t":"ack"}' * 20  # > 125 bytes -> extended length
            r.feed_data(build_frame(OP_TEXT, payload[:100], mask=True, fin=False))
            r.feed_data(build_frame(0x0, payload[100:], mask=True))
            r.feed_eof()
            ws = WebSocket(r, None)
            return await ws.recv()
        op, data = asyncio.run(run())
        self.assertEqual(op, OP_TEXT)
        self.assertEqual(data, b'{"t":"ack"}' * 20)


class TestEncoding(unittest.TestCase):
    def setUp(self):
        self.src = SyntheticCapture(pointer=PointerState())
        self.src.open()

    def test_encode_valid_jpeg(self):
        try:
            e = enc.create_encoder()
        except enc.EncoderError:
            self.skipTest("no JPEG encoder on this machine")
        jpeg = e.encode(self.src.grab(), 70)
        self.assertEqual(jpeg[:2], b"\xff\xd8")
        self.assertEqual(jpeg[-2:], b"\xff\xd9")
        try:
            from PIL import Image
        except ImportError:
            return
        img = Image.open(io.BytesIO(jpeg))
        self.assertEqual(img.size, (640, 480))
        # block colour survives encoding (top screen is blue-ish)
        r, g, b = img.getpixel((320, 20))
        self.assertGreater(b, r)

    def test_half_nearest(self):
        # 4x2 BGRX image, pixel value = index
        px = b"".join(bytes((i, 0, 0, 0)) for i in range(8))
        f = Frame(px, 4, 2, 16, "BGRX")
        h = enc.half_nearest(f)
        self.assertEqual((h.width, h.height, h.pitch), (2, 1, 16))
        self.assertEqual(h.data[0], 0)
        self.assertEqual(h.data[4], 2)

    def test_half_scale_encodes(self):
        try:
            e = enc.create_encoder()
        except enc.EncoderError:
            self.skipTest("no JPEG encoder")
        f = enc.scale_frame(self.src.grab(), 0.5)
        self.assertEqual((f.width, f.height), (320, 240))
        self.assertEqual(e.encode(f, 60)[:2], b"\xff\xd8")


class TestInput(unittest.TestCase):
    def test_rotation_matches_web_client(self):
        # web client toFb(): 90 -> [v, 1-u]; server rotate_point inverse pairs.
        for rot in (0, 90, 180, 270):
            x, y = rotate_point(0.2, 0.7, rot)
            self.assertTrue(0 <= x <= 1 and 0 <= y <= 1)
        self.assertEqual(rotate_point(0.25, 0.5, 180), (0.75, 0.5))
        self.assertEqual(_rot_delta(1, 0, 90), (0, 1))

    def test_stick_mapper(self):
        m = StickMapper(gain=40, deadzone=0.15, smoothing=0)
        self.assertEqual(m.tick(10, 0), (0.0, 0.0))
        m.add_motion(0.01, 0, 100)
        dx, dy = m.tick(10, 105)
        self.assertGreater(dx, 0.15)
        self.assertEqual(dy, 0.0)
        m.add_motion(1.0, 0, 110)
        self.assertEqual(m.tick(10, 115)[0], 1.0)
        self.assertEqual(m.tick(10, 400), (0.0, 0.0))  # released after inactivity
        self.assertEqual(to_axis(0, -32768, 32767), 0)
        self.assertEqual(to_axis(1, 0, 4096), 4096)

    def _mgr(self):
        cfg = config_mod.load(None, {"input": {"backend": "simulated"}})
        p = PointerState()
        return InputManager(cfg, p), p

    def test_touch_and_release_on_disconnect(self):
        mgr, p = self._mgr()
        mgr.handle("c1", {"t": "input", "kind": "touch", "action": "down", "x": 0.3, "y": 0.9})
        self.assertEqual((p.x, p.y, p.down), (0.3, 0.9, True))
        mgr.release_client("c1")
        self.assertFalse(p.down)

    def test_pad_buttons_sticks_and_release(self):
        mgr, _ = self._mgr()
        b = mgr.backend
        self.assertIn("pad", mgr.capabilities()["modes"])
        mgr.handle("c1", {"t": "input", "kind": "pad", "button": "a", "action": "down"})
        mgr.handle("c1", {"t": "input", "kind": "pad", "button": "up", "action": "down"})
        mgr.handle("c1", {"t": "input", "kind": "pad", "button": "up", "action": "up"})
        mgr.handle("c1", {"t": "input", "kind": "pad", "stick": "left", "x": 2.0, "y": "nan"})
        self.assertEqual(b.pad_down, {"a"})
        self.assertEqual(b.pad_sticks, {"left": (1.0, 0.0)})          # clamped, garbage -> 0
        mgr.handle("c1", {"t": "input", "kind": "pad", "button": "power", "action": "down"})
        mgr.handle("c1", {"t": "input", "kind": "pad", "stick": "middle", "x": 1, "y": 1})
        self.assertEqual(b.pad_down, {"a"})
        mgr.release_client("c1")                                       # viewer gone: nothing stays pressed
        self.assertEqual((b.pad_down, b.pad_sticks), (set(), {}))

    def test_rejects_garbage(self):
        mgr, p = self._mgr()
        mgr.handle("c1", {"kind": "touch", "action": "down", "x": "nan", "y": None})
        mgr.handle("c1", {"kind": "touch", "action": "explode", "x": 5, "y": -3})
        mgr.handle("c1", {"kind": "unknown"})
        self.assertTrue(0 <= p.x <= 1 and 0 <= p.y <= 1)


class TestAbsMouseHybrid(unittest.TestCase):
    """Mouse absoluto also drives a relative mouse (games that ignore absolute pointers)."""

    def _backend(self, devices="touch,absmouse"):
        from unittest import mock
        from screenbridge.input import devices as devmod
        from screenbridge.input.manager import UinputBackend
        calls = []

        class Fake:
            def __init__(self, *a, name=""):
                self.name = name
                self.down = False

            def event(self, *a):
                calls.append((self.name, "event") + a)

            def move(self, dx, dy):
                calls.append((self.name, "move", dx, dy))

            def button(self, b, pressed):
                calls.append((self.name, "button", b, pressed))

            def release_all(self):
                pass

            def close(self):
                pass
        cfg = config_mod.load(None, {"input": {"devices": devices, "gamepad_merge": "false"}})
        with mock.patch.object(devmod, "VirtualTouchscreen", lambda w, h: Fake(name="touch")), \
                mock.patch.object(devmod, "VirtualAbsMouse", lambda w, h: Fake(name="abs")), \
                mock.patch.object(devmod, "VirtualMouse", lambda: Fake(name="rel")):
            b = UinputBackend(cfg)
        return b, calls

    def test_default_devices(self):
        b, calls = self._backend()
        self.assertEqual(b.modes(), ["touch", "absmouse", "players"])  # the helper mouse is not a mode of its own
        b.absmouse("down", 0.5, 0.25)
        b.absmouse("move", 0.75, 0.5)
        b.absmouse("up", 0.75, 0.5)
        rel = [c for c in calls if c[0] == "rel"]
        self.assertEqual(rel[0], ("rel", "move", -2560, -1920))
        self.assertEqual(rel[1], ("rel", "move", 320, 120))
        self.assertEqual(rel[2], ("rel", "button", 0, True))
        self.assertEqual(rel[3], ("rel", "move", 159, 120))
        self.assertEqual(rel[-1], ("rel", "button", 0, False))
        self.assertEqual(calls[-1][:3], ("abs", "event", "up"))  # absolute event last

    def test_relative_moves_force_rehome(self):
        b, calls = self._backend("touch,absmouse,mouse")
        self.assertIn("mouse", b.modes())
        b.absmouse("move", 0.5, 0.5)
        b.mouse_move(0.1, 0)
        calls.clear()
        b.absmouse("move", 0.5, 0.5)
        self.assertEqual(calls[0], ("rel", "move", -2560, -1920))


class TestWifiPowerSave(unittest.TestCase):
    """Power saving off while watching, restored afterwards — with a fake `iw`."""

    def setUp(self):
        import tempfile
        from unittest import mock
        from screenbridge.system import wifi
        self.wifi = wifi
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "ps")
        with open(self.state, "w") as f:
            f.write("on")
        iw = os.path.join(self.tmp, "iw")
        with open(iw, "w") as f:
            f.write('#!/bin/sh\n[ "$4" = power_save ] || exit 1\n'
                    'if [ "$3" = set ]; then echo "$5" > "%s"; else echo "Power save: $(cat "%s")"; fi\n'
                    % (self.state, self.state))
        os.chmod(iw, 0o755)
        for patch in (mock.patch.dict(os.environ, {"PATH": self.tmp + os.pathsep + os.environ["PATH"]}),
                      mock.patch.object(wifi, "wireless_ifaces", lambda: ["wlan0"])):
            patch.start()
            self.addCleanup(patch.stop)

    def read(self):
        with open(self.state) as f:
            return f.read().strip()

    def test_off_while_watching_then_restored(self):
        g = self.wifi.PowerSaveGuard(True)
        g.watching()
        self.assertEqual(self.read(), "off")
        g.watching()  # second viewer: nothing more
        g.idle()
        self.assertEqual(self.read(), "on")

    def test_leaves_it_alone_when_already_off_or_disabled(self):
        with open(self.state, "w") as f:
            f.write("off")
        g = self.wifi.PowerSaveGuard(True)
        g.watching()
        g.idle()
        self.assertEqual(self.read(), "off")  # was off before: not switched on afterwards
        with open(self.state, "w") as f:
            f.write("on")
        self.wifi.PowerSaveGuard(False).watching()
        self.assertEqual(self.read(), "on")


class TestConfig(unittest.TestCase):
    def test_defaults_and_overrides(self):
        cfg = config_mod.load(None, {"stream": {"fps": 45}})
        self.assertEqual(cfg.getint("stream", "fps"), 45)
        self.assertEqual(cfg.getint("server", "port"), 8090)
        self.assertIn("touch", cfg.getlist("input", "devices"))


if __name__ == "__main__":
    unittest.main()


class FakeClock:
    """Simulated time for the pacing tests: sleep() advances it at once, so the
    results do not depend on how busy the machine running the tests is."""

    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        self.t += 0.00002  # every look at the clock costs a little, as on a real machine
        return self.t

    def sleep(self, dt):
        self.t += max(0.0, dt)


class FakeFlipSource:
    """Game flipping two buffers every `period` seconds (like a 60 Hz emulator)."""

    def __init__(self, period, clock):
        self.period, self.clock, self.t0 = period, clock, clock.t

    def scanout_id(self):
        return 1 + int((self.clock.t - self.t0) / self.period) % 2

    def frame_no(self):
        return int((self.clock.t - self.t0) / self.period)


class TestFlipPacing(unittest.TestCase):
    def setUp(self):
        import screenbridge.app as app_mod
        self.clock = FakeClock()
        patcher = mock.patch.object(app_mod, "time", types.SimpleNamespace(
            monotonic=self.clock.monotonic, sleep=self.clock.sleep, perf_counter=self.clock.monotonic))
        patcher.start()
        self.addCleanup(patcher.stop)

    def pump(self, src):
        from screenbridge.app import FramePump
        app = types.SimpleNamespace(demand=threading.Event())
        app.demand.set()
        p = FramePump.__new__(FramePump)
        p.app, p.source, p.stop_flag = app, src, False
        p.next_t, p.last_grab, p.last_sid, p.flip_seen, p.flip_paced = self.clock.t, 0.0, 0, -9.0, False
        p.tokens, p.tok_t = 1.0, self.clock.t
        return p

    def test_follows_game_flips_evenly(self):
        src = FakeFlipSource(1 / 60, self.clock)
        p = self.pump(src)
        frames = []
        for _ in range(40):
            p.pace(30)
            frames.append(src.frame_no())
        self.assertTrue(p.flip_paced)
        steps = [b - a for a, b in zip(frames[15:], frames[16:])]
        # 60 Hz game, 30 fps cap: every second game frame, never 1 then 3
        self.assertGreaterEqual(steps.count(2), len(steps) - 2, steps)

    def test_pictures_a_bit_closer_than_the_cap(self):
        # R36S panel at 78 Hz: a 30 fps game holds each picture 2 refreshes = 25.6 ms.
        # A fixed 27 ms gap took every second picture (~20 fps); the budget keeps ~30.
        src = FakeFlipSource(2 / 78.2, self.clock)
        p = self.pump(src)
        for _ in range(5):
            p.pace(30)
        t0, n = self.clock.t, 0
        while self.clock.t - t0 < 1.0:
            p.pace(30)
            n += 1
        self.assertGreaterEqual(n, 27, n)
        self.assertLessEqual(n, 32, n)

    def test_timer_without_flips(self):
        p = self.pump(types.SimpleNamespace(scanout_id=lambda: 7))
        t0 = self.clock.t
        for _ in range(10):
            p.pace(50)
        self.assertFalse(p.flip_paced)
        self.assertAlmostEqual(self.clock.t - t0, 0.2, delta=0.03)


class TestTornCopy(unittest.TestCase):
    def test_copy_again_when_buffer_flipped_during_copy(self):
        cap = drm.DrmCapture.__new__(drm.DrmCapture)
        cap.torn_retries, cap.cur_plane = 0, 0
        copies = iter([("old", 5, 100), ("new", 5, 101)])
        cap._copy_current = lambda t0: next(copies)
        ids = iter([101, 101])  # flipped to 101 while copying 100; 101 still on screen after
        cap.scanout_id = lambda: next(ids)
        self.assertEqual(cap.grab(), "new")
        self.assertEqual(cap.torn_retries, 1)


class HardwareJpegTest(unittest.TestCase):
    def test_auto_falls_back_without_the_device(self):
        from screenbridge.streaming import hwjpeg
        from screenbridge.streaming.encoder import create_encoder
        orig = hwjpeg.find_device
        hwjpeg.find_device = lambda: None
        try:
            enc = create_encoder("auto")
        finally:
            hwjpeg.find_device = orig
        self.assertIn(enc.name, ("turbojpeg", "pillow"))

    def test_only_big_420_pictures_go_to_hardware(self):
        from screenbridge.capture.base import Frame
        from screenbridge.streaming.hwjpeg import HantroJpegEncoder
        e = HantroJpegEncoder.__new__(HantroJpegEncoder)
        e.disabled, e.largest = None, 0
        f = lambda w, h, fmt="BGRX": Frame(b"", w, h, w * 4, fmt, 0, 0)
        self.assertTrue(e.wants(f(640, 480), "420"))
        self.assertTrue(e.wants(f(640, 288), "420"))       # big patch
        self.assertFalse(e.wants(f(640, 32), "420"))       # small patch: software
        self.assertFalse(e.wants(f(640, 480), "444"))      # hardware is 4:2:0 only
        self.assertFalse(e.wants(f(630, 480), "420"))      # not a multiple of 16
        self.assertFalse(e.wants(f(640, 480, "RGB565"), "420"))
        e.disabled = "driver error"
        self.assertFalse(e.wants(f(640, 480), "420"))


class AudioTest(unittest.TestCase):
    def speaker(self, muted_now="no"):
        import tempfile
        from screenbridge.audio import Speaker
        d = tempfile.mkdtemp()
        sp = Speaker(os.path.join(d, ".audio-muted"))
        sp.calls = []
        sp._pactl = lambda *a: (sp.calls.append(a), f"Mute: {muted_now}")[1] if a[0] == "get-sink-mute" else sp.calls.append(a) or ""
        return sp

    def test_mute_and_restore(self):
        sp = self.speaker()
        sp.mute()
        self.assertTrue(os.path.exists(sp.marker))
        self.assertIn(("set-sink-mute", "@DEFAULT_SINK@", "1"), sp.calls)
        sp.restore()
        self.assertFalse(os.path.exists(sp.marker))
        self.assertIn(("set-sink-mute", "@DEFAULT_SINK@", "0"), sp.calls)

    def test_user_mute_is_left_alone(self):
        sp = self.speaker(muted_now="yes")
        sp.mute()
        sp.restore()
        self.assertNotIn(("set-sink-mute", "@DEFAULT_SINK@", "0"), sp.calls)

    def test_repair_after_crash(self):
        sp = self.speaker()
        open(sp.marker, "w").close()
        sp.repair()
        self.assertFalse(os.path.exists(sp.marker))
        self.assertIn(("set-sink-mute", "@DEFAULT_SINK@", "0"), sp.calls)

    def test_settings_audio_mode(self):
        from screenbridge.app import Settings
        from screenbridge import config as config_mod
        s = Settings(config_mod.load())
        self.assertEqual(s.audio, "console")
        s.update({"audio": "device"})
        self.assertEqual(s.as_dict()["audio"], "device")
        s.update({"audio": "loud"})
        self.assertEqual(s.audio, "console")
