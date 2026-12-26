"""Friends' consoles go to Pocket Native's wireless_peers; addresses typed by hand stay."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import pnpeers  # noqa: E402


class PeersTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.dir = Path(self.d.name)
        self.fr = self.dir / "friends.json"
        self.st = self.dir / "settings.toml"

    def tearDown(self):
        self.d.cleanup()

    def friends(self, *hosts):
        self.fr.write_text(json.dumps({"friends": {str(i): {"nick": "x", "host": h} for i, h in enumerate(hosts)}}))

    def test_manual_kept_friends_added_and_removed(self):
        self.st.write_text('local_wireless = true\nwireless_peers = ["192.168.138.50"]\n\n[mapping]\n')
        self.friends("100.64.0.7", "cloud:abc", "192.168.138.50")
        self.assertEqual(pnpeers.update(self.st, self.fr), ["192.168.138.50", "100.64.0.7"])
        self.assertIn('wireless_peers = ["192.168.138.50", "100.64.0.7"]', self.st.read_text())
        self.friends()        # friend removed: their console leaves the list, the typed one stays
        self.assertEqual(pnpeers.update(self.st, self.fr), ["192.168.138.50"])

    def test_no_file(self):
        self.friends("100.64.0.9")
        self.assertEqual(pnpeers.update(self.st, self.fr), ["100.64.0.9"])
        self.assertLess(self.st.read_text().index("wireless_peers"), 100)

    def test_cloud_friends_get_stand_ins(self):
        self.fr.write_text(json.dumps({"friends": {
            "bbb": {"nick": "Luan", "host": "", "cloud": True},
            "aaa": {"nick": "Bia", "host": "", "cloud": True},
            "ccc": {"nick": "Teo", "host": "100.64.0.7", "cloud": True}}}))
        self.assertEqual(pnpeers.cloud_only(self.fr), [("aaa", "127.0.0.11"), ("bbb", "127.0.0.12")])
        self.assertEqual(pnpeers.update(self.st, self.fr), ["100.64.0.7", "127.0.0.11", "127.0.0.12"])


class RelayTest(unittest.TestCase):
    def test_pack_round_trip(self):
        from screenbridge import pnrelay
        data = bytes(range(256)) * 3
        self.assertEqual(pnrelay.unpack(pnrelay.pack(data)), data)
        self.assertEqual(pnrelay.unpack('{"t":"peer","here":true}')["t"], "peer")
        self.assertIsNone(pnrelay.unpack("nope"))
        self.assertLess(len(pnrelay.pack(b"x" * 3000)), 4096)   # the hub's message limit

    def test_two_consoles_through_a_fake_hub(self):
        """A packet sent to the stand-in port arrives at the other side's Pocket Native port."""
        import socket
        import threading
        from screenbridge import pnrelay

        class Pipe:   # one end of the hub session socket
            def __init__(self):
                self.q, self.other, self.closed = [], None, False
                self.cv = threading.Condition()

            def send_text(self, t):
                with self.other.cv:
                    self.other.q.append(t)
                    self.other.cv.notify()

            def recv_text(self):
                with self.cv:
                    while not self.q and not self.closed:
                        self.cv.wait(0.2)
                    return self.q.pop(0) if self.q else None

            def close(self):
                self.closed = True

        a, b = Pipe(), Pipe()
        a.other, b.other = b, a
        game_b = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)   # stands for Pocket Native on B
        game_b.bind(("127.0.0.1", 0))
        game_b.settimeout(3)
        old = pnrelay.PN_PORT
        pnrelay.PN_PORT = game_b.getsockname()[1]
        try:
            la = pnrelay.Link(None, "b", "127.0.0.12", 0)
            lb = pnrelay.Link(None, "a", "127.0.0.11", 0)
            la.ws, lb.ws = a, b
            for lk in (la, lb):
                threading.Thread(target=lk.udp_to_hub, daemon=True).start()
                threading.Thread(target=lk.hub_to_udp, daemon=True).start()
            out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            out.sendto(b"beacon", la.udp.getsockname())
            self.assertEqual(game_b.recvfrom(100)[0], b"beacon")
            la.close()
            lb.close()
        finally:
            pnrelay.PN_PORT = old
            game_b.close()


if __name__ == "__main__":
    unittest.main()
