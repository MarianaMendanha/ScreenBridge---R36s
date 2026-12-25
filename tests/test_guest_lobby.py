"""A friend's console waiting in the host's lobby: its own screen (no "Começar"), its
buttons stay on it (they never move the host's menu), up/down = play/watch."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
sys.path.insert(0, os.path.dirname(__file__))

from screenbridge.console_ui import friend_pad  # noqa: E402
from screenbridge.console_ui import __main__ as menu  # noqa: E402
from screenbridge.console_ui import gamemenu  # noqa: E402

ROOM = {"t": "room", "me": "g1", "lobby": {"game": "Contra", "system": "nes", "max": 2, "min": 2},
        "in_game": False, "people": [
            {"id": "h1", "nick": "Mari", "role": "host", "player": 0},
            {"id": "g1", "nick": "Luan", "role": "guest", "player": 0, "watch": True, "friend": "f2"}]}


class FakeWS:
    def __init__(self):
        self.closed, self.sent = False, []

    def send_text(self, t):
        self.sent.append(json.loads(t))

    def close(self):
        self.closed = True


def pad_in(room):
    p = friend_pad.FriendPad("Mari", "", 0, "", connect=lambda h, pt, path: None)
    p.ws, p.state = FakeWS(), "playing"
    p._hub_text(json.dumps(room))
    return p


class GuestLobbyTest(unittest.TestCase):
    def test_room_message_marks_the_lobby(self):
        p = pad_in(ROOM)
        self.assertTrue(p.in_lobby)
        self.assertEqual(p.me()["nick"], "Luan")
        p._hub_text(json.dumps(dict(ROOM, lobby=None)))      # the host started: the lobby closed
        self.assertFalse(p.in_lobby)
        p._hub_text(json.dumps(dict(ROOM, in_game=True)))
        self.assertFalse(p.in_lobby)

    def test_host_closing_the_lobby_sends_the_guest_home(self):
        # 25/12: the guest kept showing the host's menu (with its PIN) after the lobby closed
        p = pad_in(ROOM)
        p._hub_text(json.dumps(dict(ROOM, lobby=None, lobby_end="close")))
        self.assertTrue(p.want_leave)
        self.assertIn("fechou o lobby", p.error)
        p.pump(0)
        self.assertTrue(p.done)

    def test_host_starting_keeps_the_guest(self):
        p = pad_in(ROOM)
        p._hub_text(json.dumps(dict(ROOM, lobby=None, lobby_end="start")))
        self.assertFalse(p.want_leave)
        self.assertFalse(p.done)

    def test_play_on_my_console_needs_the_direct_link_and_the_sha(self):
        sha = "a" * 64
        room = dict(ROOM, lobby=dict(ROOM["lobby"], sha=sha))
        p = pad_in(room)
        self.assertEqual(p.own_sha(), "")            # through the hub: no address for the netplay
        p.direct, p.direct_addr = True, "192.168.137.50"
        self.assertEqual(p.own_sha(), sha)
        p.ask_own()
        self.assertEqual(p.ws.sent[-1], {"t": "room_own"})
        self.assertTrue(p.own_asked)
        p._hub_text(json.dumps({"t": "room_own_ok", "ok": True}))
        self.assertTrue(p.own_answer)
        self.assertFalse(p.own_asked)

    def test_guest_x_asks_only_with_the_same_file(self):
        app = menu.MenuApp(__import__("test_console").FakeCtl(), demo=True)
        room = dict(ROOM, lobby=dict(ROOM["lobby"], sha="b" * 64))
        p = pad_in(room)
        p.direct, p.direct_addr = True, "192.168.137.50"
        app.guest_lobby_key(p, "x")                  # no copy here: X keeps its old meaning
        self.assertNotIn({"t": "room_own"}, p.ws.sent)
        p.own_game = {"name": "Contra", "system": "nes", "path": "/x/Contra.nes"}
        app.guest_lobby_key(p, "x")
        self.assertEqual(p.ws.sent[-1], {"t": "room_own"})

    def test_guest_y_calls_its_own_friend_through_the_host(self):
        from unittest import mock
        app = menu.MenuApp(__import__("test_console").FakeCtl(), demo=True)
        p = pad_in(ROOM)
        cl = mock.Mock()
        friends = {"hm": {"nick": "Mari", "cloud": True}, "bia": {"nick": "Bia", "cloud": True}}
        fr = mock.Mock(data={"friends": friends})
        with mock.patch.object(app, "cloud", return_value=cl), \
                mock.patch.object(app, "friends_store", return_value=fr), \
                mock.patch.object(app, "online_friends",
                                  return_value=[("hm", "Mari", "online"), ("bia", "Bia", "online")]):
            app.guest_lobby_key(p, "y")
            self.assertEqual(p.call_rows, [("bia", "Bia")])   # never the lobby's owner
            app.guest_lobby_key(p, "a")
            for _ in range(50):
                if {"t": "room_call", "friend": "bia", "nick": "Bia"} in p.ws.sent:
                    break
                __import__("time").sleep(0.02)
        cl.vouch.assert_called_once_with("bia", "hm")
        self.assertIn({"t": "room_call", "friend": "bia", "nick": "Bia"}, p.ws.sent)
        self.assertIsNone(p.call_pick)

    def test_host_invites_the_guests_friend_in_its_name(self):
        from unittest import mock
        app = menu.MenuApp(__import__("test_console").FakeCtl(), demo=True)
        lb = mock.Mock(invited=[], top=2, game={"name": "Contra", "system": "nes"})
        with mock.patch.object(app, "cloud", return_value=object()), \
                mock.patch.object(app, "_invite_cloud_friend") as inv:
            app._guest_wants(lb, {"via": "f2", "by": "Luan", "friend": "bia", "nick": "Bia"})
            app._guest_wants(lb, {"via": "f2", "by": "Luan", "friend": "bia", "nick": "Bia"})   # once
            for _ in range(50):
                if inv.called:
                    break
                __import__("time").sleep(0.02)
        inv.assert_called_once_with("bia", {"nick": "Bia"}, {"name": "Contra", "system": "nes"}, "f2")
        self.assertEqual([i["state"] for i in lb.invited], ["chamado por Luan…"])

    def test_no_room_message_keeps_the_old_behaviour(self):
        p = friend_pad.FriendPad("Mari", "", 0, "", connect=lambda h, pt, path: None)
        p.state = "playing"
        self.assertFalse(p.in_lobby)

    def test_seat_sends_room_seat(self):
        p = pad_in(ROOM)
        p.seat(True)
        self.assertEqual(p.ws.sent[-1], {"t": "room_seat", "play": True})

    def test_menu_keys_play_watch_and_no_start(self):
        app = menu.MenuApp(FakeCtl(), demo=True)
        p = pad_in(ROOM)
        app.padmode, app.screen = p, "padmode"
        app.guest_lobby_key(p, "up")
        self.assertEqual(p.ws.sent[-1], {"t": "room_seat", "play": True})
        p._hub_text(json.dumps(dict(ROOM, people=[ROOM["people"][0], dict(ROOM["people"][1], player=2)])))
        app.guest_lobby_key(p, "down")
        self.assertEqual(p.ws.sent[-1], {"t": "room_seat", "play": False})
        n = len(p.ws.sent)
        app.guest_lobby_key(p, "start")                      # only the host starts
        self.assertEqual(len(p.ws.sent), n)
        app.draw(menu.Canvas(menu.W, menu.H))                # the guest lobby paints

    def test_cable_card_does_not_promise_trades(self):
        t = (gamemenu.CABLE["title"] + gamemenu.CABLE["text"]).lower()
        self.assertNotIn("troca", t)
        self.assertNotIn("cabo", t)


def FakeCtl():
    from test_console import FakeCtl as F
    return F()


if __name__ == "__main__":
    unittest.main()
