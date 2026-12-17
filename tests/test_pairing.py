"""PIN to watch the console: the pairing file and the server's checks."""

import asyncio
import json
import os
import stat
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
sys.path.insert(0, os.path.dirname(__file__))

from screenbridge import pairing as pairing_mod  # noqa: E402
from screenbridge.app import App  # noqa: E402
from screenbridge.pairing import Pairing  # noqa: E402
from screenbridge.streaming.websocket import OP_BINARY  # noqa: E402
from test_server_e2e import ServerThread, ws_connect, next_json  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class PairingFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "pairing.json")
        self.clock = Clock()
        self.p = Pairing(self.path, clock=self.clock)

    def test_off_by_default_lets_everyone_in(self):
        self.assertFalse(self.p.enabled)
        self.assertTrue(self.p.allowed(None))
        self.assertEqual(self.p.pair("0000"), ("off", None))

    def test_turning_on_makes_a_pin_and_a_private_file(self):
        self.p.set_enabled(True)
        self.assertTrue(self.p.enabled)
        self.assertRegex(self.p.pin, r"^\d{4}$")
        self.assertFalse(self.p.allowed(None))
        self.assertFalse(self.p.allowed("made-up"))
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_right_pin_gives_a_key_that_is_remembered(self):
        self.p.set_enabled(True)
        res, key = self.p.pair(self.p.pin, "iPad")
        self.assertEqual(res, "ok")
        self.assertTrue(self.p.allowed(key))
        self.assertNotIn(key, open(self.path).read())  # only its hash is stored
        other = Pairing(self.path)  # the console menu / the server after a restart
        self.assertTrue(other.allowed(key))
        self.assertEqual(other.devices, 1)

    def test_wrong_pins_pause_then_pause_longer(self):
        self.p.set_enabled(True)
        wrong = "0000" if self.p.pin != "0000" else "1111"
        for left in (4, 3, 2, 1):
            self.assertEqual(self.p.pair(wrong), ("wrong", left))
        self.assertEqual(self.p.pair(wrong), ("wait", 30))
        self.assertEqual(self.p.pair(self.p.pin)[0], "wait")  # even the right PIN waits
        self.clock.t += 31
        self.assertEqual(self.p.pair(wrong), ("wait", 60))     # doubles
        self.clock.t += 61
        self.assertEqual(self.p.pair(self.p.pin)[0], "ok")
        self.assertEqual(self.p.pair(wrong), ("wrong", 4))     # counting starts over

    def test_new_pin_forgets_devices(self):
        self.p.set_enabled(True)
        _, key = self.p.pair(self.p.pin)
        old = self.p.pin
        for _ in range(20):  # a different PIN (1 in 10000 it repeats)
            self.p.change_pin()
            if self.p.pin != old:
                break
        self.assertNotEqual(self.p.pin, old)
        self.assertFalse(self.p.allowed(key))
        self.assertEqual(self.p.devices, 0)

    def test_off_and_on_again_keeps_pin_and_devices(self):
        self.p.set_enabled(True)
        pin = self.p.pin
        _, key = self.p.pair(pin)
        self.p.set_enabled(False)
        self.p.set_enabled(True)
        self.assertEqual(self.p.pin, pin)
        self.assertTrue(self.p.allowed(key))

    def test_damaged_file_means_off(self):
        with open(self.path, "w") as f:
            f.write("{not json")
        self.assertTrue(self.p.reload())
        self.assertFalse(self.p.enabled)
        with open(self.path, "w") as f:
            json.dump({"enabled": True, "pin": ""}, f)  # on without a PIN nobody could type
        self.p.reload()
        self.assertFalse(self.p.enabled)

    def test_device_list_has_a_limit(self):
        self.p.set_enabled(True)
        for i in range(pairing_mod.MAX_DEVICES + 5):
            self.p.add_device(f"d{i}")
        self.assertEqual(self.p.devices, pairing_mod.MAX_DEVICES)


class DeviceListTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "pairing.json")
        self.p = Pairing(self.path, clock=Clock())
        self.p.set_enabled(True)

    def test_wrong_pins_are_written_down_with_who_and_when(self):
        wrong = "0000" if self.p.pin != "0000" else "1111"
        t0 = time.time()
        self.p.pair(wrong, "Windows", "192.168.1.40")
        f = Pairing(self.path).failures  # what the console menu reads
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["name"], f[0]["ip"], f[0]["pause"]), ("Windows", "192.168.1.40", 0))
        self.assertGreaterEqual(f[0]["t"], int(t0) - 1)
        for _ in range(4):
            self.p.pair(wrong, "Windows", "192.168.1.40")
        self.assertEqual(self.p.failures[0]["pause"], 30)  # newest first, with the pause it caused
        n = len(self.p.failures)
        self.p.pair(wrong)  # during the pause: refused, not written (no flood)
        self.assertEqual(len(self.p.failures), n)
        self.p.clear_failures()
        self.assertEqual(Pairing(self.path).failures, [])

    def test_paired_devices_with_name_ip_and_last_seen(self):
        _, key = self.p.pair(self.p.pin, "iPad", "192.168.1.23")
        d = Pairing(self.path).device_list()
        self.assertEqual((d[0]["name"], d[0]["ip"]), ("iPad", "192.168.1.23"))
        self.assertEqual(self.p.name_of(key), "iPad")
        self.p.data["devices"][pairing_mod._hash(key)]["last"] -= 3600
        self.p.seen(key, "192.168.1.99")
        d = Pairing(self.path).device_list()[0]
        self.assertEqual(d["ip"], "192.168.1.99")
        self.assertGreater(d["last"], time.time() - 5)

    def test_console_menu_screen(self):
        from screenbridge.console_ui import __main__ as menu
        app = menu.MenuApp(mock.Mock(), demo=True)
        app.pairing = self.p
        app.st["viewers"] = [{"device": "iPad", "ip": "192.168.1.23", "since": int(time.time()) - 3600,
                              "watching": True, "pin": True}]
        self.p.pair("x", "Android", "192.168.1.77")
        lines = app.device_lines()
        texts = [l[1] for l in lines]
        self.assertIn("iPad · 192.168.1.23", texts)
        self.assertIn(("bad", "Android · 192.168.1.77"), [(l[0], l[1]) for l in lines])
        self.assertEqual(dict((k, v) for k, _, v in app.all_items())["devices"], "1 PIN errado")
        app.screen = "devices"
        app.act("ok")  # A on the connected iPad disconnects it
        self.assertFalse(any(v.get("device") == "iPad" for v in app.st["viewers"]))
        app.act("down")  # the "apagar tentativas" row
        app.act("ok")
        self.assertEqual(self.p.failures, [])
        canvas = menu.Canvas(menu.W, menu.H)
        app.draw(canvas)


