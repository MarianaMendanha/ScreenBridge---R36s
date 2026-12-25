"""Many spectators through Cloudflare (live.py): the publisher and the room's seats."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge.cloud import CloudError  # noqa: E402
from screenbridge.live import KEY_S, REPORT_S, Publisher  # noqa: E402


class FakeCloud:
    url = "https://hub.example.test"

    def __init__(self, refuse=None):
        self.calls, self.refuse = [], refuse

    def call(self, method, path, body=None):
        self.calls.append((path, body))
        if self.refuse and path == "/v1/live/start":
            raise CloudError(self.refuse, "não configurado")
        if path == "/v1/live/start":
            return {"ok": True, "sessionId": "s1", "sdp": "v=0 offer"}
        if path == "/v1/live/ready":
            return {"ok": True, "id": 3, "watch": "w" * 24, "channel": "frames", "maxPacketLifeTime": 1500}
        if path == "/v1/live/report":
            return {"ok": True, "allowed": body["bytes"] < 10 ** 9}
        return {"ok": True}


class FakePeer:
    def __init__(self, on_event):
        self.on_event, self.sent, self.opened, self.closed = on_event, [], None, False
        self.max_message = 1 << 20

    def take_offer(self, sdp):
        assert sdp == "v=0 offer"
        return "v=0 answer"

    def open_channel(self, stream, name, life):
        self.opened = (stream, name, life)

    def buffered(self):
        return 0

    def send(self, data):
        self.sent.append(data)
        return True

    def close(self):
        self.closed = True


class Frame:
    def __init__(self, seq):
        self.seq = seq

    def message(self, base):
        return (b"K" if base == -1 else b"P") * 100


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def run_now(pub):
    """Publisher.start() connects in a thread; here, in line."""
    pub.state = "connecting"
    pub._connect()


class TestPublisher(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.cloud = FakeCloud()
        self.pub = Publisher(self.cloud, FakePeer, clock=self.clock)
        self.changes = []
        self.pub.on_change = lambda: self.changes.append(self.pub.state)

    def test_connects_and_sends_once_for_everyone(self):
        run_now(self.pub)
        peer = self.pub.peer
        self.assertEqual(peer.opened, (3, "frames", 1500))
        self.assertEqual(self.cloud.calls[1], ("/v1/live/ready", {"sessionId": "s1", "sdp": "v=0 answer"}))
        self.assertEqual(self.pub.info(), {})          # not open yet
        self.pub._event({"t": "open"})
        self.assertEqual(self.pub.info(), {"hub": FakeCloud.url, "watch": "w" * 24})
        self.assertFalse(self.pub.offer(Frame(1)))       # nobody watches through Cloudflare: nothing sent
        self.pub.viewers = 5
        self.assertTrue(self.pub.offer(Frame(2)))
        self.assertTrue(self.pub.offer(Frame(3)))
        self.assertFalse(self.pub.offer(Frame(3)))       # same frame twice: no
        self.assertEqual([d[:1] for d in peer.sent], [b"K", b"P"])   # whole, then patches
        self.clock.t += KEY_S
        self.pub.offer(Frame(4))
        self.assertEqual(peer.sent[-1][:1], b"K")        # a whole picture every KEY_S
        self.pub.key_now()
        self.pub.offer(Frame(5))
        self.assertEqual(peer.sent[-1][:1], b"K")        # someone new: whole now
        self.assertGreater(self.pub.egress, 4 * 100 * 5)  # what Cloudflare sends: each message x 5 pages

    def test_reports_usage_and_stops_at_the_cap(self):
        run_now(self.pub)
        self.pub._event({"t": "open"})
        self.pub.viewers = 1
        self.pub.offer(Frame(1))
        self.pub.egress = 2 * 10 ** 9                    # over the fake cap
        self.clock.t += REPORT_S
        import threading
        before = set(threading.enumerate())
        self.pub.offer(Frame(2))
        for t in set(threading.enumerate()) - before:
            t.join(2)
        self.assertEqual(self.cloud.calls[-1][0], "/v1/live/report")
        self.assertEqual(self.pub.state, "refused")
        self.assertTrue(self.pub.peer is None)
        self.assertEqual(self.pub.info(), {})

    def test_not_set_up_waits_before_trying_again(self):
        pub = Publisher(FakeCloud(refuse=501), FakePeer, clock=self.clock)
        run_now(pub)
        self.assertEqual(pub.state, "refused")
        pub.start()
        self.assertEqual(pub.state, "refused")          # not yet
        self.clock.t = pub.retry_at
        pub.cloud.refuse = None
        import threading
        before = set(threading.enumerate())
        pub.start()
        for t in set(threading.enumerate()) - before:
            t.join(2)
        self.assertEqual(pub.state, "connecting")      # tried again (waits for the channel to open)
        self.assertEqual([c[0] for c in pub.cloud.calls].count("/v1/live/start"), 2)

    def test_channel_closing_falls_back(self):
        run_now(self.pub)
        self.pub._event({"t": "open"})
        peer = self.pub.peer
        self.pub._event({"t": "closed", "why": "falhou"})
        self.assertTrue(peer.closed)
        self.assertEqual(self.pub.state, "failed")
        self.assertEqual(self.pub.info(), {})


try:
    import resource  # noqa: F401 - app.py needs it (the console, Linux)
    HAVE_APP = True
except ImportError:
    HAVE_APP = False


@unittest.skipUnless(HAVE_APP, "app.py runs on the console (Linux)")
class TestRoomSeats(unittest.TestCase):
    def setUp(self):
        from screenbridge import config as config_mod
        from screenbridge.app import App
        over = {"server": {"port": "9", "host": "127.0.0.1"},
                "capture": {"backend": "synthetic"}, "input": {"backend": "simulated"},
                "system": {"discovery": "false", "nice": ""}, "stream": {"webrtc": "off"}}
        self.app = App(config_mod.load(None, over))

    def add(self, nick, player, gkey, watch=False):
        from screenbridge.app import Client

        class Sent:
            def __init__(self):
                self.out, self.bin = [], []

            def send_text(self, text):
                self.out.append(json.loads(text))

            def send_binary(self, data):
                self.bin.append(data)

            def buffered(self):
                return 0
        c = Client(Sent(), ("127.0.0.1", 1))
        c.guest = c.authed = True
        c.nick, c.player, c.gkey, c.joined, c.watch = nick, player, gkey, len(self.app.clients) + 1, watch
        self.app.clients[c.id] = c
        self.app.lobby_slot[gkey] = player
        if player:
            self.app.input.players_msg(c.id, {"use": [player]}, label=nick)
        return c

    def test_stop_playing_gives_the_seat_to_the_next_in_line(self):
        app = self.app
        a, b, c = self.add("Ana", 2, "ka"), self.add("Bia", 3, "kb"), self.add("Caio", 4, "kc")
        d = self.add("Duda", 0, "kd")                  # in line
        e = self.add("Edu", 0, "ke", watch=True)       # only watches
        app.guest_message(b, {"t": "room_seat", "play": False})
        self.assertEqual((b.player, b.watch), (0, True))
        self.assertEqual(d.player, 3)                  # Duda took P3
        self.assertIn({"t": "room_player", "player": 3}, d.ws.out)
        self.assertEqual(e.player, 0)
        people = {p["nick"]: p for p in a.ws.out[-1]["people"]}
        self.assertTrue(people["Bia"]["watch"])
        self.assertFalse(people["Duda"]["watch"])
        del app.clients[a.id]                          # Ana leaves
        app.input.release_client(a.id)
        app.broadcast_room()
        self.assertEqual(e.player, 0)                  # Edu still only watches
        self.assertEqual(b.player, 0)
        app.guest_message(e, {"t": "room_seat", "play": True})
        self.assertEqual(e.player, 2)
        self.assertEqual(c.player, 4)

    def test_alone_stop_then_play_again(self):
        app = self.app
        a = self.add("Ana", 2, "ka")
        app.guest_message(a, {"t": "room_seat", "play": False})
        self.assertEqual((a.player, a.watch), (0, True))
        app.guest_message(a, {"t": "room_seat", "play": True})
        self.assertEqual((a.player, a.watch), (2, False))
        # in a lobby too, back and forth
        app.set_lobby({"game": "Jogo", "system": "snes", "min": 2, "max": 2})
        for _ in range(2):
            app.guest_message(a, {"t": "room_seat", "play": False})
            self.assertEqual(a.player, 0)
            app.guest_message(a, {"t": "room_seat", "play": True})
            self.assertEqual(a.player, 2)
        row = [p for p in a.ws.out[-1]["people"] if p["nick"] == "Ana"][0]
        self.assertEqual((row["player"], row["watch"]), (2, False))

    def test_friend_console_asks_to_play_on_its_own(self):
        app = self.app
        a = self.add("Luan", 2, "ka")
        a.friend = "f2"
        app.set_lobby({"game": "Jogo", "system": "snes", "min": 2, "max": 2})
        app.guest_message(a, {"t": "room_own"})          # no sha: nothing to compare
        self.assertEqual(app.lobby_state()["asks"], [])
        app.set_lobby({"game": "Jogo", "system": "snes", "min": 2, "max": 2, "sha": "c" * 64})
        app.guest_message(a, {"t": "room_own"})
        asks = app.lobby_state()["asks"]
        self.assertEqual([(x["friend"], x["nick"]) for x in asks], [("f2", "Luan")])
        r = app.answer_own({"id": a.id, "ok": True})
        self.assertEqual((r["ok"], r["friend"]), (True, "f2"))
        self.assertIn({"t": "room_own_ok", "ok": True}, a.ws.out)
        self.assertEqual(app.lobby_state()["asks"], [])
        app.set_lobby({})
        self.assertEqual(app.lobby_end, "close")

    def test_guest_asks_the_host_to_invite_its_friend(self):
        app = self.app
        a = self.add("Luan", 2, "ka")
        app.guest_message(a, {"t": "room_call", "friend": "bia", "nick": "Bia"})   # no lobby: ignored
        a.friend = "f2"
        app.set_lobby({"game": "Jogo", "system": "snes", "min": 2, "max": 2})
        app.guest_message(a, {"t": "room_call", "friend": "bia", "nick": "Bia"})
        self.assertEqual(app.lobby_state()["calls"],
                         [{"via": "f2", "by": "Luan", "friend": "bia", "nick": "Bia"}])
        self.assertEqual(app.lobby_state()["calls"], [])      # taken once, by the host's console

    def test_lobby_or_guests_keep_the_room_open(self):
        app = self.app
        app.in_game = False
        self.assertFalse(app.room_busy())
        app.set_lobby({"game": "Jogo", "min": 2, "max": 2})
        self.assertTrue(app.room_busy())
        app.set_lobby({})
        self.assertFalse(app.room_busy())
        self.add("Ana", 2, "ka")
        self.assertTrue(app.room_busy())
        app.in_game = None
        self.assertIsNone(app.room_busy())

    def test_live_pages_get_no_frames_from_here(self):
        app = self.app

        class Pub:
            state, viewers, offered, keyed = "live", 0, [], 0

            def offer(self, ef):
                self.offered.append(ef.seq)

            def key_now(self):
                self.keyed += 1

            def info(self):
                return {"hub": "h", "watch": "w"}

            def start(self):
                pass
        app.live = Pub()
        app.guest_port = 1
        g1, g2 = self.add("Ana", 2, "ka"), self.add("Bia", 0, "kb", watch=True)
        for g in (g1, g2):
            g.streaming = True
        app.guest_message(g2, {"t": "live_on"})
        self.assertTrue(g2.live)
        self.assertEqual(app.live.keyed, 1)
        from screenbridge.app import EncodedFrame
        ef = EncodedFrame(7, [], 4, 4, 0.0)
        ef._msgs[-1] = b"x"
        app.publish(ef)
        self.assertEqual(app.live.viewers, 1)
        self.assertEqual(app.live.offered, [7])
        self.assertEqual(g2.ws.bin, [])                 # Bia: from Cloudflare
        self.assertEqual(len(g1.ws.bin), 1)             # Ana: from here, as before
        app.broadcast_room()
        self.assertEqual(g2.ws.out[-1]["live"], {"hub": "h", "watch": "w"})
        app.guest_message(g2, {"t": "live_off"})
        self.assertFalse(g2.live)
        self.assertTrue(g2.need_all)

    def test_players_take_the_picture_from_here(self):
        """Cloudflare never slows down for one page: a player's frames come over the
        WebSocket with acks, so they never queue up behind the pad."""
        app = self.app

        class Pub:
            state, viewers, offered, keyed = "live", 0, [], 0

            def offer(self, ef):
                self.offered.append(ef.seq)

            def key_now(self):
                self.keyed += 1

            def info(self):
                return {"hub": "h", "watch": "w"}

            def start(self):
                pass
        app.live = Pub()
        app.guest_port = 1
        ana, bia = self.add("Ana", 2, "ka"), self.add("Bia", 0, "kb", watch=True)
        for g in (ana, bia):
            g.streaming = True
        app.broadcast_room()
        self.assertNotIn("live", ana.ws.out[-1])         # a player is not told to use Cloudflare
        self.assertEqual(bia.ws.out[-1]["live"], {"hub": "h", "watch": "w"})
        app.guest_message(ana, {"t": "live_on"})         # an old page asks anyway: no
        self.assertFalse(ana.live)
        app.guest_message(bia, {"t": "live_on"})
        self.assertTrue(bia.live)
        # Bia takes a pad: back on the WebSocket at once, the next frame whole
        app.guest_message(bia, {"t": "room_seat", "play": True})
        self.assertTrue(bia.player)
        self.assertFalse(bia.live)
        self.assertTrue(bia.need_all)
        self.assertNotIn("live", bia.ws.out[-1])
        from screenbridge.app import EncodedFrame
        ef = EncodedFrame(8, [], 4, 4, 0.0)
        ef._msgs[-1] = b"x"
        app.publish(ef)
        self.assertEqual(app.live.viewers, 0)           # nobody on Cloudflare: nothing goes there
        self.assertEqual(len(bia.ws.bin), 1)
        # and back to watching: Cloudflare again
        app.guest_message(bia, {"t": "room_seat", "play": False})
        self.assertEqual(bia.ws.out[-1]["live"], {"hub": "h", "watch": "w"})


if __name__ == "__main__":
    unittest.main()
