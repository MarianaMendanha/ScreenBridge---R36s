"""Melhorias without downloads: Pokémon Stadium's Transfer Pak and Dragon's Crown's co-op."""
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import lanpeer, prepare_more as pm  # noqa: E402

SH = '''#!/bin/bash
cd "$GAMEDIR"
$GPTOKEYB "$BINARY" &
./$BINARY --run gamedata/eboot.bin
pm_finish
'''


class StadiumTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        r = self.root = Path(self.d.name) / "roms"
        for s in ("n64", "gb", "gbc"):
            (r / s).mkdir(parents=True)
        (r / "n64" / "Pokemon Stadium (U).z64").write_bytes(b"N64" * 10)
        (r / "n64" / "Pokemon Stadium 2.z64").write_bytes(b"N64" * 11)
        (r / "n64" / "Pokemon Stadium.zip").write_bytes(b"zip")       # skipped: RetroArch unzips it elsewhere
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Pokemon Red.gb", b"REDROM")
        (r / "gb" / "Pokemon - Red Version.zip").write_bytes(buf.getvalue())
        (r / "gbc" / "Pokemon Gold.gbc").write_bytes(b"GOLDROM")
        self.saves = Path(self.d.name) / "saves"
        self.saves.mkdir()
        (self.saves / "Pokemon Gold.srm").write_bytes(b"GOLDSAVE")
        self.opts = Path(self.d.name) / "core.cfg"
        self.opts.write_text('mupen64plus-pak1 = "memory"\nmupen64plus-pak2 = "none"\n')
        self.state = Path(self.d.name) / "state.json"
        self.kw = dict(roms=(str(r),), save_dirs=(self.saves,), opts=self.opts, state=self.state,
                       check_running=lambda: False)

    def tearDown(self):
        self.d.cleanup()

    def test_links_each_stadium_to_its_games_and_undo_cleans(self):
        res = pm.prepare_stadium(**self.kw)
        self.assertEqual(len(res["linked"]), 2)
        n1 = self.root / "n64" / "Pokemon Stadium (U).z64"
        n2 = self.root / "n64" / "Pokemon Stadium 2.z64"
        self.assertEqual(Path(str(n1) + ".gb").read_bytes(), b"REDROM")        # Stadium 1: Red, from the zip
        self.assertFalse(Path(str(n1) + ".sav").exists())                     # Red has no save here
        self.assertEqual(Path(str(n2) + ".gb").read_bytes(), b"GOLDROM")       # Stadium 2: Gold first (has a save)
        self.assertEqual(Path(str(n2) + ".sav").read_bytes(), b"GOLDSAVE")
        self.assertIn('mupen64plus-pak1 = "transfer"', self.opts.read_text())
        self.assertIn('mupen64plus-pak2 = "none"', self.opts.read_text())
        pm.prepare_stadium(**self.kw)            # twice is harmless
        Path(str(n2) + ".sav").write_bytes(b"CHANGED")   # the game wrote to the copy
        kw = {k: self.kw[k] for k in ("opts", "state", "check_running")}
        kept = pm.undo_stadium(**kw)
        self.assertFalse(Path(str(n1) + ".gb").exists())
        self.assertFalse(Path(str(n2) + ".sav").exists())
        self.assertEqual(len(kept), 1)
        self.assertEqual(Path(kept[0]).read_bytes(), b"CHANGED")
        self.assertIn('mupen64plus-pak1 = "memory"', self.opts.read_text())
        self.assertEqual((self.saves / "Pokemon Gold.srm").read_bytes(), b"GOLDSAVE")   # her save untouched

    def test_refuses_with_retroarch_open_or_without_games(self):
        with self.assertRaises(pm.PrepareError):
            pm.prepare_stadium(**dict(self.kw, check_running=lambda: True))
        for f in (self.root / "gb").iterdir():
            f.unlink()
        for f in (self.root / "gbc").iterdir():
            f.unlink()
        with self.assertRaises(pm.PrepareError):
            pm.prepare_stadium(**self.kw)

    def test_a_cartridge_of_her_own_is_left_alone(self):
        n1 = self.root / "n64" / "Pokemon Stadium (U).z64"
        Path(str(n1) + ".gb").write_bytes(b"HERS")
        pm.prepare_stadium(**self.kw)
        self.assertEqual(Path(str(n1) + ".gb").read_bytes(), b"HERS")


class DragonsTest(unittest.TestCase):
    def test_hook_before_the_game_and_undo(self):
        with tempfile.TemporaryDirectory() as d:
            ports = Path(d)
            (ports / "dragonscrown").mkdir()
            sh = ports / "Dragons Crown.sh"
            sh.write_text(SH, encoding="utf-8")
            pm.prepare_dragons((str(ports),))
            pm.prepare_dragons((str(ports),))
            lines = sh.read_text(encoding="utf-8").splitlines()
            i = next(n for n, l in enumerate(lines) if pm.MARK in l)
            self.assertTrue(lines[i + 1].startswith("./$BINARY"))
            self.assertEqual(sum(pm.MARK in l for l in lines), 1)
            self.assertTrue((ports / "Dragons Crown.sh.antes-screenbridge").exists())
            pm.undo_dragons((str(ports),))
            self.assertEqual(sh.read_text(encoding="utf-8"), SH)

    def test_no_game(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(pm.PrepareError):
            pm.prepare_dragons((d,))


class LanPeerTest(unittest.TestCase):
    def test_most_recent_friend_with_an_address(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "friends.json"
            f.write_text(json.dumps({"friends": {
                "a": {"host": "100.64.0.7", "seen_at": 10},
                "b": {"host": "192.168.138.50", "seen_at": 20},
                "c": {"host": "", "seen_at": 99, "cloud": True}}}))
            self.assertEqual(lanpeer.pick(f), "192.168.138.50")
            f.write_text(json.dumps({"friends": {"c": {"host": "", "cloud": True}}}))
            self.assertEqual(lanpeer.pick(f), "")


if __name__ == "__main__":
    unittest.main()
