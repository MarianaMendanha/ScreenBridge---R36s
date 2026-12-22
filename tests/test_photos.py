import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
from screenbridge.friends import Friends, keep_photo, PHOTOS_KEEP


def png(n: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + bytes([n]) * 20


class TestMyPhotos(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.fr = Friends(Path(self.dir.name) / "friends.json")

    def tearDown(self):
        self.dir.cleanup()

    def add(self, n):
        ref = keep_photo(self.fr.photos_dir, png(n))
        p = self.fr.photos_dir / (ref[4:] + ".png")
        os.utime(p, (time.time() + n, time.time() + n))   # one second apart: a stable order
        return ref

    def test_keeps_the_last_five_newest_first(self):
        refs = [self.add(i) for i in range(1, 8)]
        self.assertEqual(PHOTOS_KEEP, 5)
        self.assertEqual(self.fr.my_photos(), refs[::-1][:5])

    def test_use_and_delete(self):
        a, b = self.add(1), self.add(2)
        self.assertEqual(self.fr.my_photos(), [b, a])
        self.assertTrue(self.fr.use_photo(a))
        self.assertEqual(self.fr.me["avatar"], a)
        self.assertTrue(self.fr.me["avatar_dirty"])
        self.assertEqual((Path(self.dir.name) / "avatar.png").read_bytes(), png(1))
        self.assertFalse(self.fr.drop_photo(b))           # not in use
        self.assertTrue(self.fr.drop_photo(a))            # in use: back to the initial
        self.assertEqual(self.fr.me["avatar"], "")
        self.assertEqual(self.fr.my_photos(), [])
        self.assertFalse(self.fr.drop_photo("preset:gato"))

    def test_the_photo_from_before_joins_the_list(self):
        (Path(self.dir.name) / "avatar.png").write_bytes(png(9))
        self.assertEqual(len(self.fr.my_photos()), 1)


if __name__ == "__main__":
    unittest.main()
