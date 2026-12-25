"""Friends between two consoles (friends.py), without a network: one console's `post`
is wired straight to the other console's route handler."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import friends as fr  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


class TestFriends(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.a = fr.Friends(os.path.join(self.dir.name, "a.json"), clock=self.clock)
        self.b = fr.Friends(os.path.join(self.dir.name, "b.json"), clock=self.clock)
        self.hosts = {"100.64.0.1": self.a, "100.64.0.2": self.b, "100.64.0.3": None}

    def tearDown(self):
        self.dir.cleanup()

    def send(self, host, path, body, port=fr.PORT, timeout=3.0):
        target = self.hosts.get(host)
        if target is None:
            return 0, {}
        caller = "100.64.0.1" if target is self.b else "100.64.0.2"
        return target.handle(path, body, ip=caller)

    def peers(self, b_online=True):
        return [{"host": "100.64.0.2", "name": "r36s-b", "online": b_online},
                {"host": "100.64.0.3", "name": "notebook", "online": True}]

    def test_code_alphabet_and_file(self):
        for _ in range(200):
            c = fr.new_code()
            self.assertEqual(len(c), 6)
            self.assertFalse(set(c) & set("IO01"))
        self.assertEqual(fr.clean_code("ab-c 2d"), "")  # 5 characters
        self.assertEqual(fr.clean_code("abc2d3"), "ABC2D3")
        self.assertEqual(fr.clean_code("ABCD10"), "")      # 1 and 0 never appear
        if os.name == "posix":
            self.assertEqual(os.stat(self.a.path).st_mode & 0o777, 0o600)
        old = self.a.me["code"]
        self.assertNotEqual(self.a.regenerate_code(), old)
        self.assertTrue(self.a.me["nick"])  # starts as the hostname

    def test_add_both_screens_confirm(self):
        # A types B's code: only the peer whose ScreenBridge confirms it is found
        found = fr.find_by_code(self.b.me["code"].lower(), self.peers(), send=self.send)
        self.assertEqual(found["id"], self.b.me["id"])
        self.assertIsNone(fr.find_by_code("ZZZZZZ", self.peers(), send=self.send))
        # A confirms on its screen -> request; B's screen asks
        self.a.asked(found["id"], found["nick"], found["host"])
        st, r = self.send("100.64.0.2", "/friends/request",
                          {"code": self.b.me["code"], "id": self.a.me["id"], "nick": "Mari", "host": "100.64.0.1"})
        self.assertEqual((st, r.get("pending")), (200, True))
        self.assertIn(self.a.me["id"], self.b.reload()["incoming"])
        # B accepts -> both saved
        req = self.b.accept_incoming(self.a.me["id"])
        st, _ = self.send(req["host"], "/friends/answer", {"id": self.b.me["id"], "nick": self.b.me["nick"], "ok": True})
        self.assertEqual(st, 200)
        self.assertIn(self.b.me["id"], self.a.reload()["friends"])
        self.assertIn(self.a.me["id"], self.b.reload()["friends"])
        # a second answer is not accepted (no request in flight)
        self.assertEqual(self.send("100.64.0.1", "/friends/answer", {"id": self.b.me["id"], "ok": True})[0], 403)

    def test_refused_and_stale_requests(self):
        self.a.asked(self.b.me["id"], "b", "100.64.0.2")
        self.send("100.64.0.2", "/friends/request",
                  {"code": self.b.me["code"], "id": self.a.me["id"], "nick": "Mari", "host": "100.64.0.1"})
        self.b.refuse_incoming(self.a.me["id"])
        self.send("100.64.0.1", "/friends/answer", {"id": self.b.me["id"], "ok": False})
        self.assertEqual(self.a.reload()["friends"], {})
        self.assertEqual(self.b.reload()["friends"], {})
        self.a.asked(self.b.me["id"], "b", "100.64.0.2")
        self.clock.t += fr.REQUEST_TTL + 1
        self.assertEqual(self.send("100.64.0.1", "/friends/answer", {"id": self.b.me["id"], "ok": True})[0], 403)

    def befriend(self):
        self.a.asked(self.b.me["id"], "b", "100.64.0.2")
        self.send("100.64.0.2", "/friends/request",
                  {"code": self.b.me["code"], "id": self.a.me["id"], "nick": "Mari", "host": "100.64.0.1"})
        self.b.accept_incoming(self.a.me["id"])
        self.send("100.64.0.1", "/friends/answer", {"id": self.b.me["id"], "nick": "Bia", "ok": True})

    def test_routes_need_the_code_or_a_friend(self):
        for path in ("/friends/ping", "/friends/call", "/friends/hangup"):
            self.assertEqual(self.b.handle(path, {"id": self.a.me["id"]})[0], 403)
        st, r = self.b.handle("/friends/probe", {"code": "ZZZZZZ"})
        self.assertEqual(st, 403)
        self.befriend()
        st, r = self.b.handle("/friends/ping", {"id": self.a.me["id"]})
        self.assertEqual(st, 200)
        self.assertNotIn("code", r)  # ping never gives the code away
        self.assertNotIn(self.b.me["code"], str(r))

    def test_wrong_codes_pause(self):
        for _ in range(fr.PROBES_PER_MIN):
            self.b.handle("/friends/probe", {"code": "ZZZZZZ"})
        self.assertEqual(self.b.handle("/friends/probe", {"code": self.b.me["code"]})[0], 429)
        self.clock.t += 61
        self.assertEqual(self.b.handle("/friends/probe", {"code": self.b.me["code"]})[0], 200)

    def test_presence(self):
        self.befriend()
        f = self.a.reload()["friends"][self.b.me["id"]]
        me = self.a.me["id"]
        self.assertEqual(fr.presence(f, me, self.peers(), send=self.send), "online")
        self.assertEqual(fr.presence(f, me, self.peers(b_online=False), send=self.send), "away")
        self.hosts["100.64.0.2"] = None  # Tailscale online, ScreenBridge not answering
        self.assertEqual(fr.presence(f, me, self.peers(), send=self.send), "off")

    def test_call_and_play_key(self):
        self.befriend()
        key = self.a.make_key(self.b.me["id"])
        st, _ = self.send("100.64.0.2", "/friends/call", {"id": self.a.me["id"], "key": key, "port": 8090})
        self.assertEqual(st, 200)
        call = self.b.reload()["calls"][self.a.me["id"]]
        self.assertEqual((call["nick"], call["key"]), ("Mari", key))
        who = self.a.use_key(key)
        self.assertEqual(who["id"], self.b.me["id"])
        self.assertIsNone(self.a.use_key("not-a-key"))
        for _ in range(fr.KEY_USES - 1):
            self.assertIsNotNone(self.a.use_key(key))
        self.assertIsNone(self.a.use_key(key))  # used up
        key2 = self.a.make_key(self.b.me["id"])
        self.a.remove(self.b.me["id"])
        self.assertIsNone(self.a.use_key(key2))  # no longer a friend
        self.clock.t += fr.CALL_TTL + 1
        self.assertEqual(self.b.reload()["calls"], {})

    def test_the_invited_friend_answers(self):
        self.befriend()
        st, _ = self.send("100.64.0.1", "/friends/hangup", {"id": self.b.me["id"]})
        self.assertEqual(st, 200)
        r = self.a.reload()["replies"][self.b.me["id"]]
        self.assertFalse(r["ok"])
        self.send("100.64.0.1", "/friends/reply", {"id": self.b.me["id"], "ok": True})
        self.assertTrue(self.a.reload()["replies"][self.b.me["id"]]["ok"])
        st, _ = self.send("100.64.0.1", "/friends/reply", {"id": "stranger0000000", "ok": True})
        self.assertEqual(st, 403)

    def test_peers_from_status(self):
        st = {"Peer": {"k1": {"TailscaleIPs": ["100.64.0.9", "fd7a::9"], "HostName": "r36s", "Online": True},
                       "k2": {"TailscaleIPs": [], "HostName": "x"}}}
        self.assertEqual(fr.peers(st), [{"host": "100.64.0.9", "name": "r36s", "online": True}])

    def test_cable_link_compares_only_the_rom_hash(self):
        d = tempfile.mkdtemp()
        mine = os.path.join(d, "pokemon.gba")
        other = os.path.join(d, "pokemon-hack.gba")
        with open(mine, "wb") as fh:
            fh.write(b"ROM-A" * 1000)
        with open(other, "wb") as fh:
            fh.write(b"ROM-B" * 1000)
        info = fr.link_game({"name": "Pokemon", "system": "gba", "path": mine})
        self.assertEqual(len(info["sha256"]), 64)
        self.assertNotIn("path", info)          # where the ROM is never leaves the console
        here = [{"name": "Pokemon", "system": "gba", "path": mine}]
        self.assertEqual(fr.same_rom(info, here)[0], "same")
        self.assertEqual(fr.same_rom(info, [{"name": "Pokemon", "system": "gba", "path": other}])[0], "different")
        self.assertEqual(fr.same_rom(info, [{"name": "Zelda", "system": "gba", "path": other}])[0], "missing")
        self.assertEqual(fr.LINK_TEXT["different"], "outra versão: vê a tela")

    def test_cable_link_names_the_file_and_its_region_never_the_folder(self):
        d = tempfile.mkdtemp()
        rom = os.path.join(d, "Pokemon - Crystal Version (USA, Europe) (Rev 1) [!].gbc")
        with open(rom, "wb") as fh:
            fh.write(b"x" * 10)
        info = fr.link_game({"name": "Pokemon Crystal", "system": "gbc", "path": rom})
        self.assertEqual(info["file"], "Pokemon - Crystal Version (USA, Europe) (Rev 1) [!].gbc")
        self.assertEqual(info["tags"], "USA, Europe · Rev 1 · [!]")
        self.assertNotIn(d, repr(info))
        self.assertEqual(fr.rom_tags("Zelda.gba"), "")


if __name__ == "__main__":
    unittest.main()
