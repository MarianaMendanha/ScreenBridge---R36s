"""Local multiplayer: players 2..4 as virtual Xbox 360 pads (input/devices.py, input/manager.py)."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import config as config_mod  # noqa: E402
from screenbridge.input import devices as devmod  # noqa: E402
from screenbridge.input import uinput as U  # noqa: E402
from screenbridge.input.manager import InputManager, UinputBackend  # noqa: E402
from screenbridge.input.simulated import PointerState  # noqa: E402


class FakeDev:
    def __init__(self):
        self.events = []
        self.closed = False

    def emit(self, events, syn=True):
        self.events.append(list(events))

    def close(self):
        self.closed = True


class TestVirtualPad(unittest.TestCase):
    def setUp(self):
        self.dev = FakeDev()
        self.pad = devmod.VirtualPad(2, device=self.dev)

    def test_face_buttons_by_place(self):
        # R36S A (right) = Xbox B, B (bottom) = Xbox A, X (top) = Xbox Y, Y (left) = Xbox X (xpad codes)
        for name, code in (("a", U.BTN_EAST), ("b", U.BTN_SOUTH), ("x", U.BTN_WEST), ("y", U.BTN_NORTH)):
            self.pad.button(name, True)
            self.assertEqual(self.dev.events[-1], [(U.EV_KEY, code, 1)])
            self.pad.button(name, False)
            self.assertEqual(self.dev.events[-1], [(U.EV_KEY, code, 0)])

    def test_repeated_press_is_sent_once(self):
        self.pad.button("start", True)
        self.pad.button("start", True)
        self.assertEqual(len(self.dev.events), 1)

    def test_triggers_are_axes(self):
        self.pad.button("r2", True)
        self.assertEqual(self.dev.events[-1], [(U.EV_ABS, U.ABS_RZ, 255)])
        self.pad.button("r2", False)
        self.assertEqual(self.dev.events[-1], [(U.EV_ABS, U.ABS_RZ, 0)])

    def test_dpad_is_a_hat(self):
        self.pad.button("left", True)
        self.assertEqual(self.dev.events[-1], [(U.EV_ABS, U.ABS_HAT0X, -1), (U.EV_ABS, U.ABS_HAT0Y, 0)])
        self.pad.button("up", True)
        self.assertEqual(self.dev.events[-1], [(U.EV_ABS, U.ABS_HAT0X, -1), (U.EV_ABS, U.ABS_HAT0Y, -1)])
        self.pad.button("right", True)  # both sides held: cancels out, like a real d-pad can't
        self.assertEqual(self.dev.events[-1][0], (U.EV_ABS, U.ABS_HAT0X, 0))

    def test_unknown_button_ignored(self):
        self.pad.button("power", True)
        self.assertEqual(self.dev.events, [])

    def test_sticks_and_release(self):
        self.pad.stick("left", 1.0, -1.0)
        self.assertEqual(self.dev.events[-1], [(U.EV_ABS, U.ABS_X, 32767), (U.EV_ABS, U.ABS_Y, -32768)])
        self.pad.stick("right", 0.0, 0.0)  # never moved: nothing to send
        self.assertEqual(len(self.dev.events), 1)
        self.pad.button("a", True)
        self.pad.button("l2", True)
        self.pad.close()
        flat = [e for batch in self.dev.events for e in batch]
        self.assertIn((U.EV_KEY, U.BTN_EAST, 0), flat)
        self.assertIn((U.EV_ABS, U.ABS_Z, 0), flat)
        self.assertEqual(self.dev.events[-1], [(U.EV_ABS, U.ABS_X, 0), (U.EV_ABS, U.ABS_Y, 0)])
        self.assertTrue(self.dev.closed)

    def test_identity_is_a_wired_xbox_360_pad(self):
        made = {}

        def fake_uinput(name, **kw):
            made.update(kw, name=name)
            return FakeDev()
        with mock.patch.object(devmod, "UInputDevice", fake_uinput):
            devmod.VirtualPad(3)
        self.assertEqual(made["name"], "Microsoft X-Box 360 pad")
        self.assertEqual((made["vendor"], made["product"], made["bustype"]), (0x045E, 0x028E, U.BUS_USB))
        self.assertEqual(made["abs_axes"][U.ABS_Z], (0, 255))
        self.assertIn(U.BTN_MODE, made["keys"])

    def test_own_pads_are_told_apart_from_a_real_one(self):
        ours = {"vendor": 0x045E, "product": 0x028E, "phys": ""}
        real = {"vendor": 0x045E, "product": 0x028E, "phys": "usb-ff300000.usb-1/input0"}
        self.assertTrue(devmod.is_virtual_xpad(ours))
        self.assertFalse(devmod.is_virtual_xpad(real))
        self.assertFalse(devmod.is_virtual_xpad({"vendor": 1, "product": 0x1188, "phys": ""}))


class TestManagerPlayers(unittest.TestCase):
    def setUp(self):
        cfg = config_mod.load(None, {"input": {"backend": "simulated"}})
        self.mgr = InputManager(cfg, PointerState())
        self.b = self.mgr.backend

    def pad(self, cid, button, action, player=None):
        m = {"t": "input", "kind": "pad", "button": button, "action": action}
        if player is not None:
            m["player"] = player
        self.mgr.handle(cid, m)

    def test_routes_by_player(self):
        self.assertEqual(self.mgr.capabilities()["max_players"], 4)
        self.pad("pc", "a", "down")                # no player: 1, as older pages send
        self.pad("phone", "b", "down", player=2)
        self.mgr.handle("phone", {"t": "input", "kind": "pad", "stick": "left", "x": 0.5, "y": 0, "player": 2})
        self.assertEqual(self.b.pad_down, {"a"})
        self.assertEqual(self.b.extra[2]["down"], {"b"})
        self.assertEqual(self.b.extra[2]["sticks"], {"left": (0.5, 0.0)})

    def test_bad_players_ignored(self):
        for p in (0, 5, "x", -1, 2.5e9):
            self.pad("pc", "a", "down", player=p)
        self.assertEqual(self.b.pad_down, set())
        self.assertEqual(self.b.extra, {})

    def test_disconnect_only_releases_own_buttons(self):
        self.pad("pc", "a", "down", player=1)
        self.pad("phone", "a", "down", player=2)
        self.pad("phone", "start", "down", player=1)
        self.mgr.release_client("phone")
        self.assertEqual(self.b.pad_down, {"a"})            # the PC still holds its A
        self.assertEqual(self.b.extra[2]["down"], set())

    def test_shared_button_stays_down_while_someone_holds_it(self):
        self.pad("pc", "right", "down", player=2)
        self.pad("kbd", "right", "down", player=2)
        self.mgr.release_client("pc")
        self.assertEqual(self.b.extra[2]["down"], {"right"})

    def test_pointer_released_without_touching_players(self):
        self.pad("pc", "a", "down", player=2)
        self.mgr.handle("ipad", {"t": "input", "kind": "touch", "action": "down", "x": 0.1, "y": 0.1})
        self.mgr.release_client("ipad")
        self.assertFalse(self.mgr.backend.p.down)
        self.assertEqual(self.b.extra[2]["down"], {"a"})

    def test_claims_create_pads_and_report_who(self):
        st = self.mgr.players_msg("pc", {"use": [1, 2], "label": "Teclado"})
        self.assertEqual(st["pads"], [1, 2])                # P2 exists before any button: games see it at launch
        st = self.mgr.players_msg("phone", {"use": [2, 3, 9, "x"]}, label="Android")
        self.assertEqual(st["pads"], [1, 2, 3])
        self.assertEqual(st["who"], {"1": ["Teclado"], "2": ["Teclado", "Android"], "3": ["Android"]})
        # a disconnect drops the claim but keeps the pad (the game keeps its player 2)
        self.assertTrue(self.mgr.release_client("phone"))
        st = self.mgr.players_state()
        self.assertEqual(st["pads"], [1, 2, 3])
        self.assertEqual(st["who"], {"1": ["Teclado"], "2": ["Teclado"]})

    def test_remove_only_when_nobody_else_uses_it(self):
        self.mgr.players_msg("pc", {"use": [2]})
        self.mgr.players_msg("phone", {"use": [2]})
        self.pad("phone", "a", "down", player=2)
        st = self.mgr.players_msg("pc", {"remove": 2})
        self.assertEqual(st["pads"], [1, 2])                # the phone still plays P2
        self.mgr.players_msg("phone", {"use": []})
        st = self.mgr.players_msg("pc", {"remove": 2})
        self.assertEqual(st["pads"], [1])
        self.mgr.players_msg("pc", {"remove": 1})           # the console's own pad is never removed
        self.assertEqual(self.mgr.players_state()["pads"], [1])

    def test_single_player_config(self):
        cfg = config_mod.load(None, {"input": {"backend": "simulated"}})
        mgr = InputManager(cfg, PointerState())
        mgr.max_players = 1
        mgr.handle("pc", {"t": "input", "kind": "pad", "button": "a", "action": "down", "player": 2})
        self.assertEqual(mgr.backend.extra, {})


class TestUinputBackendPlayers(unittest.TestCase):
    def _backend(self, players="4"):
        made = []
        real = devmod.VirtualPad

        def fake_pad(player):
            p = real(player, device=FakeDev())
            made.append(p)
            return p
        cfg = config_mod.load(None, {"input": {"devices": "", "gamepad_merge": "false", "buttons": "false",
                                               "players": players}})
        b = UinputBackend(cfg)
        return b, made, mock.patch.object(devmod, "VirtualPad", fake_pad)

    def test_lazy_pads_and_cleanup(self):
        b, made, patch = self._backend()
        with patch:
            self.assertEqual(b.players(), [])
            b.pad_button("a", True, 2)                       # first press creates P2
            self.assertEqual(b.players(), [2])
            self.assertEqual(made[0].down, {"a"})
            b.pad_button("a", True, 5)                       # past the limit: nothing
            self.assertEqual(b.players(), [2])
            b.release_all()
            self.assertEqual(made[0].down, set())
            b.close()
            self.assertTrue(made[0].dev.closed)
            self.assertEqual(b.players(), [])

    def test_failed_pad_is_reported(self):
        b, _, _ = self._backend()

        def boom(player):
            raise OSError("no uinput")
        with mock.patch.object(devmod, "VirtualPad", boom):
            self.assertFalse(b.ensure_player(2))
        self.assertIn("p2", b.errors)

    def test_players_mode_follows_config(self):
        b, _, _ = self._backend("1")
        self.assertNotIn("players", b.modes())
        self.assertFalse(b.ensure_player(2))


if __name__ == "__main__":
    unittest.main()
