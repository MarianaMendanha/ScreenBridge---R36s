"""Consoles nearby: "Adicionar amigo" finds who has ScreenBridge open on the same Wi-Fi.

Two consoles are simulated on this machine: each has its own friends.json, its own friend
server (HTTP) and its own "who is near?" listener (UDP), on ports of its own."""

import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import friends as F  # noqa: E402
from screenbridge.console_ui import __main__ as menu  # noqa: E402
from screenbridge.console_ui.render import Canvas  # noqa: E402


def free_port(kind=socket.SOCK_STREAM) -> int:
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def wait_for(cond, limit: float = 5.0) -> None:
    end = time.monotonic() + limit
    while not cond():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


class TestNearScan(unittest.TestCase):
    def test_listen_answers_and_scan_finds_without_myself(self):
        port = free_port(socket.SOCK_DGRAM)
        info = {"id": "1111222233334444", "nick": "Console da Bia", "code": "BKA234", "hub_code": "",
                "hub_id": ""}
        sock = F.near_listen(lambda: info, port=port, host="127.0.0.1")
        self.assertIsNotNone(sock)
        try:
            found = F.near_scan(port=port, wait=0.6, targets=["127.0.0.1"])
            self.assertEqual([(p["nick"], p["code"], p["host"]) for p in found],
                             [("Console da Bia", "BKA234", "127.0.0.1")])
            self.assertEqual(F.near_scan(exclude={"1111222233334444"}, port=port, wait=0.4,
                                         targets=["127.0.0.1"]), [])   # this console itself
        finally:
            sock.close()

    def test_quiet_until_ready_and_junk_is_ignored(self):
        port = free_port(socket.SOCK_DGRAM)
        sock = F.near_listen(lambda: None, port=port, host="127.0.0.1")   # hub code not known yet
        try:
            self.assertEqual(F.near_scan(port=port, wait=0.4, targets=["127.0.0.1"]), [])
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.sendto(b"hello", ("127.0.0.1", port))   # not the question: no answer, no crash
            s.close()
        finally:
            sock.close()

    def test_a_bad_reply_is_dropped(self):
        port = free_port(socket.SOCK_DGRAM)
        sock = F.near_listen(lambda: {"id": "nothex!", "nick": "x"}, port=port, host="127.0.0.1")
        try:
            self.assertEqual(F.near_scan(port=port, wait=0.4, targets=["127.0.0.1"]), [])
        finally:
            sock.close()


