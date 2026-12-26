"""The Claude sign on the console's screen goes away by itself when nobody refreshes it."""
import os
import tempfile
import time
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import remote_note as r  # noqa: E402


class StaleSignTest(unittest.TestCase):
    def test_an_old_sign_is_not_shown(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "note")
            with open(p, "w", encoding="utf-8") as f:
                f.write("Claude: testando")
            self.assertEqual(r.read(p), "Claude: testando")
            old = time.time() - r.STALE - 5
            os.utime(p, (old, old))
            self.assertEqual(r.read(p), "")


if __name__ == "__main__":
    unittest.main()
