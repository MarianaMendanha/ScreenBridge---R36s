"""The opening jingle: the file follows the splash animation, and it can be turned off."""

import json
import math
import os
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

from screenbridge.console_ui import splash, ui_sound  # noqa: E402


def _rms_by_window(path, step_s=0.05):
    with wave.open(str(path), "rb") as w:
        rate, n = w.getframerate(), w.getnframes()
        data = struct.unpack("<%dh" % n, w.readframes(n))
    step = int(step_s * rate)
    return rate, n, [math.sqrt(sum(x * x for x in data[i:i + step]) / max(1, len(data[i:i + step]))) / 32767
                     for i in range(0, n, step)]


class OpeningJingleTest(unittest.TestCase):
    def test_the_file_is_short_and_soft(self):
        with wave.open(str(ui_sound.OPENING), "rb") as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth()), (1, 2))
            seconds = w.getnframes() / w.getframerate()
            data = struct.unpack("<%dh" % w.getnframes(), w.readframes(w.getnframes()))
        self.assertLess(seconds, 3.0)                       # over before the menu has settled
        self.assertLess(max(abs(x) for x in data) / 32767, 0.4)   # near the friend alerts, not louder

    def test_loudest_when_the_big_screen_fills(self):
        """The splash fills the big screen at 0.8-1.0 s: the jingle's peak is there, and it
        swells in with the square (quiet in the first 0.2 s) and fades out at the end."""
        _rate, _n, rms = _rms_by_window(ui_sound.OPENING)
        loudest = max(range(len(rms)), key=rms.__getitem__) * 0.05
        self.assertTrue(0.8 <= loudest <= 1.0, loudest)
        self.assertLess(max(rms[:4]), max(rms) / 5)
        self.assertLess(rms[-1], max(rms) / 50)

    def test_muted_or_without_a_file_it_stays_silent(self):
        with mock.patch.dict(os.environ, {"SB_MUTE": "1"}):
            self.assertFalse(ui_sound.opening())
        with mock.patch.object(ui_sound, "OPENING", Path("/nonexistent/opening.wav")):
            self.assertFalse(ui_sound.opening())

    def test_setting_on_by_default_and_off_when_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config").mkdir()
            with mock.patch("screenbridge.config.PROJECT_ROOT", root):
                self.assertTrue(splash.opening_music_on())
                (root / "config" / "menu.json").write_text(json.dumps({"opening_music": False}))
                self.assertFalse(splash.opening_music_on())


if __name__ == "__main__":
    unittest.main()