class Console:
    """One simulated console: friends.json, friend server, nearby listener."""

    def __init__(self, root: Path, nick: str):
        self.store = F.Friends(root / f"{nick}.json")
        self.store.set_nick(nick)
        self.http = free_port()
        self.srv = F.serve(self.store, port=self.http, host="127.0.0.1")

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class TestTwoConsoles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.mari = Console(root, "Mari")
        self.bia = Console(root, "Bia")

    def tearDown(self):
        self.mari.close()
        self.bia.close()
        self.tmp.cleanup()

    def menu_for(self, c: Console):
        _args, a = menu.build(["--demo"])
        a.demo = False                       # the real paths, with this console's own store
        a.fr = c.store
        a.f_cloud = False                    # no friends hub: straight over the local network
        a.notify = mock.Mock()
        return a

    def test_find_bia_ask_and_she_accepts_on_her_console(self):
        mari, bia = self.menu_for(self.mari), self.menu_for(self.bia)
        udp = free_port(socket.SOCK_DGRAM)
        listener = F.near_listen(bia.near_info, port=udp, host="127.0.0.1")
        real_scan = F.near_scan
        bia_http = self.bia.http

        def post_to_bia(host, path, body, timeout=3.0):   # Bia's friend server, on its own port
            return F.post(host, path, body, port=bia_http, timeout=timeout)
        try:
            with mock.patch.object(F, "near_scan",
                                   lambda exclude=(): real_scan(exclude, port=udp, wait=0.5, targets=["127.0.0.1"])), \
                    mock.patch.object(menu, "friends_post", post_to_bia):
                mari.screen = "main"
                mari.open_near()
                self.assertEqual(mari.screen, "fnear")
                mari.draw(Canvas(menu.W, menu.H))      # "Procurando consoles por perto…"
                wait_for(lambda: not mari.near["busy"])
                rows = mari.near_rows()
                self.assertEqual([(k.split(":")[0], n, s) for k, n, s in rows],
                                 [("near", "Bia", "pedir amizade"), ("code", "Digitar código", "de um amigo longe")])
                mari.draw(Canvas(menu.W, menu.H))
                ok, msg = mari.request_near(mari.near["rows"][0])
                self.assertTrue(ok, msg)
                self.assertIn("Pedido enviado para Bia", msg)
                self.assertEqual(mari.near_rows()[0][2], "pedido enviado")
                # Bia's console shows the request in Amigos; A accepts it there
                self.bia.store.reload()
                inc = self.bia.store.data["incoming"]
                self.assertEqual([r["nick"] for r in inc.values()], ["Mari"])
                self.assertEqual(list(inc.values())[0]["host"], "127.0.0.1")   # how Bia reaches Mari

                def post_to_mari(host, path, body, timeout=3.0):
                    return F.post(host, path, body, port=self.mari.http, timeout=timeout)
                with mock.patch.object(menu, "friends_post", post_to_mari):
                    keys = [k for k, *_ in bia.friend_items()]
                    self.assertIn("inc:" + self.mari.store.me["id"], keys)
                    ok, _msg = bia._answer_request(self.mari.store.me["id"], True)
                    self.assertTrue(ok)
                self.mari.store.reload()
                self.bia.store.reload()
                self.assertIn(self.bia.store.me["id"], self.mari.store.data["friends"])
                self.assertIn(self.mari.store.me["id"], self.bia.store.data["friends"])
                # scanning again: Bia shows as a friend already, A only says so
                mari.scan_near()
                wait_for(lambda: not mari.near["busy"])
                self.assertEqual(mari.near_rows()[0][2], "já é amigo")
        finally:
            listener.close()

    def test_the_last_row_types_a_code_and_b_goes_back(self):
        a = self.menu_for(self.mari)
        with mock.patch.object(F, "near_scan", lambda exclude=(): []):
            a.screen = "main"
            a.open_near()
            wait_for(lambda: not a.near["busy"])
        a.draw(Canvas(menu.W, menu.H))                    # "Nenhum console por perto agora."
        self.assertEqual([k for k, *_ in a.near_rows()], ["code"])
        a.act("ok")
        self.assertEqual((a.screen, a.f_mode), ("fedit", "code"))
        a.screen = "fnear"
        a.act("back")
        self.assertEqual(a.screen, "main")

    def test_with_the_hub_it_answers_only_once_its_code_is_known(self):
        a = self.menu_for(self.mari)
        a.f_cloud = mock.Mock()
        a.f_cloud_code, a.f_cloud_id = "", ""
        self.assertIsNone(a.near_info())
        a.f_cloud_code, a.f_cloud_id = "HUB234", "abcdef0123456789"
        info = a.near_info()
        self.assertEqual((info["hub_code"], info["hub_id"], info["nick"]), ("HUB234", "abcdef0123456789", "Mari"))

    def test_both_on_the_hub_the_request_goes_through_it(self):
        a = self.menu_for(self.mari)
        a.f_cloud = mock.Mock()
        p = {"id": "1111222233334444", "nick": "Bia", "code": "BKA234", "hub_code": "HUB234",
             "hub_id": "abcdef0123456789", "host": "192.168.0.23"}
        with mock.patch.object(a, "_send_request", return_value=(True, "Pedido enviado")) as send:
            self.assertTrue(a.request_near(p)[0])
        send.assert_called_once_with("HUB234")
        a.near["rows"] = [p]
        self.assertEqual(a.near_rows()[0][2], "pedido enviado")
        with a.fr.edit() as d:
            d["friends"]["abcdef0123456789"] = {"nick": "Bia", "host": "", "since": 1, "cloud": True}
        self.assertEqual(a.near_rows()[0][2], "já é amigo")   # a hub friend, by its hub id


