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
        a.act("back")
        self.assertEqual(a.screen, "fnear")   # B in the code editor: back to the consoles nearby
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
        out = [c[0][0] for c in self.a.alert.call_args_list]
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
        self.assertIn("Teo aceitou seu pedido", self.a.notify.call_args[0][0])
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

    def test_one_row_for_the_list_with_how_many_online(self):
        self.add("friend", 9)
        k = self.keys()
        self.assertEqual(k[-3:], ["f_all", "f_add", "f_me"])
        self.assertFalse([x for x in k if x.startswith("friend:")])   # no friend rows on the tab itself
        row = dict((a, (b, c)) for a, b, c in self.a.items())["f_all"]
        self.assertEqual(row, ("Lista de amigos", f"{self.a.online_friends_n()} online"))
        self.a.f_pres = {}
        self.assertEqual(dict((a, c) for a, _b, c in self.a.items())["f_all"], "ninguém online")
        self.a.sel = k.index("f_all")
        self.a.act("ok")
        self.assertEqual(self.a.screen, "fall")
        self.assertEqual(len(self.a.fall_list()), len(self.d["friends"]))
        for _ in range(14):
            self.a.act("down")
            self.a.draw(Canvas(menu.W, menu.H))   # scrolls with the selection

    def test_list_online_first_playing_first_then_names(self):
        self.a.open_fall()
        order = [f["nick"] for _fid, f in self.a.fall_list()]
        self.assertEqual(order, ["Lucas", "Teo", "Bia", "Duda"])   # Lucas plays, Teo is online
        self.a.f_pres["7a7a7a7a7a7a7a7a"] = "online"
        self.assertEqual([f["nick"] for _i, f in self.a.fall_list()][:3], ["Lucas", "Duda", "Teo"])

    def test_search_by_name(self):
        self.a.open_fall()
        self.a.act("y")                       # the letters open
        self.assertIsNotNone(self.a.fa_edit)
        self.a.fa_edit = menu.ED_CHARS.index("B")
        self.a.act("ok")
        self.assertEqual([f["nick"] for _i, f in self.a.fall_list()], ["Bia"])
        self.a.draw(Canvas(menu.W, menu.H))
        self.a.act("y")                       # deletes the letter
        self.assertEqual(len(self.a.fall_list()), 4)
        self.a.fa_query = "zz"
        self.a.fa_edit = None
        self.assertEqual(self.a.fall_list(), [])
        self.a.draw(Canvas(menu.W, menu.H))
        self.a.act("back")                    # B clears the search first
        self.assertEqual((self.a.screen, self.a.fa_query), ("fall", ""))
        self.a.act("back")
        self.assertEqual(self.a.screen, "main")

    def test_profile_shows_picture_last_seen_since_and_games(self):
        self.a.open_fall()
        self.a.fa_sel = 2
        self.a.act("ok")
        self.assertEqual((self.a.screen, self.a.fp_fid), ("fprof", "0f1e2d3c4b5a6978"))
        self.a.draw(Canvas(menu.W, menu.H))
        line, kind = self.a.friend_line("a1b2c3d4e5f60718", self.d["friends"]["a1b2c3d4e5f60718"])
        self.assertEqual((line, kind), ("jogando Street Fighter II (SNES)", "play"))
        line, kind = self.a.friend_line("0f1e2d3c4b5a6978", self.d["friends"]["0f1e2d3c4b5a6978"])
        self.assertEqual((line, kind), ("visto há 5 h", "off"))
        # Y twice takes the friend out; the list comes back
        self.a.act("y")
        self.a.act("y")
        self.assertEqual(self.a.screen, "fall")
        self.assertNotIn("0f1e2d3c4b5a6978", self.a.friends_store().data["friends"])

    def test_ago(self):
        now = time.time()
        self.assertEqual(menu.ago(now - 30), "agora")
        self.assertEqual(menu.ago(now - 600), "há 10 min")
        self.assertEqual(menu.ago(now - 7200), "há 2 h")
        self.assertEqual(menu.ago(now - 86400 * 1.5), "ontem")
        self.assertEqual(menu.ago(now - 86400 * 4), "há 4 dias")
        self.assertTrue(menu.ago(now - 86400 * 40).startswith("em "))

    def test_tab_bottom_rows(self):
        k = self.keys()
        self.assertEqual(k[-2:], ["f_add", "f_me"])
        self.assertEqual(self.a.items()[-1][1], "Você: " + self.a.fr.me["nick"])


