"""A friend who joined through the hub switches to a direct link (and gets the picture)
when the host's console answers on one of the addresses it offered."""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import cloud  # noqa: E402
from screenbridge.console_ui import friend_pad  # noqa: E402


class FakeWS:
    def __init__(self, name):
        self.name, self.closed, self.sent = name, False, []

    def send_text(self, t):
        self.sent.append(t)

    def close(self):
        self.closed = True


class DirectTest(unittest.TestCase):
    def test_addresses_cable_first_tailscale_last(self):
        out = ("1: lo    inet 127.0.0.1/8 scope host lo\n"
               "2: tailscale0    inet 100.105.252.36/32 scope global tailscale0\n"
               "3: gadget    inet 192.168.137.50/24 scope global gadget\n"
               "4: gadget    inet 169.254.170.2/16 scope link gadget\n")
        with mock.patch("subprocess.run", return_value=mock.Mock(stdout=out)):
            self.assertEqual(cloud.local_addresses(), ["192.168.137.50", "100.105.252.36"])

    def test_switches_to_the_first_address_that_answers(self):
        pad = friend_pad.FriendPad("Mari", "", 0, "", connect=lambda h, p, path: None)
        hub = FakeWS("hub")
        pad.ws = hub
        direct = FakeWS("direct")
        tried = []

        def connect(h, p, path):
            tried.append((h, p, path))
            if h == "10.0.0.9":
                raise OSError("no route")
            return direct
        pad.direct_connect = connect
        pad._try_direct({"t": "direct", "addrs": ["10.0.0.9", "192.168.137.50"], "port": 8090, "key": "K"})
        self.assertEqual(tried, [("10.0.0.9", 8090, "/ws?play=K"), ("192.168.137.50", 8090, "/ws?play=K")])
        self.assertIs(pad.ws, direct)
        self.assertTrue(hub.closed)
        self.assertEqual(pad.direct_addr, "192.168.137.50")

    def test_stays_on_the_hub_when_nothing_answers(self):
        pad = friend_pad.FriendPad("Mari", "", 0, "", connect=lambda h, p, path: None)
        hub = FakeWS("hub")
        pad.ws = hub

        def connect(h, p, path):
            raise OSError("no")
        pad.direct_connect = connect
        pad._try_direct({"t": "direct", "addrs": ["10.0.0.9"], "port": 8090, "key": "K"})
        self.assertIs(pad.ws, hub)
        self.assertFalse(hub.closed)
        self.assertFalse(pad._trying)

    def test_ignores_other_messages(self):
        pad = friend_pad.FriendPad("Mari", "", 0, "", connect=lambda h, p, path: None)
        pad._hub_text(json.dumps({"t": "peer", "here": True}))
        self.assertFalse(pad._trying)


class LobbyFacesTest(unittest.TestCase):
    """The lobby shows each person's profile picture: the console's own (P1) and a friend's
    console by that friend's picture; the initial only when there is none."""

    def test_friend_guest_gets_their_picture(self):
        from screenbridge.console_ui import lobby as lobby_mod
        calls = []

        class Faces:
            def sprite(self, ref, nick, size, bg, ring=None, fid=""):
                calls.append((ref, nick, fid))
                return lobby_mod.Sprite if False else mock.Mock(letter=None)
        av = lobby_mod.Avatars(lambda cid: None, faces=Faces())
        lb = lobby_mod.Lobby({"name": "Cuphead"}, 2, 2, {"nick": "Mari", "face": "preset:flor"}, av,
                             {k: (0, 0, 0) for k in ("BG", "PANEL", "LINE", "TEXT", "MUTED", "ACCENT", "OK", "BAD")})
        lb.face_of = lambda fid: "img:0123456789abcdef" if fid == "f2" else ""
        lb.update({"people": [{"id": "c9", "nick": "Luan", "role": "guest", "player": 2, "friend": "f2"}],
                   "seated": 2})
        av.sprite(lb._person("c9"), 72, (0, 0, 0), (1, 2, 3))
        av.sprite(lb._person("host"), 72, (0, 0, 0), (1, 2, 3))
        self.assertEqual(calls, [("img:0123456789abcdef", "Luan", "f2"), ("preset:flor", "Mari", "")])


if __name__ == "__main__":
    unittest.main()