class TestFriendSounds(unittest.TestCase):
    """A request, an accepted request, a call: each one sound, once."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = F.Friends(Path(self.tmp.name) / "f.json")
        _args, a = menu.build(["--demo"])
        a.demo, a.fr, a.f_cloud = False, self.store, False
        a.notify = mock.Mock()
        a.alert = mock.Mock()
        self.a = a

    def tearDown(self):
        self.tmp.cleanup()

    def poll(self):
        self.a.f_next_poll = 0.0
        with mock.patch.object(self.a, "on_friends_tab", return_value=False):
            self.a.poll_friends()

    def sounds(self):
        out = [c.args[0] for c in self.a.alert.call_args_list]
        self.a.alert.reset_mock()
        return out

    def test_request_accepted_and_call(self):
        self.poll()
        self.assertEqual(self.sounds(), [])
        with self.store.edit() as d:
            d["incoming"]["1111222233334444"] = {"nick": "Bia", "host": "", "t": time.time()}
        self.poll()
        self.poll()                                   # still there: no second sound
        self.assertEqual(self.sounds(), ["friend"])
        self.store.accept_incoming("1111222233334444")   # I accepted it here: no sound
        self.poll()
        self.assertEqual(self.sounds(), [])
        with self.store.edit() as d:                  # Teo accepted my request
            d["friends"]["5555666677778888"] = {"nick": "Teo", "host": "", "since": 1}
        self.poll()
        self.assertEqual(self.sounds(), ["friend"])
        self.assertIn("Teo aceitou seu pedido", self.a.notify.call_args.args[0])
        with self.store.edit() as d:
            d["calls"]["5555666677778888"] = {"nick": "Teo", "t": time.time(), "key": "", "port": 8090}
        self.poll()
        self.poll()
        self.assertEqual(self.sounds(), ["call"])

    def test_the_sounds_are_short_wavs(self):
        import io
        import wave
        from screenbridge.console_ui import ui_sound
        self.assertEqual(set(ui_sound.SOUNDS), {"move", "page", "select", "toggle", "back", "friend", "call"})
        for name in ui_sound.SOUNDS:
            with wave.open(io.BytesIO(ui_sound.wav(name))) as w:
                secs = w.getnframes() / w.getframerate()
            limit = (0.3, 2.0) if name in ("friend", "call") else (0.03, 0.2)   # blips stay short
            self.assertTrue(limit[0] < secs < limit[1], (name, secs))

    def test_no_files_from_the_system(self):
        src = Path(menu.__file__).with_name("ui_sound.py").read_text(encoding="utf-8")
        self.assertNotIn("/usr/share", src)
        self.assertNotIn(".ogg", src)


class TestFriendsTab(unittest.TestCase):
    """News first (one row per kind), friends while they fit, then "Todos os amigos"."""

    def setUp(self):
        _args, a = menu.build(["--demo"])
        a.friends_store()
        a.tab = [n for n, _k in menu.TABS].index("Amigos")
        self.a, self.d = a, a.fr.data
        self.d["incoming"], self.d["calls"] = {}, {}

    def keys(self):
        return [k for k, *_ in self.a.items()]

    def add(self, kind, n):
        for i in range(n):
            fid = f"{kind[0] * 4}{i:012d}"[:16].replace("c", "c").ljust(16, "0")
            fid = "".join(ch if ch in "0123456789abcdef" else "a" for ch in fid)
            if kind == "call":
                self.d["calls"][fid] = {"nick": f"P{i}", "t": time.time(), "key": "", "port": 8090}
            elif kind == "inc":
                self.d["incoming"][fid] = {"nick": f"R{i}", "host": "", "t": time.time()}
            else:
                self.d["friends"][fid] = {"nick": f"F{i}", "host": "", "since": 1}

    def test_one_of_each_shows_itself_more_open_a_list(self):
        self.add("call", 1)
        self.add("inc", 1)
        k = self.keys()
        self.assertTrue(k[0].startswith("call:") and k[1].startswith("inc:"))
        self.add("call", 3)
        self.add("inc", 2)
        k = self.keys()
        self.assertEqual(k[:2], ["f_calls", "f_reqs"])
        self.assertEqual(self.a.items()[0][1], "3 convites para jogar")
        self.assertLessEqual(len(k), menu.FRIEND_ROWS)
        self.a.sel = 1
        self.a.act("ok")
        self.assertEqual((self.a.screen, self.a.fl_kind), ("flist", "reqs"))
        self.assertEqual(len(self.a.flist_rows()), 2)
        self.a.draw(Canvas(menu.W, menu.H))
        self.a.act("back")
        self.assertEqual(self.a.screen, "main")

    def test_every_friend_reachable(self):
        self.add("friend", 9)
        n = len(self.d["friends"])
        k = self.keys()
        self.assertLessEqual(len(k), menu.FRIEND_ROWS)
        self.assertIn("f_all", k)
        self.assertEqual(dict((a, b) for a, b, _c in self.a.items())["f_all"], f"Todos os amigos ({n})")
        self.a.sel = k.index("f_all")
        self.a.act("ok")
        self.assertEqual((self.a.screen, self.a.fl_kind), ("flist", "friends"))
        self.assertEqual(len(self.a.flist_rows()), n)
        for _ in range(n + 2):
            self.a.act("down")
            self.a.draw(Canvas(menu.W, menu.H))   # scrolls with the selection

    def test_few_friends_need_no_list(self):
        k = self.keys()
        self.assertNotIn("f_all", k)
        self.assertEqual(k[-2:], ["f_add", "f_me"])
        self.assertEqual(self.a.items()[-1][1], "Você: " + self.a.fr.me["nick"])


class TestAcceptedWhileAway(unittest.TestCase):
    def test_a_friend_added_with_the_menu_closed_is_told_once(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = F.Friends(Path(tmp.name) / "f.json")

        def menu_once():
            _args, a = menu.build(["--demo"])
            a.demo, a.fr, a.f_cloud = False, store, False
            a.notify, a.alert = mock.Mock(), mock.Mock()
            a.f_next_poll = 0.0
            with mock.patch.object(a, "on_friends_tab", return_value=False):
                a.poll_friends()
            return a
        a = menu_once()                                   # first run: remembers, says nothing
        a.alert.assert_not_called()
        with store.edit() as d:                            # menu closed; Teo accepts
            d["friends"]["5555666677778888"] = {"nick": "Teo", "host": "", "since": 1}
        a = menu_once()
        a.alert.assert_called_once_with("friend")
        self.assertEqual(a.notify.call_args.args[0], "Teo aceitou seu pedido de amizade enquanto você estava fora")
        a = menu_once()                                   # told once
        a.alert.assert_not_called()


class TestInvitesEnd(unittest.TestCase):
    def test_closing_the_lobby_cancels_every_invitation(self):
        _args, a = menu.build(["--demo"])
        a.friends_store()
        with a.fr.edit() as d:
            d["friends"]["cccc000000000001"] = {"nick": "Nuvem", "host": "", "since": 1, "cloud": True}
            d["friends"]["aaaa000000000002"] = {"nick": "Lan", "host": "192.168.0.9", "since": 1}
        hub = mock.Mock()
        a.cloud = lambda: hub
        a.ctl = mock.Mock()
        lb = mock.Mock()
        lb.invited = [{"fid": "cccc000000000001", "invite": "i" * 24}, {"fid": "aaaa000000000002"}]
        a.g_wait = lb
        with mock.patch.object(menu, "friends_post") as post:
            self.assertFalse(a.close_lobby(False))
        hub.invite_cancel.assert_called_once_with("i" * 24)
        post.assert_called_once_with("192.168.0.9", "/friends/hangup", {"id": a.fr.me["id"]})

    def test_starting_the_game_keeps_them(self):
        _args, a = menu.build(["--demo"])
        a.friends_store()
        a.ctl = mock.Mock()
        lb = mock.Mock()
        lb.invited = [{"fid": "cccc000000000001", "invite": "i" * 24}]
        lb.ready_invites.return_value = 0
        a.g_wait = lb
        with mock.patch.object(a, "_cancel_invites") as cancel:
            self.assertTrue(a.close_lobby(True))
        cancel.assert_not_called()


class TestDemo(unittest.TestCase):
    def test_demo_screen(self):
        _args, a = menu.build(["--demo"])
        a.friends_store()
        a.open_near()
        wait_for(lambda: not a.near["busy"])
        a.draw(Canvas(menu.W, menu.H))
        a.act("ok")
        self.assertEqual(a.near_rows()[0][2], "pedido enviado")


if __name__ == "__main__":
    unittest.main()
