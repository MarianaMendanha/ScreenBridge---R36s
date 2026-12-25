import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import netplay  # noqa: E402
from screenbridge.console_ui import __main__ as menu  # noqa: E402


class TestArgs(unittest.TestCase):
    def test_runemu_arguments(self):
        self.assertEqual(netplay.host_args("Mari ❤"), ["--host", "--port=55435", "--nick=Mari"])
        self.assertEqual(netplay.client_args("100.64.0.2", "Lia"),
                         ["--connect=100.64.0.2", "--port=55435", "--nick=Lia"])
        with self.assertRaises(ValueError):
            netplay.client_args("1.2.3.4; rm -rf /", "x")
        self.assertEqual(netplay.safe_nick("***"), "ScreenBridge")

    def test_guest_waits_for_the_host(self):
        tries = []
        ok = netplay.wait_for_host("h", probe=lambda h, p: tries.append(1) or len(tries) >= 3,
                                   sleep=lambda s: None)
        self.assertTrue(ok)
        self.assertEqual(len(tries), 3)
        self.assertFalse(netplay.wait_for_host("h", stop=lambda: True, probe=lambda h, p: True))

    def test_settings_come_back_after_a_netplay_game(self):
        import tempfile
        d = tempfile.mkdtemp()
        sysc, rac, note = (os.path.join(d, n) for n in ("system.cfg", "retroarch.cfg", "note.json"))
        open(sysc, "w").write("global.netplay=0\naudio.volume=10\n")
        open(rac, "w").write('a = "1"\nsavestate_auto_save = "true"\n')
        netplay.note_settings({sysc: ("netplay.mode",), rac: ("savestate_auto_save",)}, note)
        open(sysc, "a").write("netplay.mode=host\n")                     # what runemu.sh leaves
        open(rac, "w").write('savestate_auto_save = "false"\na = "1"\n')
        self.assertTrue(netplay.restore_settings(note))
        self.assertEqual(open(sysc).read(), "global.netplay=0\naudio.volume=10\n")
        self.assertEqual(open(rac).read(), 'savestate_auto_save = "true"\na = "1"\n')
        self.assertFalse(os.path.exists(note))
        self.assertFalse(netplay.restore_settings(note))

    def test_heavy_systems_get_a_fixed_delay(self):
        import tempfile
        rac = os.path.join(tempfile.mkdtemp(), "retroarch.cfg")
        open(rac, "w").write('netplay_input_latency_frames_min = "0"\nx = "1"\n')
        self.assertEqual(netplay.set_delay("nes", rac), 0)
        self.assertEqual(netplay.set_delay("n64", rac), 3)
        self.assertEqual(open(rac).read(), 'x = "1"\nnetplay_input_latency_frames_min = "3"\n'
                                           'netplay_input_latency_frames_range = "0"\n')


def app():
    c = mock.Mock()
    c.status.return_value = menu.MenuApp._demo_status()
    a = menu.MenuApp(c, demo=True)
    a.friends_store()
    a.demo = False
    return a


class TestNetplayFlow(unittest.TestCase):
    def test_host_lobby_counts_the_ready_friend_and_hosts(self):
        a = app()
        g = {"name": "Contra", "system": "nes", "players": 2, "path": "/roms/nes/Contra.nes"}
        with mock.patch.object(menu.threading, "Thread"):
            a.open_lobby(g, 2)
        lb = a.g_wait
        lb.invited = [{"fid": "f1", "nick": "Lia", "t": time.time(), "state": "convidado…", "netplay": True}]
        self.assertFalse(lb.can_start())
        fr = a.friends_store()
        with mock.patch.object(fr, "reload", return_value={"replies": {"f1": {"ok": True, "t": time.time()}}}):
            a.invite_tick()
        self.assertEqual(lb.invited[0]["state"], "pronto pela rede")
        self.assertTrue(lb.can_start())
        a.ctl = mock.Mock()
        self.assertTrue(a.close_lobby(True))
        self.assertEqual(a.launch["name"], "Contra")
        self.assertEqual(a.launch_extra[0], "--host")

    def test_guest_says_yes_waits_and_connects(self):
        a = app()
        mine = {"name": "Contra", "system": "nes", "path": "/roms/nes/Contra (U).nes"}
        posted = []
        with mock.patch.object(menu, "friends_post", side_effect=lambda h, p, b, **k: posted.append((h, p, b))), \
                mock.patch.object(menu.netplay, "wait_for_host", return_value=True), \
                mock.patch.object(menu.threading, "Thread",
                                  side_effect=lambda target, daemon=None, args=(): mock.Mock(start=lambda: target(*args))):
            a._netplay_accept("f1", "Mari", "100.64.0.1", mine)
        self.assertEqual(posted[0][1], "/friends/reply")
        self.assertTrue(posted[0][2]["ok"])
        self.assertTrue(a.np_go)
        self.assertEqual(a.launch, mine)
        self.assertEqual(a.launch_extra[0], "--connect=100.64.0.1")

    def test_guest_gives_up_with_b(self):
        a = app()
        a.np_wait = {"fid": "f1", "nick": "Mari", "host": "100.64.0.1", "game": {}}
        a.screen = "npwait"
        a.draw(menu.Canvas(menu.W, menu.H))
        with mock.patch.object(menu, "friends_post") as post, \
                mock.patch.object(menu.threading, "Thread",
                                  side_effect=lambda target, daemon=None, args=(): mock.Mock(start=lambda: target(*args))):
            a.act("back")
        self.assertEqual((a.screen, a.np_wait), ("main", None))
        self.assertEqual(post.call_args[0][1], "/friends/hangup")


