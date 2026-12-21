"""0.2.41: every console uses the friends hub (config.DEFAULT_HUB_URL), also one installed
before, whose screenbridge.conf an update keeps (config.migrate_hub)."""

import configparser
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import config as config_mod  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def hub_in(path: Path) -> str:
    p = configparser.ConfigParser(interpolation=None)
    p.read(path, encoding="utf-8")
    return p.get("friends", "hub_url", fallback="")


class TestHubDefault(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.conf = Path(self.dir.name) / "screenbridge.conf"

    def tearDown(self):
        self.dir.cleanup()

    def test_new_install_template_has_the_hub(self):
        self.assertEqual(hub_in(ROOT / "config" / "screenbridge.conf.default"), config_mod.DEFAULT_HUB_URL)

    def test_old_install_without_friends_gets_it_and_keeps_the_rest(self):
        self.conf.write_text("# mine\n[server]\nname = Lia\n", encoding="utf-8")
        self.assertTrue(config_mod.migrate_hub(self.conf))
        self.assertEqual(hub_in(self.conf), config_mod.DEFAULT_HUB_URL)
        text = self.conf.read_text(encoding="utf-8")
        self.assertIn("# mine", text)
        self.assertIn("name = Lia", text)
        self.assertFalse(config_mod.migrate_hub(self.conf))   # once

    def test_empty_hub_url_is_filled(self):
        self.conf.write_text("[friends]\nhub_url =\n", encoding="utf-8")
        self.assertTrue(config_mod.migrate_hub(self.conf))
        self.assertEqual(hub_in(self.conf), config_mod.DEFAULT_HUB_URL)

    def test_own_hub_and_off_are_kept(self):
        for v in ("https://other.example.workers.dev", "off"):
            self.conf.write_text(f"[friends]\nhub_url = {v}\n", encoding="utf-8")
            self.assertFalse(config_mod.migrate_hub(self.conf))
            self.assertEqual(hub_in(self.conf), v)

    def test_no_file_no_change(self):
        self.assertFalse(config_mod.migrate_hub(self.conf))
        self.assertFalse(self.conf.exists())

    def test_hub_url_off_means_none(self):
        self.assertEqual(config_mod.hub_url(config_mod.load(None, {"friends": {"hub_url": "off"}})), "")
        self.assertEqual(config_mod.hub_url(config_mod.load(None, {"friends": {"hub_url": "https://h.dev/"}})),
                         "https://h.dev")

    def test_bare_checkout_reaches_no_hub(self):
        # tests and a checkout without config/screenbridge.conf never talk to the real hub
        self.assertEqual(config_mod.DEFAULTS["friends"]["hub_url"], "")


if __name__ == "__main__":
    unittest.main()