class PinServerTest(unittest.TestCase):
    """Real server; connections are treated as coming from another device on the network."""

    @classmethod
    def setUpClass(cls):
        cls.patch = mock.patch.object(App, "is_local", staticmethod(lambda writer: False))
        cls.patch.start()
        cls.srv = ServerThread().__enter__()
        cls.path = os.path.join(tempfile.mkdtemp(), "pairing.json")
        cls.srv.app.pairing = Pairing(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.srv.__exit__()
        cls.patch.stop()

    def setUp(self):
        menu = Pairing(self.path)  # what the console menu does
        menu.set_enabled(True)
        menu.change_pin()
        self.pin = menu.pin
        self.srv.app.pairing.fails, self.srv.app.pairing.locked_until = 0, 0.0
        self.base = f"http://127.0.0.1:{self.srv.port}"

    def run_async(self, coro):
        return asyncio.new_event_loop().run_until_complete(coro)

    def get(self, path, key=None):
        req = urllib.request.Request(self.base + path, headers={"X-ScreenBridge-Key": key} if key else {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_without_pin_nothing_but_the_pin_question(self):
        async def run():
            _, ws = await ws_connect(self.srv.port)
            first = await next_json(ws, "pin")
            self.assertTrue(first["pin_required"])
            self.assertNotIn("urls", first)
            ws.send_text(json.dumps({"t": "start"}))
            ws.send_text(json.dumps({"t": "input", "kind": "pad", "button": "a", "down": True}))
            ws.send_text(json.dumps({"t": "ping", "id": 1}))
            got = []
            end = time.monotonic() + 1.0
            while time.monotonic() < end:
                try:
                    op, p = await asyncio.wait_for(ws.recv(), end - time.monotonic())
                except asyncio.TimeoutError:
                    break
                got.append("frame" if op == OP_BINARY else json.loads(p)["t"])
            self.assertEqual(got, ["pong"])  # no frames, no hello
            await ws.close()
        self.run_async(run())
        code, body = self.get("/api/config")
        self.assertEqual(code, 403)
        self.assertTrue(body["pin_required"])
        code, info = self.get("/api/info")
        self.assertEqual(info["t"], "pin")
        self.assertNotIn("visitors", info)

    def test_pin_once_then_the_key_lets_in(self):
        async def run():
            _, ws = await ws_connect(self.srv.port)
            await next_json(ws, "pin")
            ws.send_text(json.dumps({"t": "pair", "pin": "x" + self.pin}))
            err = await next_json(ws, "pin")
            self.assertEqual((err["error"], err["left"]), ("wrong", 4))
            ws.send_text(json.dumps({"t": "pair", "pin": self.pin, "device": "iPad"}))
            key = (await next_json(ws, "paired"))["key"]
            hello = await next_json(ws, "hello")
            self.assertTrue(hello["pin_required"])
            self.assertIn("room", hello)   # the hello right after pairing says if the Sala is on
            ws.send_text(json.dumps({"t": "start"}))
            op, _ = await asyncio.wait_for(ws.recv(), 5)
            while op != OP_BINARY:
                op, _ = await asyncio.wait_for(ws.recv(), 5)
            await ws.close()
            # next time: straight in with the key
            _, ws2 = await ws_connect(self.srv.port, "/ws?key=" + key)
            first = json.loads((await asyncio.wait_for(ws2.recv(), 5))[1])
            self.assertEqual(first["t"], "hello")
            await ws2.close()
            return key
        key = self.run_async(run())
        self.assertEqual(self.get("/api/config", key)[0], 200)
        self.assertEqual(self.get("/api/info", key)[1]["t"], "hello")
        viewers = self.srv.app.viewers()
        self.assertTrue(all("since" in v and "ip" in v for v in viewers))
        fails = self.srv.app.pairing.failures
        self.assertEqual(fails[0]["ip"], "127.0.0.1")

    def test_new_pin_on_the_console_closes_the_door(self):
        async def run():
            _, ws = await ws_connect(self.srv.port)
            await next_json(ws, "pin")
            ws.send_text(json.dumps({"t": "pair", "pin": self.pin}))
            await next_json(ws, "hello")
            ws.send_text(json.dumps({"t": "start"}))
            await asyncio.sleep(0.2)
            Pairing(self.path).change_pin()  # in the console menu
            m = await next_json(ws, "pin")  # within a couple of seconds
            self.assertTrue(m["pin_required"])
            self.assertFalse(any(c.streaming for c in self.srv.app.clients.values()))
            await ws.close()
        self.run_async(run())

    def test_turning_on_from_a_paired_device_keeps_it_in(self):
        Pairing(self.path).set_enabled(False)
        code, body = self.get("/api/pairing")
        self.assertEqual((code, body["enabled"]), (200, False))
        req = urllib.request.Request(self.base + "/api/pairing", data=json.dumps({"enabled": True}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            body = json.loads(r.read())
        self.assertTrue(body["enabled"])
        self.assertEqual(self.get("/api/config", body["key"])[0], 200)
        self.assertEqual(self.get("/api/config")[0], 403)
        self.assertNotIn("pin", body)  # the PIN itself shows only on the console


if __name__ == "__main__":
    unittest.main()
