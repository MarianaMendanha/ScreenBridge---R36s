import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import gamepause, library, presence  # noqa: E402

SILK = "/storage/roms/ports/Hollow Knight - Silksong.sh"


def procs(*cmdlines):
    return lambda: [(i, "\0".join(c).encode()) for i, c in enumerate(cmdlines)]


class TestRun(unittest.TestCase):
    def test_current_run_has_the_path_and_current_game_still_does_not(self):
        read = procs(["bash", "/usr/bin/runemu.sh", SILK, "-Pports"])
        self.assertEqual(presence.current_run(read)["path"], SILK)
        self.assertEqual(presence.current_game(read), {"name": "Hollow Knight - Silksong", "system": "ports"})


class TestMatch(unittest.TestCase):
    def test_marked_game_by_path_or_other_card(self):
        run = {"name": "Silksong", "path": SILK}
        self.assertEqual(gamepause.paused_game(run, {SILK}), "Silksong")
        self.assertEqual(gamepause.paused_game(run, {"/roms/ports/Hollow Knight - Silksong.sh"}), "Silksong")

    def test_not_marked_or_nothing_running(self):
        self.assertIsNone(gamepause.paused_game({"name": "Contra", "path": "/roms/nes/Contra.nes"}, {SILK}))
        self.assertIsNone(gamepause.paused_game(None, {SILK}))
        self.assertIsNone(gamepause.paused_game({"name": "x", "path": "/roms/snes/Hollow Knight - Silksong.sh"}, {SILK}))


class TestThread(unittest.TestCase):
    def test_tells_once_when_it_starts_and_once_when_it_ends(self):
        seen, state = [], {"run": None}
        gp = gamepause.GamePause(seen.append, probe=lambda: state["run"], paths=lambda: {SILK})
        gp.tick()
        state["run"] = {"name": "Silksong", "path": SILK}
        gp.tick()
        gp.tick()
        state["run"] = None
        gp.tick()
        self.assertEqual(seen, ["Silksong", None])

    def test_nothing_marked_never_looks_at_processes(self):
        probe = mock.Mock()
        gamepause.GamePause(lambda n: None, probe=probe, paths=set).tick()
        probe.assert_not_called()


class TestOverride(unittest.TestCase):
    def test_pause_is_saved_listed_and_removed(self):
        f = Path(tempfile.mkdtemp()) / "games.json"
        library.save_override(SILK, pause=True, file=f)
        self.assertEqual(library.pause_paths(f), {SILK})
        self.assertTrue(json.loads(f.read_text(encoding="utf-8"))["games"][SILK]["pause"])
        library.save_override(SILK, hidden=True, file=f)   # other choices keep it
        self.assertEqual(library.pause_paths(f), {SILK})
        library.save_override(SILK, pause=False, hidden=False, file=f)
        self.assertEqual(library.pause_paths(f), set())
        self.assertEqual(library.load_overrides(f), {})


@unittest.skipUnless(sys.platform.startswith("linux"), "app.py needs Linux (resource)")
class TestServer(unittest.TestCase):
    """The server side, without a real server: set_game_pause on a stand-in with the same fields."""

    def make(self):
        from screenbridge.app import App
        s = App.__new__(App)
        s.paused_game, s.loop, s.force_frame = None, None, False
        s.demand = mock.Mock()
        s.audio = mock.Mock()
        s.settings = mock.Mock(audio="on", max_inflight=2)
        c = mock.Mock(streaming=True, audio=1, inflight=0, win=None, authed=True)
        s.clients = {"1": c}
        return s, c

    def test_pausing_stops_demand_and_sound_and_tells_the_viewers(self):
        s, c = self.make()
        s.set_game_pause("Silksong")
        self.assertFalse(s.any_streaming)
        s.demand.clear.assert_called()
        s.audio.configure.assert_called_with("on", set())
        self.assertIn('"game_pause"', c.ws.send_text.call_args[0][0])
        s.set_game_pause(None)
        self.assertTrue(s.any_streaming)
        self.assertTrue(s.force_frame)
        s.audio.configure.assert_called_with("on", {1})


if __name__ == "__main__":
    unittest.main()
