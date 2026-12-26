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
from screenbridge.input import learn  # noqa: E402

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
        prof = store.current_profile(self.cfg())
        self.assertEqual((prof["preset"], prof["stylus"]), ("equilibrado", "off"))
        self.assertIn("Desligado", prof["stylus_label"])

    def test_presets_round_trip(self):
        for name in store.PRESETS:
            restart = store.apply_changes(store.preset_changes(name))
            self.assertFalse(restart, "stream presets apply live")
            self.assertEqual(store.current_profile(self.cfg())["preset"], name)
        for name in store.STYLUS:
            self.assertTrue(store.apply_changes(store.preset_changes(name)), "input changes need a restart")
            self.assertEqual(store.current_profile(self.cfg())["stylus"], name)

    def test_learned_mapping_is_custom_with_label(self):
        store.apply_changes(store.learned_changes({"stick_axes": "ABS_Z,ABS_RZ", "stylus_button": "BTN_TL2"}))
        prof = store.current_profile(self.cfg())
        self.assertEqual(prof["stylus"], "personalizado")
        self.assertEqual(prof["stylus_label"], "Analógico direito + L2")
        store.apply_changes(store.preset_changes("r2"))
        self.assertEqual(store.current_profile(self.cfg())["stylus"], "r2")

    def test_r3_preset(self):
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


class TestQualityUpgrade(TempProject):
    def test_old_equilibrado_moves_to_80_custom_values_stay(self):
        store.ensure_conf()
        store.apply_changes({"stream": {"fps": "30", "quality": "70", "scale": "1.0", "subsampling": "420",
                                        "max_inflight": "2"}})
        self.assertTrue(store.upgrade_old_defaults(self.cfg()))
        self.assertEqual(self.cfg().get("stream", "quality"), "80")
        self.assertEqual(self.cfg().get("stream", "max_inflight"), "3")
        self.assertEqual(store.current_profile(self.cfg())["preset"], "equilibrado")
        store.apply_changes({"stream": {"quality": "80", "max_inflight": "2"}})  # 0.2.2's Equilibrado
        self.assertTrue(store.upgrade_old_defaults(self.cfg()))
        self.assertEqual(self.cfg().get("stream", "max_inflight"), "3")
        store.apply_changes({"stream": {"quality": "70", "fps": "25"}})
        self.assertFalse(store.upgrade_old_defaults(self.cfg()))
        self.assertEqual(self.cfg().get("stream", "quality"), "70")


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
        prof = store.current_profile(self.cfg())
        self.assertEqual((prof["preset"], prof["stylus"], prof["stylus_label"]),
                         ("economia", "r3", "Analógico direito + R3"))


class TestBusyServer(TempProject):
    """A server busy streaming answers slowly: it must still count as running."""

    def setUp(self):
        super().setUp()
        import socket
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)  # accepts connections (kernel backlog) but never answers
        self.addCleanup(self.sock.close)
        store.apply_changes({"server": {"port": str(self.sock.getsockname()[1])}})

    def test_status_running_when_info_times_out(self):
        c = ctl_mod.Controller()
        t0 = time.monotonic()
        st = c.status()
        self.assertTrue(st["running"])
        self.assertTrue(st["busy"])
        self.assertLess(time.monotonic() - t0, 5)

    def test_start_does_not_launch_a_second_server(self):
        c = ctl_mod.Controller()
        with mock.patch.object(platforms.subprocess, "Popen") as popen, \
                mock.patch.object(platforms.subprocess, "run") as run:
            ok, msg = c.start()
        self.assertTrue(ok, msg)
        popen.assert_not_called()
        self.assertFalse([a for a in run.call_args_list if "systemd-run" in a.args[0]])

    def test_off_when_nothing_listens(self):
        self.sock.close()
        with mock.patch.object(platforms.Platform, "unit_active", return_value=False), \
                mock.patch.object(platforms.Platform, "pid_alive", return_value=False):
            st = ctl_mod.Controller().status()
        self.assertFalse(st["running"])


