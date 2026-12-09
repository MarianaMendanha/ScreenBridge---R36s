"""PC app bridge (iPad through the PC) and the console's list of devices that reached it."""

import os
import socket
import sys
import threading
import time
import types
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "client", "desktop"))
sys.path.insert(0, os.path.join(ROOT, "server"))

import screenbridge_desktop as desk  # noqa: E402


class TestBridge(unittest.TestCase):
    def test_relays_both_ways(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)

        def echo():
            c, _ = srv.accept()
            data = c.recv(100)
            c.sendall(b"console:" + data)
            c.close()
        threading.Thread(target=echo, daemon=True).start()
        br = desk.Bridge()
        port = br.start(f"127.0.0.1:{srv.getsockname()[1]}", port=47870)
        try:
            self.assertTrue(br.status()["on"])
            c = socket.create_connection(("127.0.0.1", port), timeout=3)
            c.sendall(b"GET / HTTP/1.1\r\n\r\n")
            got = b""
            while True:
                d = c.recv(100)
                if not d:
                    break
                got += d
            self.assertEqual(got, b"console:GET / HTTP/1.1\r\n\r\n")
        finally:
            br.stop()
        self.assertFalse(br.status()["on"])


class TestVisitors(unittest.TestCase):
    def test_records_devices_not_the_console_itself(self):
        from screenbridge.app import App
        import collections
        app = App.__new__(App)
        app.visitors = collections.OrderedDict()
        w = lambda ip: types.SimpleNamespace(get_extra_info=lambda k: (ip, 5000))  # noqa: E731
        app.saw_visitor(w("127.0.0.1"), "http", "x")
        app.saw_visitor(w("192.168.1.23"), "https")
        app.saw_visitor(w("192.168.1.23"), "http", "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X)")
        app.saw_visitor(w("192.168.1.23"), "ws")
        v = app.visitors_list()
        self.assertEqual(len(v), 1)
        self.assertEqual((v[0]["ip"], v[0]["kind"], v[0]["device"]), ("192.168.1.23", "ws", "iPad"))
        for i in range(12):
            app.saw_visitor(w(f"10.0.0.{i}"), "http")
        self.assertEqual(len(app.visitors_list()), 8)
        self.assertEqual(app.visitors_list()[0]["ip"], "10.0.0.11")


if __name__ == "__main__":
    unittest.main()
