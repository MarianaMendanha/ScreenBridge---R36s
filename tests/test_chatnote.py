"""The room's chat on the console: history, unread count, where a message came from, mako's look."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import chatnote  # noqa: E402


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "chat-history.json")

    def tearDown(self):
        self.dir.cleanup()

    def test_numbers_go_on_and_the_console_reads_its_own(self):
        a = chatnote.add({"nick": "Bia", "role": "host", "device": "iPhone", "text": "oi", "ts": 1}, self.path)
        b = chatnote.add({"nick": "Leo", "role": "guest", "player": 2, "text": "bora", "ts": 2}, self.path)
        self.assertEqual((a["n"], b["n"]), (1, 2))
        d = chatnote.load(self.path)
        self.assertEqual([it["n"] for it in chatnote.unread(d)], [1, 2])
        chatnote.add({"nick": "Console", "role": "console", "text": "já vou"}, self.path)
        self.assertEqual(chatnote.unread(chatnote.load(self.path)), [], "an answer reads what came before")

    def test_mark_read_and_keep(self):
        for i in range(chatnote.KEEP + 5):
            chatnote.add({"nick": "x", "role": "host", "text": str(i)}, self.path)
        d = chatnote.load(self.path)
        self.assertEqual(len(d["items"]), chatnote.KEEP)
        self.assertEqual(d["items"][-1]["n"], chatnote.KEEP + 5, "numbers never repeat after trimming")
        chatnote.mark_read(path=self.path)
        self.assertEqual(chatnote.unread(chatnote.load(self.path)), [])

    def test_bad_file_is_an_empty_history(self):
        with open(self.path, "w") as f:
            f.write("{nope")
        self.assertEqual(chatnote.load(self.path), {"items": [], "read": 0})


class OriginTest(unittest.TestCase):
    def test_words(self):
        self.assertEqual(chatnote.origin({"role": "host", "device": "iPhone"}), "celular")
        self.assertEqual(chatnote.origin({"role": "host", "device": "Windows"}), "PC")
        self.assertEqual(chatnote.origin({"role": "host", "device": ""}), "navegador")
        self.assertEqual(chatnote.origin({"role": "guest", "player": 2}), "convidado · P2")
        self.assertEqual(chatnote.origin({"role": "guest", "player": 0}), "convidado")
        self.assertEqual(chatnote.origin({"role": "console"}), "console")


class MakoStyleTest(unittest.TestCase):
    def test_section_added_once_and_the_rest_kept(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "mako", "config")
            os.makedirs(os.path.dirname(path))
            with open(path, "w") as f:
                f.write("font=monospace 10\n\n[urgency=high]\nborder-color=#ff0000\n")
            ran = []
            run = lambda *a, **k: ran.append(a)  # noqa: E731
            self.assertTrue(chatnote.style_mako(path, run=run))
            self.assertTrue(chatnote.style_mako(path, run=run))
            text = open(path).read()
            self.assertEqual(text.count(chatnote.MAKO_BEGIN), 1)
            self.assertIn("font=monospace 10", text)
            self.assertIn("[urgency=high]", text)
            self.assertIn('[app-name="ScreenBridge Chat"]', text)
            self.assertIn("layer=overlay", text)

    def test_old_section_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config")
            with open(path, "w") as f:
                f.write(f"{chatnote.MAKO_BEGIN}\n[app-name=\"ScreenBridge Chat\"]\nlayer=top\n{chatnote.MAKO_END}\n")
            chatnote.style_mako(path, run=lambda *a, **k: None)
            text = open(path).read()
            self.assertNotIn("layer=top", text)
            self.assertEqual(text.count(chatnote.MAKO_BEGIN), 1)


class EscapeTest(unittest.TestCase):
    def test_markup(self):
        self.assertEqual(chatnote._escape("<b>&"), "&lt;b&gt;&amp;")


if __name__ == "__main__":
    unittest.main()
