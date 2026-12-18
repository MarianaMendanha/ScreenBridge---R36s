import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import presence  # noqa: E402
from screenbridge.friends import Friends  # noqa: E402
from screenbridge.console_ui import __main__ as menu  # noqa: E402


def procs(*cmdlines):
    return lambda: [(i, "\0".join(c).encode()) for i, c in enumerate(cmdlines)]


class TestCurrentGame(unittest.TestCase):
    def test_reads_runemu_from_any_launcher(self):
        read = procs(["bash", "/usr/bin/runemu.sh", "/storage/roms/snes/Super Bomberman 3 (Europe).zip", "-Psnes"],
                     ["/usr/bin/retroarch", "-L", "x.so"])
        self.assertEqual(presence.current_game(read), {"name": "Super Bomberman 3", "system": "snes"})

    def test_not_screenbridge_itself_and_nothing_running(self):
        read = procs(["bash", "/usr/bin/runemu.sh", "/storage/roms/ports/ScreenBridge.sh", "-Pports"])
        self.assertIsNone(presence.current_game(read))
        self.assertIsNone(presence.current_game(procs(["sway"])))


class TestPresence(unittest.TestCase):
    def setUp(self):
        self.fr = Friends(os.path.join(tempfile.mkdtemp(), "friends.json"))
        self.cl = mock.Mock()
        self.game = {"name": "Contra", "system": "nes"}
        self.p = presence.Presence(self.fr, lambda: self.cl, probe=lambda: self.game)

    def test_off_by_default_says_nothing(self):
        self.p.tick()
        self.cl.heartbeat.assert_not_called()

    def test_on_tells_the_game_then_clears_it_once(self):
        with self.fr.edit() as d:
            d["me"]["show_game"] = True
        self.p.tick()
        self.cl.heartbeat.assert_called_with(self.game)
        self.game = None
        self.p.tick()
        self.cl.heartbeat.assert_called_with("")
        self.p.tick()
        self.assertEqual(self.cl.heartbeat.call_count, 2)


class TestMenu(unittest.TestCase):
    def app(self):
        c = mock.Mock()
        c.status.return_value = menu.MenuApp._demo_status()
        return menu.MenuApp(c, demo=True)

    def test_friend_status_shows_the_game_only_when_online(self):
        a = self.app()
        f = {"nick": "Lia", "playing": {"name": "Super Bomberman 3 Deluxe Edition", "system": "snes"}}
        a.f_pres = {"f1": "online"}
        self.assertEqual(a._friend_status("f1", f, {}), "jogando Super Bomberman 3… (SNES)")
        a.f_pres = {"f1": "away"}
        self.assertEqual(a._friend_status("f1", f, {"away": "fora da rede"}), "fora da rede")

    def test_asked_once_and_switch(self):
        a = self.app()
        a.screen = "showask"
        a.draw(menu.Canvas(menu.W, menu.H))
        a.act("back")
        self.assertIs(a.friends_store().me.get("show_game"), False)
        a.screen, a.o_sel = "fopts", [r[0] for r in a.fopts_rows()].index("f_show")
        a.draw(menu.Canvas(menu.W, menu.H))
        a.act("ok")
        self.assertIs(a.friends_store().me.get("show_game"), True)


if __name__ == "__main__":
    unittest.main()