class TestPictures(unittest.TestCase):
    def setUp(self):
        _args, self.a = menu.build(["--demo"])
        self.a.friends_store()

    def test_presets_and_refs(self):
        from screenbridge.console_ui import faces
        names = faces.presets()
        self.assertEqual(len(names), 12)
        self.assertEqual(faces.clean_ref("preset:gato"), "preset:gato")
        self.assertEqual(faces.clean_ref("preset:nada"), "")
        self.assertEqual(faces.clean_ref("img:0123456789abcdef"), "img:0123456789abcdef")
        self.assertEqual(faces.clean_ref("../etc/passwd"), "")
        self.assertTrue(faces.valid_png(b"\x89PNG\r\n\x1a\n" + b"x"))
        self.assertTrue(faces.valid_png(b"\xff\xd8\xff" + b"x"))
        self.assertFalse(faces.valid_png(b"GIF89a"))

    def test_cover_fills_the_circle(self):
        from screenbridge.console_ui import thumbs
        red, blue = bytes((255, 0, 0, 255)), bytes((0, 0, 255, 255))
        img = (4, 2, [red + blue * 2 + red, red + blue * 2 + red])    # wide: the middle is blue
        t = thumbs.fit(img, 8, 8, (0, 0, 0), cover=True)
        self.assertEqual((t.w, t.h), (8, 8))
        self.assertTrue(all(row == bytes((255, 0, 0, 255)) * 8 for row in t.rows))   # BGRA blue, no bars

    def test_choose_a_ready_made_picture(self):
        a = self.a
        a.open_fpic()
        self.assertEqual(a.screen, "fpic")
        a.draw(Canvas(menu.W, menu.H))
        a.pic_sel = 0
        a.act("ok")
        me = a.friends_store().me
        self.assertEqual(me["avatar"], "preset:" + __import__("screenbridge.console_ui.faces", fromlist=["x"]).presets()[0])
        self.assertTrue(me["avatar_dirty"])          # the hub hears it on the next sync
        self.assertEqual(a.screen, "fopts")
        a.open_fpic()
        a.pic_sel = len(__import__("screenbridge.console_ui.faces", fromlist=["x"]).presets())   # the last: no picture
        a.act("ok")
        self.assertEqual(a.friends_store().me["avatar"], "")

    def test_sync_sends_mine_and_takes_one_set_on_telegram(self):
        from screenbridge.console_ui import faces
        a = self.a
        hub = mock.Mock()
        hub.set_avatar.return_value = {"ok": True, "t": 500}
        a.set_my_avatar("preset:lua")
        a._sync_avatar(hub, {"id": "me", "avatar": "preset:gato", "avatar_t": 400})
        hub.set_avatar.assert_called_once_with("preset:lua", None)
        self.assertEqual(a.friends_store().me["avatar"], "preset:lua")   # mine was newer: kept
        # later, a photo sent to the bot: the hub's is newer, it comes down
        png = b"\x89PNG\r\n\x1a\n" + b"photo"
        ref = "img:" + faces.png_hash(png)
        hub.avatar_get.return_value = png
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(faces, "OWN", Path(tmp) / "avatar.png"):
            a._sync_avatar(hub, {"id": "me", "avatar": ref, "avatar_t": 900})
            self.assertEqual(a.friends_store().me["avatar"], ref)
            self.assertEqual((Path(tmp) / "avatar.png").read_bytes(), png)
        # nothing new: nothing happens
        hub.reset_mock()
        a._sync_avatar(hub, {"id": "me", "avatar": ref, "avatar_t": 900})
        hub.set_avatar.assert_not_called()
        hub.avatar_get.assert_not_called()


class TestPresenceAndHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fr = F.Friends(Path(self.tmp.name) / "friends.json")
        with self.fr.edit() as d:
            d["friends"]["a" * 16] = {"nick": "Lia", "host": "192.168.0.7", "since": 100}

    def tearDown(self):
        self.tmp.cleanup()

    def test_ping_tells_picture_and_game_only_when_shown(self):
        self.fr.set_avatar("preset:gato")
        self.fr.playing = lambda: {"name": "Contra", "system": "nes"}
        st, r = self.fr.handle("/friends/ping", {"id": "a" * 16})
        self.assertEqual((st, r["avatar"]), (200, "preset:gato"))
        self.assertNotIn("game", r)                    # "Mostrar o que estou jogando" is off
        with self.fr.edit() as d:
            d["me"]["show_game"] = True
        st, r = self.fr.handle("/friends/ping", {"id": "a" * 16})
        self.assertEqual(r["game"], {"name": "Contra", "system": "nes"})
        self.assertEqual(self.fr.handle("/friends/ping", {"id": "b" * 16})[0], 403)   # not a friend

    def test_own_picture_only_to_friends(self):
        (Path(self.tmp.name) / "avatar.png").write_bytes(b"\x89PNG\r\n\x1a\nme")
        self.fr.set_avatar("img:0123456789abcdef")
        st, r = self.fr.handle("/friends/avatar", {"id": "a" * 16})
        self.assertEqual(st, 200)
        self.assertEqual(self.fr.handle("/friends/avatar", {"id": "b" * 16})[0], 403)

    def test_same_wifi_friend_is_asked_directly(self):
        f = self.fr.data["friends"]["a" * 16]
        send = mock.Mock(return_value=(200, {"ok": True, "avatar": "preset:lua"}))
        self.assertEqual(F.presence_info(f, "me", [], send)[0], "online")    # not on Tailscale: still asked
        send.return_value = (0, {})
        self.assertEqual(F.presence_info(f, "me", [], send)[0], "away")

    def test_history_and_since(self):
        self.fr.add_history(["a" * 16, "z" * 16], {"name": "Contra", "system": "nes"})
        self.assertEqual(self.fr.data["history"]["a" * 16][0]["game"], "Contra")
        self.assertNotIn("z" * 16, self.fr.data["history"])          # not a friend
        for _ in range(25):
            self.fr.add_history(["a" * 16], {"name": "X", "system": "snes"})
        self.assertEqual(len(self.fr.data["history"]["a" * 16]), 20)
        self.fr.note_friend("a" * 16, since=50)
        self.fr.note_friend("a" * 16, since=900)                     # the earliest counts
        self.assertEqual(self.fr.data["friends"]["a" * 16]["since"], 50)


class TestMyProfile(unittest.TestCase):
    def setUp(self):
        _args, self.a = menu.build(["--demo"])
        fr = self.a.friends_store()
        with fr.edit() as d:
            d["friends"] = {}
            d["friends"]["a" * 16] = {"nick": "Lia"}
            d["friends"]["b" * 16] = {"nick": "Teo"}
            d["history"] = {
                "a" * 16: [{"game": "Contra", "system": "nes", "t": 1000}, {"game": "Tetris", "system": "gb", "t": 500}],
                "b" * 16: [{"game": "Contra", "system": "nes", "t": 1030}, {"game": "Sonic", "system": "megadrive", "t": 800},
                           {"game": "Doom", "system": "psx", "t": 300}, {"game": "Pong", "system": "nes", "t": 100}]}

    def test_last_four_games_with_who_played(self):
        rows = self.a.recent_together(4)
        self.assertEqual([r[0] for r in rows], ["Contra", "Sonic", "Tetris", "Doom"])
        self.assertEqual(sorted(rows[0][2]), ["Lia", "Teo"])       # started together: one line
        self.assertEqual(rows[1][2], ["Teo"])

    def test_opens_from_voce_and_draws(self):
        a = self.a
        a.screen = "fme"
        a.draw(Canvas(menu.W, menu.H))
        a.act("ok")
        self.assertEqual(a.screen, "fopts")
        a.act("back")
        self.assertEqual(a.screen, "fme")
        a.act("back")
        self.assertEqual(a.screen, "main")
        with a.friends_store().edit() as d:
            d["history"] = {}
        a.screen = "fme"
        a.draw(Canvas(menu.W, menu.H))                              # "Ainda nenhum…"


