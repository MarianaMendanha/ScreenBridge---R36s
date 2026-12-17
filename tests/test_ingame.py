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


if __name__ == "__main__":
    unittest.main()
