"""A "no" to a hub invite must reach the hub even if the connection drops for a moment,
or the friend's lobby keeps the seat as "convidado" until the invite expires."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge.cloud import CloudError  # noqa: E402
from screenbridge.console_ui import __main__ as menu  # noqa: E402
from screenbridge.console_ui.__main__ import decline_invite  # noqa: E402


class FakeCloud:
    def __init__(self, errors):
        self.errors = list(errors)
        self.calls = []

    def invite_answer(self, invite, accept):
        self.calls.append((invite, accept))
        if self.errors:
            raise self.errors.pop(0)
        return {"ok": True}


class DeclineTest(unittest.TestCase):
    def test_retries_until_the_hub_hears_it(self):
        cl = FakeCloud([CloudError(0, "sem conexão"), OSError("timed out")])
        waits = []
        self.assertTrue(decline_invite(cl, "inv1", sleep=waits.append))
        self.assertEqual(cl.calls, [("inv1", False)] * 3)
        self.assertEqual(waits, [2.0, 4.0])

    def test_stops_when_the_invite_is_over(self):
        cl = FakeCloud([CloudError(404, "convite não encontrado")])
        self.assertFalse(decline_invite(cl, "inv2", sleep=lambda s: None))
        self.assertEqual(len(cl.calls), 1)

    def test_gives_up_after_a_few_tries(self):
        cl = FakeCloud([CloudError(0, "x")] * 10)
        self.assertFalse(decline_invite(cl, "inv3", tries=3, sleep=lambda s: None))
        self.assertEqual(len(cl.calls), 3)


class Store:
    def __init__(self, calls):
        self.data = {"calls": calls, "friends": {"f1": {"nick": "Mari", "host": ""}}}
        self.me = {"id": "me"}

    def drop_call(self, fid):
        self.data["calls"].pop(fid, None)


class Stub:
    def __init__(self, calls):
        self.store = Store(calls)
        self.joined = []
        self.notes = []

    def friends_store(self):
        return self.store

    def join_cloud_call(self, fid):
        self.joined.append(("cloud", fid))

    def join_call(self, fid):
        self.joined.append(("lan", fid))

    def notify(self, msg, color=None):
        self.notes.append(msg)


class BannerTest(unittest.TestCase):
    """A on the banner of a hub invite joins through the hub, not the cable/LAN path
    (a hub friend has no LAN address)."""

    def test_hub_invite_goes_through_the_hub(self):
        cls = next(v for v in vars(menu).values() if isinstance(v, type) and hasattr(v, "accept_call"))
        st = Stub({"f1": {"nick": "Mari", "cloud": True, "invite": "inv9", "link": False}})
        cls.accept_call(st, "f1")
        self.assertEqual(st.joined, [("cloud", "f1")])

    def test_lan_invite_keeps_the_lan_path(self):
        cls = next(v for v in vars(menu).values() if isinstance(v, type) and hasattr(v, "accept_call"))
        st = Stub({"f1": {"nick": "Mari", "invite": "", "link": False}})
        cls.accept_call(st, "f1")
        self.assertEqual(st.joined, [("lan", "f1")])


class HubCallTTLTest(unittest.TestCase):
    """A lobby invite through the hub waits 10 min; the console kept it only 2 min."""

    def test_hub_call_outlives_the_cable_call(self):
        import tempfile
        from pathlib import Path
        from screenbridge.friends import Friends
        now = [10_000.0]
        with tempfile.TemporaryDirectory() as tmp:
            fr = Friends(Path(tmp) / "friends.json", clock=lambda: now[0])
            with fr.edit() as d:
                d["calls"]["hub"] = {"nick": "Mari", "t": now[0], "cloud": True, "invite": "i1"}
                d["calls"]["lan"] = {"nick": "Ana", "t": now[0], "host": "x"}
            now[0] += 300
            calls = fr.reload()["calls"]
            self.assertIn("hub", calls)
            self.assertNotIn("lan", calls)
            now[0] += 400
            self.assertNotIn("hub", fr.reload()["calls"])


class HubRelayProcessTest(unittest.TestCase):
    """The hub relay must outlive the menu, which exec()s into the game."""

    def test_spawns_a_detached_process(self):
        from unittest import mock
        with mock.patch("subprocess.Popen") as popen:
            menu.spawn_hub_relay("sess", "key", 8090)
        args, kw = popen.call_args
        self.assertEqual(args[0][1:], ["-m", "screenbridge.hubrelay", "sess", "key", "8090"])
        self.assertTrue(kw["start_new_session"])
        self.assertTrue(kw["env"]["PYTHONPATH"].endswith("server"))

    def test_hubrelay_usage(self):
        from screenbridge import hubrelay
        self.assertEqual(hubrelay.main(["only-one"]), 2)

    def test_relay_is_not_a_game_to_close(self):
        from screenbridge import library
        raw = b"/usr/bin/python3\x00-m\x00screenbridge.hubrelay\x00s\x00k\x008090\x00"
        self.assertIsNone(library.game_kind(raw))


if __name__ == "__main__":
    unittest.main()