class TestCover(unittest.TestCase):
    """Ports cover: image per theme + a careful gamelist.xml edit."""

    OTHER = ('<?xml version="1.0"?>\n<gameList>\n\t<game>\n\t\t<path>./Doom.sh</path>\n'
             '\t\t<name>Doom</name>\n\t\t<image>./images/doom.png</image>\n\t</game>\n</gameList>\n')

    def setUp(self):
        from screenbridge import cover
        self.cover = cover
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "ScreenBridge.sh").write_text("#!/bin/bash\n")
        self.gl = self.dir / "gamelist.xml"

    def entry(self):
        import xml.etree.ElementTree as ET
        for g in ET.parse(self.gl).getroot():
            if g.findtext("path") == "./ScreenBridge.sh":
                return g
        return None

    def test_creates_gamelist_and_image_once_per_theme(self):
        out = self.cover.update({"theme": "rubi", "appearance": "dark"}, [self.dir])
        self.assertIn("atualizada", out[0])
        png = self.dir / "images" / "ScreenBridge-image.png"
        self.assertEqual(png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(self.entry().findtext("image"), "./images/ScreenBridge-image.png")
        out = self.cover.update({"theme": "rubi", "appearance": "dark"}, [self.dir])
        self.assertIn("já atual", out[0])
        self.assertIn("gamelist ok", out[0])
        before = png.read_bytes()
        self.cover.update({"theme": "safira", "appearance": "light"}, [self.dir])
        self.assertNotEqual(png.read_bytes(), before)

    def test_adds_entry_without_touching_other_games(self):
        self.gl.write_text(self.OTHER)
        self.cover.update({"theme": "rubi"}, [self.dir])
        text = self.gl.read_text()
        self.assertTrue(text.startswith(self.OTHER[:self.OTHER.index("</gameList>")]))
        self.assertIsNotNone(self.entry())
        self.assertEqual((self.dir / "gamelist.xml.screenbridge-backup").read_text(), self.OTHER)
        self.cover.remove([self.dir])
        self.assertEqual(self.gl.read_text(), self.OTHER)  # uninstall restores the file exactly
        self.assertFalse((self.dir / "images" / "ScreenBridge-image.png").exists())

    def test_existing_entry_gets_image_and_loses_only_it_on_remove(self):
        mine = self.OTHER.replace("</gameList>", "\t<game>\n\t\t<path>./ScreenBridge.sh</path>\n"
                                  "\t\t<playcount>3</playcount>\n\t</game>\n</gameList>")
        self.gl.write_text(mine)
        self.cover.update({"theme": "rubi"}, [self.dir])
        g = self.entry()
        self.assertEqual((g.findtext("image"), g.findtext("playcount")), ("./images/ScreenBridge-image.png", "3"))
        self.cover.remove([self.dir])
        self.assertEqual(self.gl.read_text(), mine)

    def test_user_image_is_kept(self):
        own = self.OTHER.replace("</gameList>", "\t<game><path>./ScreenBridge.sh</path>"
                                 "<image>./images/minha.png</image></game>\n</gameList>")
        self.gl.write_text(own)
        out = self.cover.update({"theme": "rubi"}, [self.dir])
        self.assertIn("mantido", out[0])
        self.assertEqual(self.gl.read_text(), own)

    def test_prebuilt_covers_are_used(self):
        from screenbridge.console_ui import theme as themes
        self.assertEqual(len(list(self.cover.PREBUILT.glob("*.png"))), len(themes.ORDER))
        with mock.patch.object(self.cover, "render", side_effect=AssertionError("must not draw")):
            self.cover.update({"theme": "esmeralda", "appearance": "light"}, [self.dir])
        png = (self.dir / "images" / "ScreenBridge-image.png").read_bytes()
        self.assertEqual(png, (self.cover.PREBUILT / "esmeralda-light.png").read_bytes())

    def test_async_updates_collapse(self):
        seen = []
        with mock.patch.object(self.cover, "update", side_effect=lambda ui: (seen.append(ui), time.sleep(0.05))):
            for t in ("rubi", "safira", "esmeralda"):
                self.cover.update_async({"theme": t})
            for _ in range(50):
                if not self.cover._latest:
                    break
                time.sleep(0.02)
        self.assertEqual(seen[-1], {"theme": "esmeralda"})
        self.assertLessEqual(len(seen), 2)

    def test_broken_gamelist_is_left_alone(self):
        self.gl.write_text("<gameList><game>")
        out = self.cover.update({"theme": "rubi"}, [self.dir])
        self.assertIn("ignorado", out[0])
        self.assertEqual(self.gl.read_text(), "<gameList><game>")


def fake_pad(name="R36S Gamepad", keys=(0x130, 0x131, 0x13b, 0x139, 0x13e), extra_abs=None):
    ui = learn.ui
    absd = {c: (0, -1800, 1800, 16, 128, 0) for c in (ui.ABS_X, ui.ABS_Y, ui.ABS_RX, ui.ABS_RY)}
    absd.update(extra_abs or {})
    return {"name": name, "path": "/dev/input/event9", "ev": {ui.EV_KEY, ui.EV_ABS}, "keys": set(keys), "abs": absd}


class TestStylusLearn(unittest.TestCase):
    def feed(self, lr, events, dev=0):
        for t, c, v in events:
            lr.feed(dev, t, c, v)

    def test_right_stick_then_r2(self):
        ui = learn.ui
        lr = learn.StylusLearner([fake_pad()])
        self.assertEqual(lr.state, "stick")
        # small wobble of the left stick and a button press are ignored at this step
        self.feed(lr, [(ui.EV_ABS, ui.ABS_X, 300), (ui.EV_KEY, ui.BTN_SOUTH, 1), (ui.EV_KEY, ui.BTN_SOUTH, 0)])
        self.assertEqual(lr.state, "stick")
        self.feed(lr, [(ui.EV_ABS, ui.ABS_RX, 1700), (ui.EV_ABS, ui.ABS_RY, -900)])
        self.assertEqual(lr.state, "stick", "waits for the stick to be released")
        self.feed(lr, [(ui.EV_ABS, ui.ABS_RX, 100), (ui.EV_ABS, ui.ABS_RY, 0)])
        self.assertEqual(lr.state, "button")
        self.feed(lr, [(ui.EV_KEY, ui.BTN_TR2, 1)])
        self.assertEqual(lr.state, "done")
        self.assertEqual(lr.result, {"stick_axes": "ABS_RX,ABS_RY", "stylus_button": "BTN_TR2",
                                     "label": "Analógico direito + R2"})

    def test_left_stick_unnamed_button(self):
        ui = learn.ui
        lr = learn.StylusLearner([fake_pad(), fake_pad("Keys")])
        self.feed(lr, [(ui.EV_ABS, ui.ABS_Y, -1800), (ui.EV_ABS, ui.ABS_Y, 0)], dev=1)
        self.feed(lr, [(ui.EV_KEY, 0x2c3, 1)], dev=1)
        self.assertEqual(lr.result["stick_axes"], "ABS_X,ABS_Y")
        self.assertEqual(lr.result["stylus_button"], "0x2c3")
        self.assertEqual(learn.ui.code_from_name(lr.result["stylus_button"]), 0x2c3, "config can read it back")

    def test_analog_trigger_is_rejected_and_not_a_stick(self):
        ui = learn.ui
        trig = {ui.ABS_Z: (0, 0, 255, 0, 0, 0), ui.ABS_RZ: (0, 0, 255, 0, 0, 0)}  # rest at minimum
        lr = learn.StylusLearner([fake_pad(extra_abs=trig)])
        self.feed(lr, [(ui.EV_ABS, ui.ABS_RZ, 255)])
        self.assertEqual(lr.state, "stick", "a trigger is not a stick")
        self.feed(lr, [(ui.EV_ABS, ui.ABS_RX, -1800), (ui.EV_ABS, ui.ABS_RX, 0), (ui.EV_ABS, ui.ABS_RZ, 250)])
        self.assertEqual(lr.state, "error")
        self.assertIn("analógico", lr.message)

    def test_no_stick(self):
        pad = fake_pad()
        pad["abs"] = {}
        sess = learn.LearnSession(devices=[pad])
        self.assertEqual(sess.status()["state"], "error")
        self.assertEqual(sess.start().wait(0.5)["state"], "error")

    def test_auto_choice(self):
        ui = learn.ui
        d, pair, btn = learn.resolve_auto([fake_pad()])
        self.assertEqual((pair, btn), ((ui.ABS_RX, ui.ABS_RY), ui.BTN_TR2))
        d, pair, btn = learn.resolve_auto([fake_pad(keys=(0x130, 0x13b, 0x13e))])
        self.assertEqual(btn, ui.BTN_THUMBR, "no R2: falls back to R3")
        self.assertIsNone(learn.resolve_auto([fake_pad("ScreenBridge Touch")]))

    def test_describe(self):
        self.assertEqual(learn.describe("ABS_X,ABS_Y", "BTN_THUMBL"), "Analógico esquerdo + L3")
        self.assertEqual(learn.describe("bad", "x"), "bad + x")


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

    def connection(self):
        return getattr(self, "conn", None)

    def set_connection(self, mode):
        self.calls.append(("connection", mode))
        return True, "Conexão: " + mode

    def restart(self):
        self.calls.append("restart")
        return True, "ok"

    def set_autostart(self, enabled):
        self.calls.append(("autostart", enabled))
        self.st["autostart"] = enabled
        return True, "ok"

    def drop_viewer(self, vid):
        self.calls.append(("drop", vid))
        self.st["viewers"] = [v for v in self.st.get("viewers") or [] if v.get("id") != vid]
        return True, "Aparelho desconectado"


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
        self.app.select_key(key)

    def until(self, cond, t=3.0):
        end = time.monotonic() + t
        while time.monotonic() < end and not cond():
            time.sleep(0.02)
        return cond()

    def test_update_flow(self):
        from screenbridge import updater
        info = {"current": "0.2.2", "latest": "9.9.9", "newer": True, "size": 1000, "url": "u", "sha256": ""}
        with mock.patch.object(updater, "check", return_value=info):
            self.app.check_update()
            self.assertTrue(self.until(lambda: self.app.upd["state"] == "available"))
        self.assertEqual(dict((k, v) for k, _l, v in self.app.all_items())["update"], "v9.9.9 disponível")
        self.ctl.st["running"] = True
        self.app.st["running"] = True
        self.select("update")
        self.app.act("ok")
        self.assertEqual(self.app.screen, "update")
        self.app.draw(Canvas(menu.W, menu.H))

        def fake_update(i, progress):
            progress("Baixando", 0.5)
            return "9.9.9"
        with mock.patch.object(updater, "update", side_effect=fake_update), mock.patch.object(menu.time, "sleep"):
            self.app.act("ok")
            self.app.act("back")  # ignored while updating
            self.assertTrue(self.until(lambda: self.app.reopen))
        self.assertEqual(self.app.screen, "update")
        self.assertEqual(self.app.upd["state"], "done")
        self.assertIn("restart", self.ctl.calls, "server restarted with the new code")
        self.app.draw(Canvas(menu.W, menu.H))

    def test_update_error_then_retry(self):
        from screenbridge import updater
        with mock.patch.object(updater, "check", side_effect=updater.UpdateError("sem internet.")):
            self.app.check_update()
            self.assertTrue(self.until(lambda: self.app.upd["state"] == "error"))
        self.select("update")
        with mock.patch.object(updater, "check", return_value={"current": "0.2.2", "latest": "0.2.2",
                                                                "newer": False, "size": 1}):
            self.app.act("ok")  # opening the screen after an error checks again
            self.assertTrue(self.until(lambda: self.app.upd["state"] == "none"))
        self.app.draw(Canvas(menu.W, menu.H))
        self.app.act("back")
        self.assertEqual(self.app.screen, "main")

    def test_power_toggle(self):
        self.select("power")
        self.app.act("ok")
        self.wait()
        self.assertEqual(self.ctl.calls, ["start"])
        self.assertTrue(self.app.st["running"])
        self.app.act("ok")
        self.wait()
        self.assertEqual(self.ctl.calls[-1], "stop")

    def test_cycle_preset(self):
        self.select("preset")
        self.app.act("right")  # opens the list; nothing is applied yet
        self.assertEqual(self.app.screen, "pick")
        self.assertEqual(self.ctl.calls, [])
        self.app.act("down")
        self.app.act("ok")
        self.wait()
        self.assertEqual(self.app.screen, "main")
        self.assertEqual(self.ctl.calls[-1], ("apply", menu.PRESET_ORDER[1], None))
        keys = [k for k, *_ in self.app.all_items()]
        self.assertNotIn("stylus", keys, "the PC/iPad only sends touch: no stylus items on the console")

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
        self.assertTrue(self.app.act("back"), "B on the main screen stays")
        self.assertFalse(self.app.act("quit"), "SELECT leaves the port")

    def test_connection_screen(self):
        self.ctl.conn = {"mode": "wifi", "message": "", "peers": [], "options": [
            {"id": "wifi", "label": "Wi-Fi", "state": "active", "detail": "Conectado · 192.168.0.10"},
            {"id": "ethernet", "label": "Cabo de rede", "state": "ready", "detail": "Cabo ligado"},
            {"id": "usb", "label": "Cabo USB", "state": "unavailable", "detail": "Experimental. sem UDC"}]}
        self.assertEqual(dict((k, v) for k, _, v in self.app.all_items())["conn"], "Wi-Fi")
        self.select("conn")
        self.app.act("ok")
        self.assertEqual(self.app.screen, "conn")
        for _ in range(200):
            if self.app.conn:
                break
            time.sleep(0.01)
        self.assertEqual(self.app.conn["mode"], "wifi")
        self.app.act("ok")  # already in use: nothing happens
        self.app.act("down")
        self.app.act("down")
        self.app.act("ok")  # unavailable: explains instead of trying
        self.assertNotIn(("connection", "usb"), self.ctl.calls)
        self.assertIn("UDC", self.app.toast[0])
        self.app.act("up")
        self.app.act("ok")
        self.wait()
        self.assertIn(("connection", "ethernet"), self.ctl.calls)
        self.app.draw(menu.Canvas(menu.W, menu.H))  # renders without errors
        self.app.act("back")
        self.assertEqual(self.app.screen, "main")

    def test_connection_screen_server_off(self):
        self.select("conn")
        self.app.act("ok")
        for _ in range(200):
            if self.app.conn:
                break
            time.sleep(0.01)
        self.assertEqual(self.app.conn["options"], [])
        self.assertIn("Ligue a transmissão", self.app.conn["message"])
        self.app.draw(menu.Canvas(menu.W, menu.H))

    def wait_theme(self):
        for _ in range(100):
            if not self.app.theme_saver:
                return
            time.sleep(0.02)

    def test_theme_cycle(self):
        self.select("theme")
        with mock.patch.object(menu.cover, "update_async") as cov:
            self.app.act("ok")
            self.assertEqual(self.app.screen, "pick")
            self.app.act("down")  # Ametista -> Safira, still dark; the colours follow the cursor
            self.assertEqual(menu.ACCENT, themes.palette("dark", "safira")["ACCENT"])
            self.app.act("back")  # leave without saving
            self.assertEqual(self.app.st["ui"], {"theme": "ametista", "appearance": "dark"})
            self.assertEqual(menu.ACCENT, themes.palette("dark", "ametista")["ACCENT"])
            self.app.act("ok")
            self.app.act("down")
            self.app.act("right")  # the light version of the same colour
            self.app.act("ok")
            self.assertFalse(self.app.busy)
            self.wait_theme()
        self.assertEqual(self.app.st["ui"], {"theme": "safira", "appearance": "light"})
        self.assertEqual(self.ctl.calls[-1], ("apply", {"ui": {"theme": "safira", "appearance": "light"}}))
        self.assertEqual(cov.call_count, 1)

    def test_tabs_with_l1_r1(self):
        self.assertEqual([k for k, *_ in self.app.items()], ["power", "msgs", "join", "games", "qr"])
        self.app.act("tab_next")
        self.assertIn("conn", [k for k, *_ in self.app.items()])
        self.app.act("tab_prev")
        self.app.act("tab_prev")   # wraps to the last tab: Amigos
        self.assertEqual([k for k, *_ in self.app.items()][-2:], ["f_add", "f_me"])
        self.app.act("tab_prev")
        self.assertEqual([k for k, *_ in self.app.items()], ["update", "melhorias", "diag", "quit"])
        every = {k for _n, keys in menu.TABS for k in keys}
        self.assertEqual(every, {k for k, *_ in self.app.all_items()}, "every item is in a tab")

    def test_hint_icons(self):
        parts = menu.hint_parts("Cima/Baixo escolher   A ou SELECT voltar   Não desligue o console")
        self.assertEqual(parts, [(["updown"], "escolher"), (["A", "SELECT"], "voltar"), ([], "Não desligue o console")])

    def test_navigation_wraps(self):
        n = len(self.app.items())
        self.app.act("up")
        self.assertEqual(self.app.sel, n - 1)
        self.app.act("down")
        self.assertEqual(self.app.sel, 0)

    def test_friends_through_the_hub_merge(self):
        app = menu.MenuApp(FakeCtl(), demo=True)

        class Hub:
            calls = []

            def heartbeat(self, game):
                return {"me": {"code": "HUB234"},
                        "friends": [{"id": "c1", "nick": "Nuvem", "online": True, "game": ""}],
                        "incoming": [{"id": "c2", "nick": "Pedro"}],
                        "calls": [{"invite": "i1", "from": "c1", "nick": "Nuvem", "link": False}]}

            def answer(self, fid, yes):
                self.calls.append(("answer", fid, yes))
        hub = Hub()
        app.cloud = lambda: hub
        with app.friends_store().edit() as d:   # only what the hub says (the demo has others)
            d["friends"], d["incoming"] = {}, {}
            d["me"]["show_game"] = False          # already answered "Mostrar o que estou jogando?"
        while menu.TABS[app.tab][0] != "Amigos":
            app.act("tab_next")
        app.cloud_sync()
        for _ in range(100):
            if not app.f_cloud_busy:
                break
            time.sleep(0.02)
        rows = {k: (label, v) for k, label, v in app.items()}
        self.assertEqual(rows["f_all"], ("Lista de amigos", "1 online"))   # Nuvem, behind the list
        self.assertEqual([fid for fid, _f in app.fall_list()], ["c1"])
        self.assertIn("inc:c2", rows)
        self.assertEqual(rows["call:c1"][0], "Nuvem quer jogar")
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows["f_me"][1], "HUB234")                 # this console's code at the hub
        self.assertEqual(list(rows)[-2:], ["f_add", "f_me"])        # the quick-match code is in Jogos/Início
        self.assertTrue(app.friends_store().data["friends"]["c1"]["cloud"])

    def test_friends_tab_rows_nick_and_code_editor(self):
        app = menu.MenuApp(FakeCtl(), demo=True)
        while menu.TABS[app.tab][0] != "Amigos":
            app.act("tab_next")
        keys = [k for k, *_ in app.items()]
        self.assertEqual(keys[-2:], ["f_add", "f_me"])
        self.assertIn("inc:1122334455667788", keys)
        self.assertIn("f_all", keys)
        self.assertEqual(app.fall_list()[0][0], "a1b2c3d4e5f60718")     # online and playing: on top
        # Você > Meu apelido: type "Ana", "pronto" saves it
        app.sel = keys.index("f_me")
        app.act("ok")
        self.assertEqual(app.screen, "fme")                        # Meu perfil first
        app.draw(menu.Canvas(menu.W, menu.H))
        app.act("ok")
        self.assertEqual(app.screen, "fopts")
        self.assertEqual([r[0] for r in app.fopts_rows()][:3], ["f_pic", "f_nick", "f_code"])
        app.o_sel = 1
        app.act("ok")
        self.assertEqual(app.screen, "fedit")
        app.f_text = ""
        for ch in "ANA":
            app.f_edit = menu.ED_CHARS.index(ch)
            app.act("ok")
        app.f_edit = menu.ED_CHARS.index("pronto")
        app.act("ok")
        self.assertEqual(app.screen, "fopts")                     # back to Você e seus avisos
        self.assertEqual(app.friends_store().me["nick"], "Ana")
        app.act("back")
        self.assertEqual(app.screen, "fme")
        app.act("back")
        # Adicionar amigo > Digitar código: codes skip I/O/0/1 and stop at 6 letters
        app.sel = keys.index("f_add")
        app.act("ok")
        self.assertEqual(app.screen, "fnear")
        for _ in range(100):
            if not app.near["busy"]:
                break
            time.sleep(0.02)
        app.nr_sel = len(app.near_rows()) - 1
        app.act("ok")
        self.assertEqual((app.screen, app.f_mode), ("fedit", "code"))
        app.f_edit = menu.ED_CHARS.index("O")
        app.act("ok")
        self.assertEqual(app.f_text, "")
        for ch in "K7PX4MZ":
            app.f_edit = menu.ED_CHARS.index(ch)
            app.act("ok")
        self.assertEqual(app.f_text, "K7PX4M")
        app.act("back")
        self.assertEqual(app.screen, "fnear")                     # B: back to Adicionar amigo
        app.act("back")
        # a request: Y refuses it (no other console in the test: the answer just fails quietly)
        with mock.patch.object(menu, "friends_post", return_value=(0, {})):
            app.sel = [k for k, *_ in app.items()].index("inc:1122334455667788")
            app.act("y")
            for _ in range(50):
                if not app.busy:
                    break
                time.sleep(0.05)
        self.assertNotIn("inc:1122334455667788", [k for k, *_ in app.items()])
        c = menu.Canvas(menu.W, menu.H)
        app.draw(c)

    def test_friend_pad_sends_buttons_and_leaves_on_select_hold(self):
        from screenbridge.console_ui import friend_pad

        class FakeWS:
            def __init__(self, *_a):
                self.sent, self.closed = [], False

            def send_text(self, t):
                self.sent.append(t)

            def drain_forever(self):
                while not self.closed:
                    time.sleep(0.01)

            def close(self):
                self.closed = True
        p = friend_pad.FriendPad("Lucas", "100.64.0.2", 8090, "k", connect=FakeWS)
        p.start()
        for _ in range(100):
            if p.state == "playing":
                break
            time.sleep(0.01)
        self.assertEqual(p.state, "playing")
        p._button("a", True)
        p._button("a", True)    # no repeat
        p._button("a", False)
        p._hat(0x10, -1)
        sent = [__import__("json").loads(t) for t in p.ws.sent]
        self.assertEqual(sent[:2], [{"t": "input", "kind": "pad", "button": "a", "action": "down"},
                                    {"t": "input", "kind": "pad", "button": "a", "action": "up"}])
        self.assertIn({"t": "input", "kind": "pad", "button": "left", "action": "down"}, sent)
        p.select_down = time.monotonic() - 1
        p.pump(0)
        self.assertTrue(p.done)
        self.assertIn({"t": "input", "kind": "pad", "button": "left", "action": "up"},
                      [__import__("json").loads(t) for t in p.ws.sent])

    def test_games_find_by_console_letter_and_name(self):
        app = menu.MenuApp(FakeCtl(), demo=True)
        app.open_games()
        app.games = [{**g, "hidden": False} for g in menu.GAMES_DEMO]  # other tests may hide one
        view = app.game_view()
        self.assertEqual([g["name"] for g in view], sorted((g["name"] for g in view), key=menu.plain))
        self.assertEqual(app.filter_count(0), len(view))
        rows = app.system_counts()
        self.assertEqual(rows[0][0], None)
        self.assertEqual(rows[0][2], sum(n for _s, _l, n in rows[1:]))
        # X: Ajustes › Console: one console

        def console_chooser():
            app.act("x")
            keys = [k for k, _l, _v in app.game_options(app.game_view()[0])]
            app.g_menu = keys.index("sys")
            app.act("ok")
            self.assertIsNone(app.g_menu)
            self.assertIsNotNone(app.g_sys_pick)
        console_chooser()
        snes = next(i for i, r in enumerate(rows) if r[0] == "snes")
        app.g_sys_pick = snes
        app.act("ok")
        self.assertEqual({g["system"] for g in app.game_view()}, {"snes"})
        self.assertEqual(len(app.game_view()), rows[snes][2])
        console_chooser()
        app.g_sys_pick = 0
        app.act("ok")
        self.assertIsNone(app.g_sys)
        # L1/R1: next initial letter
        app.g_sel = 0
        first = menu.initial(app.game_view()[0]["name"])
        app.act("tab_next")
        self.assertNotEqual(menu.initial(app.game_view()[app.g_sel]["name"]), first)
        self.assertEqual(app.g_jump[0], menu.initial(app.game_view()[app.g_sel]["name"]))
        app.act("tab_prev")
        self.assertEqual(app.g_sel, 0)
        # Y: search with the letter editor, no accents, B clears
        app.act("y")
        for ch in "POKE":
            app.g_edit = menu.ED_CHARS.index(ch)
            app.act("ok")
        self.assertEqual(app.g_query, "poke")
        self.assertEqual([g["name"] for g in app.game_view()], ["Pokémon FireRed"])
        app.act("y")  # deletes one letter
        self.assertEqual(app.g_query, "pok")
        app.g_edit = menu.ED_CHARS.index("pronto")
        app.act("ok")
        self.assertIsNone(app.g_edit)
        canvas = Canvas(menu.W, menu.H)
        app.draw(canvas)
        app.act("back")  # clears the search, stays on the list
        self.assertEqual((app.g_query, app.screen), ("", "games"))
        app.act("y")
        app.draw(canvas)
        app.act("back")
        app.act("x")
        app.draw(canvas)
        app.act("back")
        app.act("back")
        self.assertEqual(app.screen, "main")

    def test_draw_every_screen(self):
        canvas = Canvas(menu.W, menu.H)
        for screen in ("main", "qr", "diag"):
            self.app.screen = screen
            self.app.diag_lines = ["ok"]
            self.app.draw(canvas)
            self.assertGreater(len(set(bytes(canvas.buf[::997]))), 3, screen)
        self.app._open_pick("preset")
        self.app.draw(canvas)
        self.app._open_pick("theme")
        self.app.draw(canvas)
        self.app.screen = "main"


if __name__ == "__main__":
    unittest.main()
