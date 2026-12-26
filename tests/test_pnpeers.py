"""Friends' consoles go to Pocket Native's wireless_peers; addresses typed by hand stay."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import pnpeers  # noqa: E402


class PeersTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.dir = Path(self.d.name)
        self.fr = self.dir / "friends.json"
        self.st = self.dir / "settings.toml"

    def tearDown(self):
        self.d.cleanup()

    def friends(self, *hosts):
        self.fr.write_text(json.dumps({"friends": {str(i): {"nick": "x", "host": h} for i, h in enumerate(hosts)}}))

    def test_manual_kept_friends_added_and_removed(self):
        self.st.write_text('local_wireless = true\nwireless_peers = ["192.168.138.50"]\n\n[mapping]\n')
        self.friends("100.64.0.7", "cloud:abc", "192.168.138.50")
        self.assertEqual(pnpeers.update(self.st, self.fr), ["192.168.138.50", "100.64.0.7"])
        self.assertIn('wireless_peers = ["192.168.138.50", "100.64.0.7"]', self.st.read_text())
        self.friends()        # friend removed: their console leaves the list, the typed one stays
        self.assertEqual(pnpeers.update(self.st, self.fr), ["192.168.138.50"])

    def test_no_file(self):
        self.friends("100.64.0.9")
        self.assertEqual(pnpeers.update(self.st, self.fr), ["100.64.0.9"])
        self.assertLess(self.st.read_text().index("wireless_peers"), 100)


if __name__ == "__main__":
    unittest.main()
