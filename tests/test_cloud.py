"""Friends through the hub (server/screenbridge/cloud.py) against the real hub code:
cloud/friends-worker run by Node on this computer (dev/local.mjs), or a hub given in
SB_HUB_URL (for example `wrangler dev`). Skipped where there is no Node (the console)."""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge.cloud import Cloud, CloudError, relay_to_local  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "cloud", "friends-worker")
NODE = shutil.which("node")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@unittest.skipUnless(os.environ.get("SB_HUB_URL") or NODE, "precisa de Node (ou SB_HUB_URL)")
class TestCloud(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc = None
        cls.url = os.environ.get("SB_HUB_URL", "")
        if not cls.url:
            port = free_port()
            cls.proc = subprocess.Popen([NODE, "--experimental-sqlite", "dev/local.mjs", str(port)], cwd=ROOT,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            cls.proc.stdout.readline()   # "hub local em ..."
            cls.url = f"http://127.0.0.1:{port}"

    @classmethod
    def tearDownClass(cls):
        if cls.proc:
            cls.proc.terminate()
            cls.proc.wait(5)

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.dir.cleanup()

    def console(self, name):
        return Cloud(self.url, os.path.join(self.dir.name, name + ".json"), nick=name)

    def befriend(self, a, b):
        a.request(b.me()["code"])
        b.answer(a.me()["id"], True)

    def test_token_kept_private_and_reused(self):
        a = self.console("Mariana")
        me = a.me()
        self.assertEqual(a.me(), me)                        # registered once
        if os.name == "posix":
            self.assertEqual(os.stat(a.path).st_mode & 0o077, 0)
        st = a.state()
        self.assertEqual(st["me"]["nick"], "Mariana")
        self.assertNotIn(me["token"], json.dumps(st))

    def test_register_keeps_the_consoles_own_code_and_nick(self):
        """0.2.41: a console that had only Tailscale registers with its local code and nickname."""
        a = Cloud(self.url, os.path.join(self.dir.name, "a.json"), nick="Lia", code="LEA234")
        me = a.me()
        self.assertEqual(me["code"], "LEA234")
        self.assertEqual(a.state()["me"]["nick"], "Lia")
        b = Cloud(self.url, os.path.join(self.dir.name, "b.json"), nick="Teo", code="LEA234")
        self.assertNotEqual(b.me()["code"], "LEA234")   # taken: a new one
        bad = Cloud(self.url, os.path.join(self.dir.name, "c.json"), nick="Rui", code="??")
        self.assertRegex(bad.me()["code"], r"^[A-Z2-9]{6}$")

    def test_friends_by_code_and_presence(self):
        a, b = self.console("Mariana"), self.console("Lucas")
        with self.assertRaises(CloudError) as e:
            a.request("ZZZZZZ")
        self.assertEqual(e.exception.status, 404)
        self.assertTrue(a.request(b.me()["code"])["pending"])
        self.assertEqual([x["nick"] for x in b.state()["incoming"]], ["Mariana"])
        b.answer(a.me()["id"], True)
        # what presence.py sends (0.2.27+): {name, system}; the hub answers {name, system, players}
        b.heartbeat({"name": "Mario Kart", "system": "n64"})
        f = a.state()["friends"]
        self.assertEqual([(x["nick"], x["online"], x["game"]) for x in f],
                         [("Lucas", True, {"name": "Mario Kart", "system": "n64", "players": 0})])

    def test_playing_through_presence_then_cleared(self):
        """'Mostrar o que estou jogando' end to end: Presence (the console's server) -> hub -> friend."""
        from screenbridge.presence import Presence
        a, b = self.console("Mariana"), self.console("Lucas")
        self.befriend(a, b)

        class Store:  # friends.json of b, with "Mostrar o que estou jogando" on
            show = True

            def reload(self):
                return {"me": {"show_game": self.show}}

        store, game = Store(), {"name": "Contra", "system": "nes"}
        p = Presence(store, lambda: b, probe=lambda: game)

        def seen():
            return [(x["online"], x["game"]) for x in a.state()["friends"]]

        p.tick()
        self.assertEqual(seen(), [(True, {"name": "Contra", "system": "nes", "players": 0})])
        game = None            # the game ended
        p.tick()
        self.assertEqual(seen(), [(True, "")])
        store.show, game = False, {"name": "Contra", "system": "nes"}
        p.tick()               # off: the hub never hears the game
        self.assertEqual(seen(), [(True, "")])
        b.heartbeat("Contra")  # a bare name (before 0.2.27) is not a game
        self.assertEqual(seen(), [(True, "")])

    def test_invite_then_buttons_through_the_hub(self):
        a, b = self.console("Host"), self.console("Guest")
        self.befriend(a, b)
        inv = a.invite(b.me()["id"])["invite"]
        call = b.state()["calls"][0]
        self.assertEqual((call["nick"], call["invite"]), ("Host", inv))
        session = b.invite_answer(inv, True)["session"]
        self.assertEqual(a.wait(lambda: a.invite_status(inv).get("session"), every=0.1, limit=3), session)

        class Local:  # this console's own server (/ws?play=KEY), as the relay sees it
            def __init__(self):
                self.got, self.closed, self.done = [], False, threading.Event()

            def send_text(self, t):
                self.got.append(json.loads(t))

            def drain_forever(self):
                self.done.wait(10)

            def close(self):
                self.closed = True
                self.done.set()

        local, peers = Local(), []
        host_ws = a.socket(session)
        th = threading.Thread(target=relay_to_local, args=(host_ws, local, lambda h, n: peers.append((h, n))))
        th.start()
        guest_ws = b.socket(session)
        guest_ws.send_text(json.dumps({"t": "input", "kind": "pad", "button": "a", "action": "down"}))
        guest_ws.send_text(json.dumps({"t": "settings", "evil": True}))   # never reaches the game
        guest_ws.send_text(json.dumps({"t": "input", "kind": "pad", "button": "a", "action": "up"}))
        end = time.time() + 5
        while len(local.got) < 2 and time.time() < end:
            time.sleep(0.05)
        self.assertEqual([m["action"] for m in local.got], ["down", "up"])
        self.assertIn((True, "Guest"), peers)
        guest_ws.close()
        th.join(5)
        self.assertFalse(th.is_alive())
        self.assertTrue(local.closed)
        with self.assertRaises(OSError):
            self.console("Other").socket(session)          # only the two consoles of the session

    def test_quick_match_code_without_friendship(self):
        a, b = self.console("Host"), self.console("Guest")
        code = a.match_new()["code"]
        self.assertFalse(a.match_status(code)["joined"])
        j = b.match_join(code)
        self.assertEqual(j["nick"], "Host")
        st = a.match_status(code)
        self.assertEqual((st["joined"], st["session"], st["nick"]), (True, j["session"], "Guest"))
        self.assertEqual(a.state()["friends"], [])
        with self.assertRaises(CloudError):
            self.console("Late").match_join(code)          # used once

    def test_no_hub_configured(self):
        c = Cloud("", os.path.join(self.dir.name, "x.json"))
        self.assertFalse(c.enabled)
        with self.assertRaises(CloudError):
            c.state()


if __name__ == "__main__":
    unittest.main()