class TestRoomPageInvite(unittest.TestCase):
    """Sala online on the QR screen: an open room shows the invite (link with its token + PIN),
    not only the bare address, which lets nobody in."""
    def setUp(self):
        _args, self.a = menu.build(["--demo"])
        self.a.demo = False
        self.a.funnel_st = {"available": True, "on": True, "url": "https://r36s.ts.net", "state": "ready"}

    def wait(self):
        for _ in range(100):
            if not getattr(self.a, "_inv_busy", False):
                return
            time.sleep(0.02)

    def test_open_room_shows_link_with_token_and_pin(self):
        a = self.a
        a.ctl = mock.Mock()
        a.ctl.room_invite.return_value = {"ok": True, "url": "https://r36s.ts.net/#sala=TOKEN", "pin": "4821",
                                          "exp": time.time() + 86400}
        self.assertIsNone(a.room_invite_info())          # fetched in the background
        self.wait()
        inv = a.room_invite_info()
        self.assertEqual((inv["url"], inv["pin"]), ("https://r36s.ts.net/#sala=TOKEN", "4821"))
        a.room_invite_info()
        self.assertEqual(a.ctl.room_invite.call_count, 1)  # kept, not a new token every frame
        a.screen = "qr"
        a.qr_page = [n for n, _u in a.qr_pages()].index(menu.ROOM_PAGE)
        a.draw(Canvas(menu.W, menu.H))
        a.funnel_st = dict(a.funnel_st, on=False)           # closed: the PIN changes, forget it
        self.assertIsNone(a.room_invite_info())
        self.assertIsNone(a.room_inv)

    def test_failure_is_said_and_retried_later(self):
        a = self.a
        a.ctl = mock.Mock()
        a.ctl.room_invite.return_value = {"ok": False, "error": "A Sala está desligada"}
        a.room_invite_info()
        self.wait()
        self.assertEqual(a.room_inv_err, "A Sala está desligada")
        a.room_invite_info()
        self.assertEqual(a.ctl.room_invite.call_count, 1)   # waits before asking again


class TestLobbyMusic(unittest.TestCase):
    def test_music_file_and_loop(self):
        import wave
        from screenbridge.console_ui import ui_sound
        with wave.open(str(ui_sound.MUSIC)) as w:
            secs = w.getnframes() / w.getframerate()
            self.assertEqual((w.getnchannels(), w.getsampwidth()), (1, 2))
        self.assertTrue(15 < secs < 60)

    def test_on_in_the_lobby_off_elsewhere_and_a_setting(self):
        _args, a = menu.build(["--demo"])
        self.assertTrue(a.lobby_music())
        with tempfile.TemporaryDirectory() as tmp:
            a.demo = False
            with mock.patch.object(a, "_menu_prefs_path", return_value=Path(tmp) / "menu.json"):
                a.set_lobby_music(False)
                self.assertFalse(a.lobby_music())
                rows = dict((k, v) for k, _l, v in a.game_options(None))
                self.assertEqual(rows["music"], "Não")

    def test_player_calls_once_per_change(self):
        from screenbridge.console_ui import ui_sound
        p = ui_sound._Player()
        p._out = mock.Mock()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SB_MUTE", None)
            p.music(True)
            p.music(True)
            p.music(False)
            p.music(False)
        self.assertEqual([c[0] for c in p._out.music.call_args_list], [(True,), (False,)])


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
        self.assertEqual(a.notify.call_args[0][0], "Teo aceitou seu pedido de amizade enquanto você estava fora")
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
