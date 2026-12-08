"""Tests for the console-side tools: config store, OS detection, controller, menu.

Run: python3 -m unittest discover -s tests -v
"""

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import config as config_mod  # noqa: E402
from screenbridge import ctl as ctl_mod  # noqa: E402
from screenbridge import platforms  # noqa: E402
from screenbridge import settings_store as store  # noqa: E402
from screenbridge.console_ui import __main__ as menu  # noqa: E402
from screenbridge.console_ui import theme as themes  # noqa: E402
from screenbridge.console_ui.render import Canvas  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


class TempProject(unittest.TestCase):
    """Points PROJECT_ROOT at a temp copy holding only config/screenbridge.conf.default."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "config").mkdir()
        shutil.copy(REPO / "config" / "screenbridge.conf.default", self.tmp / "config")
        p = mock.patch.object(config_mod, "PROJECT_ROOT", self.tmp)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        os.environ.pop("SCREENBRIDGE_CONFIG", None)
        self.addCleanup(env.stop)

    def cfg(self):
        return config_mod.load()


class TestSettingsStore(TempProject):
    def test_conf_created_from_template(self):
        self.assertFalse(store.conf_path().exists())
        raw = store.read_raw()
        self.assertTrue(store.conf_path().exists())
        self.assertEqual(raw, (self.tmp / "config" / "screenbridge.conf.default").read_text())

    def test_update_text_keeps_comments(self):
        text = "# top\n[stream]\n# fps comment\nfps = 30\nquality = 70\n\n[input]\nenabled = true\n"
        out = store.update_text(text, {"stream": {"fps": 20, "scale": 0.5}, "input": {"gamepad_merge": "true"},
                                       "system": {"nice": 5}})
        self.assertIn("# top", out)
        self.assertIn("# fps comment\nfps = 20\nquality = 70\nscale = 0.5\n", out)
        self.assertIn("[input]\nenabled = true\ngamepad_merge = true", out)
        self.assertIn("[system]\nnice = 5", out)

    def test_default_profile(self):
        self.assertEqual(store.current_profile(self.cfg()), {"preset": "equilibrado", "stylus": "off"})

    def test_presets_round_trip(self):
        for name in store.PRESETS:
            restart = store.apply_changes(store.preset_changes(name))
            self.assertFalse(restart, "stream presets apply live")
            self.assertEqual(store.current_profile(self.cfg())["preset"], name)
        for name in store.STYLUS:
            self.assertTrue(store.apply_changes(store.preset_changes(name)), "input changes need a restart")
            self.assertEqual(store.current_profile(self.cfg())["stylus"], name)

    def test_r3_matches_drastic_r36s(self):
        store.apply_changes(store.preset_changes("r3"))
        c = self.cfg()
        self.assertTrue(c.getbool("input", "gamepad_merge"))
        self.assertEqual(c.get("input", "stick_axes"), "ABS_RX,ABS_RY")
        self.assertEqual(c.get("input", "stylus_button"), "BTN_THUMBR")

    def test_custom_values_detected(self):
        store.apply_changes({"stream": {"quality": 77}})
        self.assertEqual(store.current_profile(self.cfg())["preset"], "personalizado")

    def test_rejects_bad_input(self):
        for bad in ({"nope": {"a": 1}}, {"stream": {"nope": 1}}, {"stream": {"fps": "30\n[server]"}}):
            with self.assertRaises(ValueError):
                store.apply_changes(bad)
        with self.assertRaises(ValueError):
            store.preset_changes("turbo")
        with self.assertRaises(Exception):
            store.validate_raw("[stream\nfps=")

    def test_ui_theme(self):
        self.assertEqual(store.current_ui(self.cfg()), {"theme": "ametista", "appearance": "dark"})
        self.assertFalse(store.apply_changes({"ui": {"theme": "safira", "appearance": "light"}}), "theme needs no restart")
        self.assertEqual(store.current_ui(self.cfg()), {"theme": "safira", "appearance": "light"})
        for bad in ({"ui": {"theme": "turquesa"}}, {"ui": {"appearance": "sepia"}}):
            with self.assertRaises(ValueError):
                store.apply_changes(bad)

    def test_write_raw_keeps_backup(self):
        before = store.read_raw()
        store.write_raw(before.replace("fps = 30", "fps = 25"))
        self.assertIn("fps = 25", store.read_raw())
        bak = store.conf_path().with_name(store.conf_path().name + ".bak")
        self.assertTrue(bak.exists())
        self.assertEqual(bak.read_text(), before)


class TestPlatformDetection(unittest.TestCase):
    def detect(self, os_release="", plymouth="", which=None, dirs=()):
        files = {"/etc/os-release": os_release, "/usr/share/plymouth/themes/text.plymouth": plymouth}
        with mock.patch.object(platforms.sys, "platform", "linux"), \
                mock.patch.object(platforms, "_read", lambda p: files.get(p, "")), \
                mock.patch.object(platforms.shutil, "which", lambda name: which if name == which else None), \
                mock.patch.object(platforms.os.path, "isdir", lambda p: p in dirs):
            return platforms.detect()

    def test_archr_before_rocknix(self):
        p = self.detect('NAME="Arch R"\nID_LIKE=rocknix\n')
        self.assertIsInstance(p, platforms.ArchR)
        self.assertEqual(p.prefix, "/storage/screenbridge")
        self.assertIsInstance(self.detect("NAME=ROCKNIX\n", which="archr-launcher"), platforms.ArchR)

    def test_rocknix_amberelec(self):
        r = self.detect("NAME=ROCKNIX\n")
        self.assertIsInstance(r, platforms.Rocknix)
        self.assertIn("/storage/.config/system.d", r.unit_path())
        self.assertIsInstance(self.detect("NAME=AmberELEC\n"), platforms.AmberElec)

    def test_ark_family(self):
        d = self.detect("NAME=Debian\n", plymouth="title=dArkOS (11/2026)")
        self.assertIsInstance(d, platforms.DArkOS)
        self.assertEqual(d.prefix, "/opt/screenbridge")
        self.assertIsInstance(self.detect("NAME=Ubuntu\n", plymouth="title=ArkOS 2.0"), platforms.ArkOS)
        self.assertIsInstance(self.detect("NAME=Ubuntu\n", dirs=("/opt/system", "/home/ark")), platforms.ArkOS)

    def test_generic_fallbacks(self):
        g = self.detect("NAME=Something\n", dirs=("/storage/roms/ports",))
        self.assertEqual(g.prefix, "/storage/screenbridge")
        self.assertEqual(tuple(g.ports_dirs), ("/storage/roms/ports",))

    def test_unit_text(self):
        t = platforms.ArchR().unit_text("/storage/screenbridge")
        self.assertIn("python3 -m screenbridge", t)
        self.assertIn("PYTHONPATH=/storage/screenbridge/server", t)
        self.assertIn("Nice=10", t)


class TestControllerOffline(TempProject):
    """With no server running, the controller edits the file directly."""

    def test_apply_writes_file(self):
        c = ctl_mod.Controller()
        with mock.patch.object(c, "_post", return_value=None):
            ok, msg = c.apply(preset="economia", stylus="r3")
        self.assertTrue(ok)
        self.assertEqual(store.current_profile(self.cfg()), {"preset": "economia", "stylus": "r3"})


class TestThemes(unittest.TestCase):
    def test_all_palettes_complete_and_readable(self):
        self.assertEqual(len(themes.ORDER), 10)
        def lum(c):
            return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
        for appearance, name in themes.ORDER:
            p = themes.palette(appearance, name)
            for k in ("BG", "PANEL", "LINE", "TEXT", "MUTED", "ACCENT", "DARK", "OK", "BAD", "PILL_ON", "TOAST"):
                self.assertEqual(len(p[k]), 3, (name, k))
            # text vs background and selected-row text vs accent must differ clearly
            self.assertGreater(abs(lum(p["TEXT"]) - lum(p["BG"])), 150, (appearance, name))
            self.assertGreater(abs(lum(p["DARK"]) - lum(p["ACCENT"])), 60, (appearance, name))

    def test_unknown_theme_falls_back(self):
        self.assertEqual(themes.palette("x", "y"), themes.palette("dark", "ametista"))

    def test_logo_bitmap(self):
        p = themes.palette("dark", "safira")
        rows = themes.logo_rows(32, p["LOGO"][0], p["LOGO"][1], p["PANEL"])
        self.assertEqual(len(rows), 32)
        self.assertTrue(all(len(r) == 32 * 4 for r in rows))
        corner = rows[0][:4]
        self.assertEqual(corner, bytes((p["PANEL"][2], p["PANEL"][1], p["PANEL"][0], 255)), "outside = background")
        self.assertIn(bytes((255, 255, 255, 255)), rows[10], "white screen glyph present")


class FakeCtl:
    def __init__(self):
        self.calls = []
        self.st = {"version": "0.2.0", "running": False, "clients": 0, "urls": ["http://192.168.0.10:8090/"],
                   "profile": {"preset": "equilibrado", "stylus": "off"}, "autostart": False,
                   "platform": "Arch R", "capture": None, "capture_error": None, "hostname": "r36s",
                   "ui": {"theme": "ametista", "appearance": "dark"}}

    def status(self):
        return dict(self.st)

    def start(self):
        self.calls.append("start")
        self.st["running"] = True
        return True, "ok"

    def stop(self):
        self.calls.append("stop")
        self.st["running"] = False
        return True, "ok"

    def apply(self, preset=None, stylus=None, changes=None):
        self.calls.append(("apply", preset, stylus) if not changes else ("apply", changes))
        if changes and "ui" in changes:  # like the real one: status() reflects the saved file
            self.st["ui"] = {**self.st["ui"], **changes["ui"]}
        return True, "ok"

    def set_autostart(self, enabled):
        self.calls.append(("autostart", enabled))
        self.st["autostart"] = enabled
        return True, "ok"


class TestMenu(unittest.TestCase):
    def setUp(self):
        self.ctl = FakeCtl()
        self.app = menu.MenuApp(self.ctl)

    def wait(self):
        for _ in range(200):
            if not self.app.busy:
                return
            time.sleep(0.01)
        self.fail("background action did not finish")

    def select(self, key):
        keys = [k for k, *_ in self.app.items()]
        self.app.sel = keys.index(key)

    def test_power_toggle(self):
        self.select("power")
        self.app.act("ok")
        self.wait()
        self.assertEqual(self.ctl.calls, ["start"])
        self.assertTrue(self.app.st["running"])
        self.app.act("ok")
        self.wait()
        self.assertEqual(self.ctl.calls[-1], "stop")

    def test_cycle_preset_and_stylus(self):
        self.select("preset")
        self.app.act("right")
        self.wait()
        self.assertEqual(self.ctl.calls[-1], ("apply", menu.PRESET_ORDER[1], None))
        self.select("stylus")
        self.app.act("right")
        self.wait()
        self.assertEqual(self.ctl.calls[-1], ("apply", None, "r3"))
        self.app.act("left")
        self.wait()
        self.assertEqual(self.ctl.calls[-1], ("apply", None, "off"))

    def test_autostart_and_screens(self):
        self.select("auto")
        self.app.act("ok")
        self.wait()
        self.assertIn(("autostart", True), self.ctl.calls)
        self.select("qr")
        self.app.act("ok")
        self.assertEqual(self.app.screen, "qr")
        self.app.act("back")
        self.assertEqual(self.app.screen, "main")
        self.assertTrue(self.app.act("down"))
        self.assertFalse(self.app.act("back"), "back on the main screen quits")

    def test_theme_cycle(self):
        self.select("theme")
        self.app.act("right")
        self.wait()
        self.assertEqual(self.ctl.calls[-1], ("apply", {"ui": {"theme": "safira", "appearance": "dark"}}))
        self.assertEqual(menu.ACCENT, themes.palette("dark", "safira")["ACCENT"], "palette switched at once")
        for _ in range(9):
            self.app.act("right")
            self.wait()
        self.assertEqual(self.app.st["ui"], {"theme": "ametista", "appearance": "dark"}, "10 steps = full cycle")
        self.assertIn("Ametista", self.app.theme_label())

    def test_navigation_wraps(self):
        n = len(self.app.items())
        self.app.act("up")
        self.assertEqual(self.app.sel, n - 1)
        self.app.act("down")
        self.assertEqual(self.app.sel, 0)

    def test_draw_every_screen(self):
        canvas = Canvas(menu.W, menu.H)
        for screen in ("main", "qr", "diag"):
            self.app.screen = screen
            self.app.diag_lines = ["ok"]
            self.app.draw(canvas)
            self.assertGreater(len(set(bytes(canvas.buf[::997]))), 3, screen)


if __name__ == "__main__":
    unittest.main()
