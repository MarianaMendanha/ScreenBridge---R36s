import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import ingame  # noqa: E402


class TestInGame(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.cfg = os.path.join(d, "retroarch.cfg")
        self.state = os.path.join(d, "ingame.json")
        open(self.cfg, "w").write('a = "1"\nnetwork_cmd_enable = "false"\n')
        self.idle = lambda: False
        p = mock.patch.object(ingame, "_autostart", lambda: True)
        p.start()
        self.addCleanup(p.stop)

    def test_opens_the_port_only_behind_the_rule(self):
        ok, _ = ingame.enable(self.state, [self.cfg], fw_on=lambda: False, running=self.idle)
        self.assertFalse(ok)
        self.assertIn('network_cmd_enable = "false"', open(self.cfg).read())
        self.assertFalse(ingame.load(self.state).get("on"))

    def test_on_then_off_puts_everything_back(self):
        before = open(self.cfg).read()
        ok, _ = ingame.enable(self.state, [self.cfg], fw_on=lambda: True, running=self.idle)
        self.assertTrue(ok)
        self.assertIn('network_cmd_enable = "true"', open(self.cfg).read())
        self.assertTrue(os.path.exists(self.cfg + ".antes-screenbridge"))
        removed = []
        with mock.patch.object(ingame, "ra_configs", return_value=[self.cfg]):
            ok, _ = ingame.disable(self.state, fw_off=lambda: removed.append(1), running=self.idle)
        self.assertTrue(ok and removed)
        self.assertEqual(open(self.cfg).read(), before)

    def test_not_while_a_game_runs(self):
        ok, msg = ingame.enable(self.state, [self.cfg], fw_on=lambda: True, running=lambda: True)
        self.assertFalse(ok)
        self.assertIn("Feche o jogo", msg)

    def test_boot_without_the_rule_closes_the_port(self):
        ingame.enable(self.state, [self.cfg], fw_on=lambda: True, running=self.idle)
        self.assertFalse(ingame.boot(self.state, fw_on=lambda: False, running=self.idle))
        self.assertIn('network_cmd_enable = "false"', open(self.cfg).read())
        self.assertEqual(ingame.load(self.state).get("off_why"), "firewall")

    def test_unknown_system_does_nothing(self):
        ok, _ = ingame.enable(self.state, [], fw_on=lambda: True, running=self.idle)
        self.assertFalse(ok)

    def test_firewall_rule_is_checked_after_it_goes_in(self):
        rules = set()

        def run(args, **_kw):
            op = args[3]
            key = tuple(args[:1] + args[4:])
            if op == "-C":
                rc = 0 if key in rules else 1
            elif op == "-I":
                rules.add(tuple(args[:1] + args[4:5] + args[6:]))
                rc = 0
            else:
                rc = 0
            return mock.Mock(returncode=rc)
        with mock.patch.object(ingame, "_ipv6", return_value=False):
            self.assertTrue(ingame.firewall_on(run=run, which=lambda t: "/usr/sbin/" + t))
            self.assertFalse(ingame.firewall_on(run=lambda a, **k: mock.Mock(returncode=1),
                                                which=lambda t: "/usr/sbin/" + t))
            self.assertFalse(ingame.firewall_on(run=run, which=lambda t: None))


class TestNeverLeftOpen(unittest.TestCase):
    """The saved setting is on only while ScreenBridge runs (ingame.boot / rest)."""

    def setUp(self):
        d = tempfile.mkdtemp()
        self.cfg = os.path.join(d, "retroarch.cfg")
        self.state = os.path.join(d, "ingame.json")
        open(self.cfg, "w").write('a = "1"\nnetwork_cmd_enable = "false"\n')
        ok, _ = ingame.enable(self.state, [self.cfg], fw_on=lambda: True, running=lambda: False,
                              autostart=lambda: True)
        self.assertTrue(ok)

    def line(self):
        return ingame._get(self.cfg)

    def test_stop_puts_it_back_start_turns_it_on(self):
        self.assertEqual(self.line(), 'network_cmd_enable = "true"')
        ingame.rest(self.state)
        self.assertEqual(self.line(), 'network_cmd_enable = "false"')
        self.assertTrue(ingame.load(self.state)["on"])          # still wanted
        self.assertTrue(ingame.boot(self.state, fw_on=lambda: True))
        self.assertEqual(self.line(), 'network_cmd_enable = "true"')

    def test_start_without_the_rule_keeps_it_closed(self):
        ingame.rest(self.state)
        self.assertFalse(ingame.boot(self.state, fw_on=lambda: False, running=lambda: True))
        self.assertEqual(self.line(), 'network_cmd_enable = "false"')
        d = ingame.load(self.state)
        self.assertFalse(d["on"])
        self.assertEqual(d["off_why"], "firewall")

    def test_autostart_off_turns_it_off(self):
        gone = []
        ingame.autostart_changed(True, self.state, fw_off=lambda: gone.append(1))
        self.assertTrue(ingame.load(self.state)["on"])
        ingame.autostart_changed(False, self.state, fw_off=lambda: gone.append(1))
        self.assertEqual(gone, [1])
        self.assertEqual(self.line(), 'network_cmd_enable = "false"')
        self.assertEqual(ingame.load(self.state)["off_why"], "autostart")

    def test_needs_autostart_to_turn_on(self):
        ingame.disable(self.state, fw_off=lambda: None, running=lambda: False)
        ok, msg = ingame.enable(self.state, [self.cfg], fw_on=lambda: True, running=lambda: False,
                                autostart=lambda: False)
        self.assertFalse(ok)
        self.assertIn("Iniciar com o console", msg)
        self.assertEqual(self.line(), 'network_cmd_enable = "false"')


class TestNeverPutsBackOn(unittest.TestCase):
    def test_a_true_found_is_ours_and_off_stays_off(self):
        d = tempfile.mkdtemp()
        cfg, state = os.path.join(d, "retroarch.cfg"), os.path.join(d, "ingame.json")
        open(cfg, "w").write('network_cmd_enable = "true"\n')   # RetroArch saved ours on exit
        ok, _ = ingame.enable(state, [cfg], fw_on=lambda: True, running=lambda: False, autostart=lambda: True)
        self.assertTrue(ok)
        ingame.rest(state)
        self.assertEqual(ingame._get(cfg), 'network_cmd_enable = "false"')
        # turned off, then a game that was open saves "true" again: the next start fixes it
        ingame.disable(state, fw_off=lambda: None, running=lambda: False)
        open(cfg, "w").write('network_cmd_enable = "true"\n')
        with mock.patch.object(ingame, "ra_configs", lambda: [cfg]):
            self.assertFalse(ingame.boot(state))
        self.assertEqual(ingame._get(cfg), 'network_cmd_enable = "false"')


if __name__ == "__main__":
    unittest.main()