class TestBanner(unittest.TestCase):
    def setUp(self):
        self.a = app()
        fr = self.a.friends_store()
        with fr.edit() as d:
            d["friends"]["f1"] = {"nick": "Lia", "host": "100.64.0.2"}
            d["calls"]["f1"] = {"nick": "Lia", "t": time.time(), "key": "", "port": 8090,
                                "link": False, "game": {"name": "Contra"}}
        self.a.f_next_poll = 0
        self.a.demo = False
        with mock.patch.object(menu.threading, "Thread"):
            self.a.poll_friends()
        self.a.demo = False

    def test_a_new_call_slides_in_over_any_screen(self):
        self.assertEqual(self.a.banner["nick"], "Lia")
        self.assertIn("Contra", self.a.banner["text"])
        for scr in ("main", "games"):
            self.a.screen = scr
            self.a.draw(menu.Canvas(menu.W, menu.H))

    def test_b_says_no_to_the_host_and_frees_the_seat(self):
        with mock.patch.object(menu, "friends_post") as post, \
                mock.patch.object(menu.threading, "Thread",
                                  side_effect=lambda target, daemon=None, args=(): mock.Mock(start=lambda: target(*args))):
            self.a.act("back")
        self.assertIsNone(self.a.banner)
        self.assertEqual(post.call_args[0][:2], ("100.64.0.2", "/friends/hangup"))
        self.assertNotIn("f1", self.a.friends_store().data["calls"])

    def test_a_accepts(self):
        with mock.patch.object(self.a, "join_call") as join:
            self.a.act("ok")
        join.assert_called_once_with("f1")

    def test_it_goes_away_by_itself(self):
        self.a.banner["until"] = time.monotonic() - 1
        self.assertFalse(self.a.banner_on())


class TestPageAnswer(unittest.TestCase):
    """Aceitar / Agora não on the owner's page (client/web/invites.js)."""
    def setUp(self):
        import tempfile
        from screenbridge import app as app_mod
        from screenbridge.friends import Friends
        self.app_mod = app_mod
        self.fr = Friends(os.path.join(tempfile.mkdtemp(), "friends.json"))
        with self.fr.edit() as d:
            d["friends"]["f1"] = {"nick": "Lia", "host": "100.64.0.2"}
            d["calls"]["f1"] = {"nick": "Lia", "t": int(time.time()), "game": {"name": "Contra"}}
        self.t = int(time.time())
        self.srv = mock.Mock(friends=self.fr)

    def test_lists_and_says_no(self):
        S = self.app_mod.App
        self.assertEqual(S.friend_calls(self.srv), [{"fid": "f1", "nick": "Lia", "t": self.t, "link": False, "game": "Contra"}])
        with mock.patch("screenbridge.friends.post") as post:
            self.assertTrue(S.answer_call(self.srv, "f1", False))
        self.assertEqual(post.call_args[0][:2], ("100.64.0.2", "/friends/hangup"))
        self.assertEqual(S.friend_calls(self.srv), [])
        self.assertFalse(S.answer_call(self.srv, "f1", True))

    def test_yes_is_taken_by_the_menu(self):
        self.assertTrue(self.app_mod.App.answer_call(self.srv, "f1", True))
        a = app()
        a.friends_store = lambda: self.fr
        a.f_next_poll = 0
        with mock.patch.object(a, "accept_call") as acc, mock.patch.object(menu.threading, "Thread"):
            a.poll_friends()
        acc.assert_called_once_with("f1")
        self.assertFalse(self.fr.reload().get("page_accept"))


if __name__ == "__main__":
    unittest.main()


class SameBiosTest(unittest.TestCase):
    def test_gba_netplay_uses_builtin_bios_and_puts_it_back(self):
        import os
        import tempfile
        from unittest import mock
        from screenbridge import netplay
        d = tempfile.mkdtemp()
        opt, note = os.path.join(d, "gpSP", "gpSP.opt"), os.path.join(d, "note.json")
        os.makedirs(os.path.dirname(opt))
        with open(opt, "w", encoding="utf-8") as f:
            f.write('gpsp_bios = "auto"\ngpsp_drc = "enabled"\n')
        with mock.patch.dict(netplay.SAME_OPTS, {"gba": (opt, {"gpsp_bios": "builtin"})}):
            netplay.note_settings({opt: ("gpsp_bios",)}, note=note)
            self.assertTrue(netplay.set_same_opts("gba"))
            self.assertIn('gpsp_bios = "builtin"', open(opt, encoding="utf-8").read())
            self.assertFalse(netplay.set_same_opts("snes"))
            netplay.restore_settings(note=note)
        text = open(opt, encoding="utf-8").read()
        self.assertIn('gpsp_bios = "auto"', text)
        self.assertIn('gpsp_drc = "enabled"', text)
