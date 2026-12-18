"""Online room: invites, room PIN, guests limited to their own pad, Tailscale Funnel."""

import asyncio
import json
import os
import socket
import sys
import tempfile
import time
import types
import unittest
import urllib.error
import urllib.request

try:
    import resource  # noqa: F401
except ModuleNotFoundError:  # Windows: the console metrics module imports it
    resource = types.ModuleType("resource")
    resource.RUSAGE_SELF = 0
    resource.getrusage = lambda *_a, **_k: types.SimpleNamespace(ru_maxrss=0, ru_utime=0.0, ru_stime=0.0)
    sys.modules["resource"] = resource
try:
    import fcntl  # noqa: F401
except ModuleNotFoundError:
    fcntl = types.ModuleType("fcntl")
    fcntl.ioctl = lambda *_a, **_k: b""
    fcntl.flock = lambda *_a, **_k: None
    fcntl.LOCK_EX = fcntl.LOCK_UN = fcntl.LOCK_SH = 0
    sys.modules["fcntl"] = fcntl

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
sys.path.insert(0, os.path.dirname(__file__))

from screenbridge import room as room_mod  # noqa: E402
from screenbridge.room import Funnel, Room, clean_avatar, clean_nick, game_running  # noqa: E402
from screenbridge.streaming.websocket import OP_BINARY  # noqa: E402
from test_server_e2e import ServerThread, free_port, ws_connect  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class TestAutoOff(unittest.TestCase):
    """The room closes by itself a while after the host left the game."""

    def test_counts_only_while_open_and_no_game(self):
        clock = Clock()
        a = room_mod.AutoOff(clock=clock)
        self.assertEqual(a.update(5, True, True), "")        # playing: nothing
        self.assertEqual(a.update(5, True, False), "start")  # left the game
        self.assertEqual(a.left(), 300)
        clock.t += 120
        self.assertEqual(a.update(5, True, False), "")
        self.assertEqual(a.update(5, True, True), "cancel")  # another game opened in time
        self.assertIsNone(a.left())
        self.assertEqual(a.update(5, True, False), "start")
        clock.t += 300
        self.assertEqual(a.update(5, True, False), "close")
        self.assertIsNone(a.left())

    def test_never_closes_when_off_unknown_or_already_closed(self):
        a = room_mod.AutoOff(clock=Clock())
        self.assertEqual(a.update(0, True, False), "")      # "Nunca"
        self.assertEqual(a.update(5, True, None), "")       # cannot tell if a game runs
        self.assertEqual(a.update(5, False, False), "")     # room already closed
        self.assertEqual(a.update(5, True, False), "start")
        self.assertEqual(a.update(5, False, False), "cancel")  # closed by hand

    def test_new_time_counts_again(self):
        clock = Clock()
        a = room_mod.AutoOff(clock=clock)
        a.update(15, True, False)
        clock.t += 100
        self.assertEqual(a.update(1, True, False), "start")
        self.assertEqual(a.left(), 60)

    def test_choice_is_kept_in_the_room_file(self):
        with tempfile.TemporaryDirectory() as d:
            r = Room(os.path.join(d, "room.json"))
            self.assertEqual(r.auto_off, 5)
            self.assertEqual(r.set_auto_off(15), 15)
            self.assertEqual(Room(os.path.join(d, "room.json")).auto_off, 15)
            self.assertEqual(r.set_auto_off(7), 5)   # only 0/1/5/15


class TestAutoOffServer(unittest.TestCase):
    def test_closing_turns_funnel_off_changes_pin_and_tells_guests(self):
        from screenbridge.app import App
        with tempfile.TemporaryDirectory() as d:
            room_file = os.path.join(d, "close.json")
            sent, dropped, calls = [], [], []
            guest = types.SimpleNamespace(ws=types.SimpleNamespace(send_text=sent.append), guest=True)
            clock = Clock()
            fake = types.SimpleNamespace(
                room=Room(os.path.join(d, "room.json")), auto_off=room_mod.AutoOff(clock=clock),
                funnel_state={"on": True}, in_game=False, room_closed_at=0.0, loop=None, clients={},
                cfg=types.SimpleNamespace(getint=lambda *a: 3),
                funnel=types.SimpleNamespace(set=lambda on: calls.append(on) or {"on": on}),
                guests=lambda: list(people), drop=lambda o, why: dropped.append(why), lobby=None,
                broadcast_room=lambda: None, in_executor=lambda fn, done: done(fn()))
            people = [guest]
            for name in ("room_auto_off", "close_room", "write_close_file", "room_busy"):
                setattr(fake, name, getattr(App, name).__get__(fake))
            pin = fake.room.pin
            old = room_mod.AUTO_OFF_FILE
            room_mod.AUTO_OFF_FILE = room_file
            try:
                fake.room_auto_off()                         # a guest is here: no count
                clock.t += 301
                fake.room_auto_off()
                self.assertEqual(calls, [])
                fake.lobby = {"game": "Jogo"}               # the console's lobby: no count either
                people.clear()
                fake.room_auto_off()
                clock.t += 301
                fake.room_auto_off()
                self.assertEqual(calls, [])
                fake.lobby = None
                fake.room_auto_off()                         # nobody, no game, no lobby: 5 min
                with open(room_file) as f:
                    self.assertIsNotNone(json.load(f)["close_at"])
                clock.t += 301
                fake.room_auto_off()
            finally:
                room_mod.AUTO_OFF_FILE = old
            self.assertEqual(calls, [False])                 # Funnel off
            self.assertNotEqual(fake.room.pin, pin)          # new PIN: old links stop working
            self.assertEqual(sent, [])                       # nobody was in the room
            self.assertEqual(dropped, [])


class TestFriendSlots(unittest.TestCase):
    def test_friends_take_the_next_free_player_and_never_a_held_one(self):
        from screenbridge.app import App
        g2 = types.SimpleNamespace(player=2)
        fake = types.SimpleNamespace(input=types.SimpleNamespace(max_players=4, claimed=lambda: {3: {"page"}}),
                                     guests=lambda but=None: [g2])
        free = App.free_players.__get__(fake)
        self.assertEqual(free(), [4])            # P2 a guest, P3 held by a page
        g4 = types.SimpleNamespace(player=4)
        fake.guests = lambda but=None: [g2, g4]
        self.assertEqual(free(), [])             # "sala cheia"


class TestRoom(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "room.json")
        self.clock = Clock()
        self.r = Room(self.path, clock=self.clock)

    def tearDown(self):
        self.dir.cleanup()

    def test_pin_made_once_and_file_private(self):
        pin = self.r.pin
        self.assertRegex(pin, r"^\d{4}$")
        self.assertEqual(Room(self.path).pin, pin)
        self.assertEqual(os.stat(self.path).st_mode & 0o077, 0)

    def test_join_needs_a_live_invite_and_the_pin(self):
        token, exp = self.r.new_invite(1)
        self.assertGreater(exp, time.time())
        self.assertEqual(self.r.join("nope", self.r.pin)[0], "invite")
        self.assertEqual(self.r.join(token, "0000" if self.r.pin != "0000" else "1111")[0], "wrong")
        res, key = self.r.join(token, self.r.pin, "Rafa")
        self.assertEqual(res, "ok")
        self.assertTrue(self.r.guest_ok(key))
        self.assertFalse(self.r.guest_ok("other"))
        # tokens and keys are stored hashed only
        with open(self.path) as f:
            raw = f.read()
        self.assertNotIn(token, raw)
        self.assertNotIn(key, raw)

    def test_expired_invite(self):
        token, _ = self.r.new_invite(1)
        for v in self.r.data["invites"].values():
            v["exp"] = int(time.time()) - 1
        self.assertEqual(self.r.join(token, self.r.pin)[0], "invite")

    def test_wrong_pins_pause(self):
        token, _ = self.r.new_invite(1)
        bad = "0000" if self.r.pin != "0000" else "1111"
        for i in range(room_mod.FREE_TRIES - 1):
            self.assertEqual(self.r.join(token, bad), ("wrong", room_mod.FREE_TRIES - 1 - i))
        self.assertEqual(self.r.join(token, bad)[0], "wait")
        self.assertEqual(self.r.join(token, self.r.pin)[0], "wait")  # even the right PIN waits
        self.clock.t += room_mod.MAX_PAUSE + 1
        self.assertEqual(self.r.join(token, self.r.pin)[0], "ok")

    def test_revoke_and_new_pin(self):
        token, _ = self.r.new_invite(1)
        _, key = self.r.join(token, self.r.pin)
        self.r.revoke(key)
        self.assertFalse(self.r.guest_ok(key))
        _, key = self.r.join(token, self.r.pin)
        old = self.r.pin
        self.r.change_pin()
        self.assertFalse(self.r.guest_ok(key))
        self.assertEqual(self.r.join(token, old)[0], "invite")  # old links stop working

    def test_profile_cleaning(self):
        self.assertEqual(clean_nick("  Ra\nfa  \t "), "Ra fa")
        self.assertEqual(len(clean_nick("x" * 50)), room_mod.NICK_MAX)
        self.assertEqual(clean_avatar({"emoji": "🐱", "color": "rubi"}), {"emoji": "🐱", "color": "rubi"})
        self.assertEqual(clean_avatar({"emoji": "🐱", "color": "#f00;x"})["color"], "ametista")
        self.assertEqual(clean_avatar({"emoji": "<img src=x>"}), {})
        ok = "data:image/jpeg;base64,/9j/4AAQ"
        self.assertEqual(clean_avatar({"img": ok}), {"img": ok})
        self.assertEqual(clean_avatar({"img": "javascript:alert(1)"}), {})
        self.assertEqual(clean_avatar({"img": "data:image/jpeg;base64,@@@"}), {})
        self.assertEqual(clean_avatar({"img": ok + "A" * room_mod.AVATAR_MAX}), {})
        self.assertEqual(clean_avatar("x"), {})


class FakeTailscale:
    def __init__(self, dns="archr.tail1.ts.net.", port=8091):
        self.on, self.dns, self.port, self.calls = False, dns, port, []
        self.fail = ""

    def __call__(self, cmd, timeout=20.0):
        args = cmd[1:]
        self.calls.append(args)
        if args == ["status", "--json"]:
            return 0, json.dumps({"Self": {"DNSName": self.dns}})
        if args[:2] == ["funnel", "status"]:
            if not self.on:
                return 0, "{}"
            host = self.dns.rstrip(".") + ":443"
            return 0, json.dumps({"AllowFunnel": {host: True},
                                  "Web": {host: {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{self.port}"}}}}})
        if self.fail:
            return 1, self.fail
        self.on = args[-1] != "off"
        return 0, ""


class TestFunnel(unittest.TestCase):
    def setUp(self):
        self.ts = FakeTailscale()
        self.f = Funnel(8091, tailscale=sys.executable, runner=self.ts)  # any executable file

    def test_status_and_toggle(self):
        st = self.f.status()
        self.assertEqual((st["available"], st["on"], st["url"]), (True, False, "https://archr.tail1.ts.net/"))
        self.assertTrue(self.f.set(True)["on"])
        self.assertIn("http://127.0.0.1:8091", self.ts.calls[-3])
        self.assertIn("--bg", self.ts.calls[-3])
        self.assertFalse(self.f.set(False)["on"])
        self.assertEqual(self.ts.calls[-3][-1], "off")

    def test_funnel_not_allowed_yet_gives_the_link(self):
        self.ts.fail = "Funnel is not enabled on your tailnet.\nTo enable, visit:\n\n  https://login.tailscale.com/f/funnel?node=abc\n"
        st = self.f.set(True)
        self.assertFalse(st["on"])
        self.assertEqual(st["approve"], "https://login.tailscale.com/f/funnel?node=abc")

    def test_no_tailscale(self):
        f = Funnel(8091, tailscale="/nonexistent/tailscale", runner=self.ts)
        f_paths = room_mod.TAILSCALE_PATHS
        try:
            room_mod.TAILSCALE_PATHS = ()
            old = room_mod.shutil.which
            room_mod.shutil.which = lambda _n: None
            self.assertEqual(f.status()["state"], "missing")
        finally:
            room_mod.TAILSCALE_PATHS = f_paths
            room_mod.shutil.which = old

    def test_manual_address(self):
        f = Funnel(8091, public_url="https://example.test/", runner=self.ts)
        self.assertEqual(f.status()["url"], "https://example.test/")
        self.assertEqual(self.ts.calls, [])


class LifeTailscale:
    """A console's Tailscale from scratch: daemon stopped, then signed out, then signed in."""
    def __init__(self, unit=True, enable_ok=True):
        self.calls, self.daemon, self.logged, self.unit, self.enable_ok = [], False, False, unit, enable_ok
        self.skipped = False  # ArchR: the unit's ConditionPathExists is not met, systemd skips it

    def __call__(self, cmd, timeout=20.0):
        self.calls.append(cmd)
        if cmd[0] == "systemctl":
            if cmd[1] == "cat":
                return (0, "[Unit]") if self.unit else (1, "No files found")
            if cmd[1] == "is-active":
                return (0, "active\n") if self.daemon and not self.skipped else (3, "inactive\n")
            if self.enable_ok:
                self.daemon = True
                return 0, ""
            return 1, "Failed to enable unit"
        args = [a for a in cmd[1:] if not a.startswith("--socket=")]
        if args == ["status", "--json"]:
            if not self.daemon:
                return 1, "failed to connect to local tailscaled; it doesn't appear to be running"
            if not self.logged:
                return 0, json.dumps({"BackendState": "NeedsLogin", "AuthURL": ""})
            return 0, json.dumps({"BackendState": "Running", "Self": {"DNSName": "screenbridge.tail1.ts.net."}})
        if args and args[0] == "up":
            return 1, "\nTo authenticate, visit:\n\n\thttps://login.tailscale.com/a/abc123\n\ntimeout waiting\n"
        if args[:2] == ["funnel", "status"]:
            return 0, "{}"
        return 0, ""


class TestTailscaleConnect(unittest.TestCase):
    def setUp(self):
        self.own = tempfile.mkdtemp()
        self.old_which = room_mod.shutil.which
        room_mod.shutil.which = lambda n: "/usr/bin/systemctl" if n == "systemctl" else None
        self.old_runemu = Funnel.RUNEMU
        Funnel.RUNEMU = os.path.join(self.own, "no-runemu.sh")

    def tearDown(self):
        room_mod.shutil.which = self.old_which
        Funnel.RUNEMU = self.old_runemu

    def test_archr_pauses_the_unit_in_games_so_ours_runs_it(self):
        """ArchR's runemu.sh stops tailscaled.service at every game: a friend watching over
        Tailscale would drop. The unit is turned off and the daemon runs in a unit of ours."""
        with open(Funnel.RUNEMU, "w") as fh:
            fh.write('GAMEPLAY_PAUSE_SERVICES="syncthing tailscaled zerotier-one"\n')
        ts = LifeTailscale()
        d = tempfile.mkdtemp()
        cli = os.path.join(d, "tailscale")
        for name in ("tailscale", "tailscaled"):
            with open(os.path.join(d, name), "w") as fh:
                fh.write("#!/bin/sh\n")
            os.chmod(os.path.join(d, name), 0o755)
        spawned = []

        def spawn(cmd):
            spawned.append(cmd)
            ts.daemon = True
        room_mod.shutil.which = lambda n: "/usr/bin/" + n if n in ("systemctl", "systemd-run") else None
        f = Funnel(8091, tailscale=cli, runner=ts, own_dir=self.own, spawner=spawn)
        st = f.connect()
        self.assertEqual(st["state"], "login")
        self.assertIn(["systemctl", "disable", "--now", "tailscaled.service"], ts.calls)
        self.assertNotIn(["systemctl", "enable", "--now", "tailscaled.service"], ts.calls)
        self.assertEqual(spawned[0][:2], ["systemd-run", "--unit=screenbridge-tailscaled"])
        self.assertIn("--state=/var/lib/tailscale/tailscaled.state", spawned[0])

    def test_system_service_started_then_login_link(self):
        ts = LifeTailscale()
        f = Funnel(8091, tailscale=sys.executable, runner=ts, own_dir=self.own)
        self.assertEqual(f.status()["state"], "off")
        st = f.connect()
        self.assertEqual(st["state"], "login")
        self.assertEqual(st["login"], "https://login.tailscale.com/a/abc123")
        self.assertIn(["systemctl", "enable", "--now", "tailscaled.service"], ts.calls)
        self.assertTrue(any("--hostname=screenbridge" in c for c in ts.calls))
        ts.logged = True   # she signs in on the phone
        st = f.status()
        self.assertEqual((st["state"], st["url"]), ("ready", "https://screenbridge.tail1.ts.net/"))

    def test_skipped_unit_falls_back_to_the_daemon(self):
        """ArchR: `systemctl enable --now` succeeds but the unit is skipped (its switch file is
        missing): the console's tailscaled is started directly and the login link still comes."""
        ts = LifeTailscale()
        ts.skipped = True
        d = tempfile.mkdtemp()
        cli = os.path.join(d, "tailscale")
        for name in ("tailscale", "tailscaled"):
            with open(os.path.join(d, name), "w") as fh:
                fh.write("#!/bin/sh\n")
            os.chmod(os.path.join(d, name), 0o755)
        spawned = []

        def spawn(cmd):
            spawned.append(cmd)
        f = Funnel(8091, tailscale=cli, runner=ts, own_dir=self.own, spawner=spawn)
        st = f.connect()
        self.assertEqual([c[0] for c in spawned], [os.path.join(d, "tailscaled")])
        self.assertEqual(st["state"], "login")
        self.assertEqual(st["login"], "https://login.tailscale.com/a/abc123")

    def test_own_daemon_when_no_service(self):
        ts = LifeTailscale(unit=False)
        d = tempfile.mkdtemp()
        cli = os.path.join(d, "tailscale")
        for name in ("tailscale", "tailscaled"):
            with open(os.path.join(d, name), "w") as fh:
                fh.write("#!/bin/sh\n")
            os.chmod(os.path.join(d, name), 0o755)
        spawned = []

        def spawn(cmd):
            spawned.append(cmd)
            ts.daemon = True
        f = Funnel(8091, tailscale=cli, runner=ts, own_dir=self.own, spawner=spawn)
        st = f.connect()
        self.assertEqual(st["state"], "login")
        # the console's own tailscaled, on the default socket (the one Portverse uses)
        self.assertEqual(spawned[0][0], os.path.join(d, "tailscaled"))
        self.assertFalse(f.uses_own())
        self.assertNotIn("--socket=" + f.own_socket, ts.calls[-1])
        ts.daemon = False
        f.autostart()
        self.assertEqual(len(spawned), 2)

    def test_stale_private_socket_uses_the_system_daemon(self):
        """Portverse starts tailscaled on the default socket. A leftover private
        socket must not keep ScreenBridge talking to a daemon that is not running."""
        def run(cmd, timeout=20.0):
            if any(str(a).startswith("--socket=") for a in cmd):
                return 1, "failed to connect to local tailscaled; it doesn't appear to be running"
            if "status" in cmd:
                return 0, json.dumps({"BackendState": "Running", "Self": {"DNSName": "console.ts.net."}})
            return 0, "{}"
        f = Funnel(8091, tailscale=sys.executable, runner=run, own_dir=self.own)
        (room_mod.Path(self.own) / "use-own-daemon").write_text("/usr/bin/tailscaled\n")
        st = f.status()
        self.assertEqual(st["state"], "ready")
        self.assertFalse(f.uses_own())
        self.assertEqual(st["url"], "https://console.ts.net/")

    def test_install_checks_sha256(self):
        import hashlib
        import io
        import tarfile
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for name in ("tailscale", "tailscaled"):
                data = b"#!/bin/sh\necho " + name.encode() + b"\n"
                info = tarfile.TarInfo("tailscale_1.0_arm64/" + name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        tgz = buf.getvalue()
        files = {
            room_mod.PKGS + "?mode=json": json.dumps({"Tarballs": {a: "tailscale_1.0_%s.tgz" % a
                                                                  for a in ("arm64", "amd64", "arm", "386")}}).encode(),
        }
        for a in ("arm64", "amd64", "arm", "386"):
            files[room_mod.PKGS + "tailscale_1.0_%s.tgz" % a] = tgz
            files[room_mod.PKGS + "tailscale_1.0_%s.tgz.sha256" % a] = hashlib.sha256(tgz).hexdigest().encode()
        f = Funnel(8091, runner=LifeTailscale(), own_dir=self.own, opener=files.__getitem__)
        path = f.install()
        self.assertEqual(path, os.path.join(self.own, "bin", "tailscale"))
        self.assertTrue(os.access(os.path.join(self.own, "bin", "tailscaled"), os.X_OK))
        # a corrupted download is refused
        bad = dict(files)
        for k in bad:
            if k.endswith(".sha256"):
                bad[k] = b"0" * 64
        f2 = Funnel(8091, runner=LifeTailscale(), own_dir=tempfile.mkdtemp(), opener=bad.__getitem__)
        with self.assertRaises(RuntimeError):
            f2.install()


class TestGameRunning(unittest.TestCase):
    def proc(self, *cmdlines):
        d = tempfile.mkdtemp()
        for i, cmd in enumerate(cmdlines, 100):
            os.mkdir(os.path.join(d, str(i)))
            with open(os.path.join(d, str(i), "cmdline"), "wb") as f:
                f.write(b"\0".join(a.encode() for a in cmd) + b"\0")
        os.mkdir(os.path.join(d, "self"))
        return d

    def test_menus_and_games(self):
        self.assertFalse(game_running(self.proc(["/usr/bin/archr-launcher"])))
        self.assertTrue(game_running(self.proc(["/bin/bash", "/usr/bin/runemu.sh", "/storage/roms/nes/Contra.nes",
                                                "-Pnes", "--controllers= -p1index 0 "])))
        # ScreenBridge's own menu is a Port started by runemu.sh: not a game
        self.assertFalse(game_running(self.proc(["/bin/bash", "/usr/bin/runemu.sh", "/storage/roms/ports/ScreenBridge.sh",
                                                 "-Pports"],
                                                ["python3", "-m", "screenbridge.console_ui"])))
        # a game opened from ScreenBridge's multiplayer list (the menu process is gone meanwhile)
        self.assertTrue(game_running(self.proc(["/bin/bash", "/usr/bin/runemu.sh", "/storage/roms/ports/ScreenBridge.sh"],
                                               ["sh", "-c", "x", "sh", "/usr/bin/runemu.sh", "/storage/roms/snes/Bomberman.sfc"],
                                               ["/bin/bash", "/usr/bin/runemu.sh", "/storage/roms/snes/Bomberman.sfc", "-Psnes"])))
        # the shell waiting to reopen the menu still has "screenbridge.console_ui" in its
        # command line; that must not hide the Contra that is actually running
        wrapper = ["sh", "-c",
                   '"$@"; cd "$SB_SERVER_DIR" && exec "$SB_PYTHON" -m screenbridge.console_ui --open games',
                   "sh", "/usr/bin/runemu.sh", "/storage/games-external/nes/021 Contra.nes", "-Pnes"]
        self.assertTrue(game_running(self.proc(
            wrapper, ["/bin/bash", "/usr/bin/runemu.sh", "/storage/games-external/nes/021 Contra.nes", "-Pnes"])))
        # the menu really is on screen, next to a game: the room stays in the "no game" state
        self.assertFalse(game_running(self.proc(
            ["python3", "-m", "screenbridge.console_ui", "--start"],
            ["/bin/bash", "/usr/bin/runemu.sh", "/storage/roms/nes/Contra.nes", "-Pnes"])))
        self.assertIsNone(game_running("/nonexistent-proc"))


# -- the real server: owner page on the main port, guest on the guest port ---------------------
async def recv_json(ws, t, timeout=5.0, where=None):
    end = time.monotonic() + timeout
    while True:
        op, p = await asyncio.wait_for(ws.recv(), max(0.1, end - time.monotonic()))
        if op != OP_BINARY:
            m = json.loads(p)
            if m["t"] == t and (where is None or where(m)):
                return m


class TestLobbyQueue(unittest.TestCase):
    """The owner reorders the room queue; that order is who plays P2, P3 and P4."""

    def test_move_swaps_seats(self):
        from screenbridge import config as config_mod
        from screenbridge.app import App, Client

        class Sent:
            def __init__(self):
                self.out = []

            def send_text(self, text):
                self.out.append(json.loads(text))

        over = {"server": {"port": "9", "host": "127.0.0.1"},
                "capture": {"backend": "synthetic"}, "input": {"backend": "simulated"},
                "system": {"discovery": "false", "nice": ""}, "stream": {"webrtc": "off"}}
        app = App(config_mod.load(None, over))
        self.assertEqual(app.input.max_players, 4)

        def add(nick, player, gkey):
            c = Client(Sent(), ("127.0.0.1", 1))
            c.guest = c.authed = True
            c.nick, c.player, c.gkey, c.joined = nick, player, gkey, player
            app.clients[c.id] = c
            app.lobby_slot[gkey] = player
            if player:
                app.input.players_msg(c.id, {"use": [player]}, label=nick)
            return c

        ana = add("Ana", 2, "ka")
        bia = add("Bia", 3, "kb")
        self.assertEqual([o.nick for o in app.guest_queue()], ["Ana", "Bia"])
        app.move_lobby(bia.id, -1)
        self.assertEqual((bia.player, ana.player), (2, 3))
        self.assertEqual([o.nick for o in app.guest_queue()], ["Bia", "Ana"])
        self.assertEqual(app.lobby_slot["kb"], 2)
        self.assertIn({"t": "room_player", "player": 2}, bia.ws.out)
        self.assertIn({"t": "room_player", "player": 3}, ana.ws.out)
        self.assertEqual([p["nick"] for p in bia.ws.out[-1]["people"]], ["Bia", "Ana"])
        app.in_game = True
        app.guest_message(ana, {"t": "input", "kind": "pad", "button": "y", "action": "down", "player": 1})
        self.assertIn("y", app.input.backend.extra[3]["down"])
        self.assertNotIn("y", app.input.backend.extra[2]["down"])
        app.move_lobby(bia.id, -1)  # already first
        app.move_lobby("nobody", 1)
        self.assertEqual([o.nick for o in app.guest_queue()], ["Bia", "Ana"])


class TestRoomServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.gport = free_port()
        cls.srv = ServerThread()
        app = cls.srv.app
        app.cfg.set("room", "public_url", "https://console.example.test")
        app.cfg.set("room", "max_guests", "2")
        app.guest_port = cls.gport
        app.funnel = room_mod.Funnel(cls.gport, public_url="https://console.example.test")
        app.room = Room(os.path.join(cls.dir.name, "room.json"))
        app.game_probe = lambda: True
        cls.srv.__enter__()
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", cls.gport), 0.1).close()
                break
            except OSError:
                time.sleep(0.05)

    @classmethod
    def tearDownClass(cls):
        cls.srv.__exit__()
        cls.dir.cleanup()

    def run_async(self, coro):
        return asyncio.new_event_loop().run_until_complete(coro)

    async def owner(self):
        _, ws = await ws_connect(self.srv.port)
        await recv_json(ws, "hello")
        ws.send_text(json.dumps({"t": "hello", "client": "web", "sid": "owner-" + str(time.monotonic())}))
        await recv_json(ws, "hello")
        return ws

    async def invite(self, ows):
        ows.send_text(json.dumps({"t": "room_invite"}))
        inv = await recv_json(ows, "room_invite")
        self.assertTrue(inv["url"].startswith("https://console.example.test/#sala="))
        self.assertTrue(inv["qr"])
        return inv["url"].split("#sala=")[1], inv["pin"]

    async def guest(self, token, pin, nick="Rafa", gkey=""):
        _, ws = await ws_connect(self.gport, "/ws" + (f"?gkey={gkey}" if gkey else ""))
        first = await recv_json(ws, "hello" if gkey else "room_join")
        if gkey:
            return ws, first, gkey
        self.assertNotIn("error", first)
        ws.send_text(json.dumps({"t": "room_join", "invite": token, "pin": pin, "nick": nick,
                                 "avatar": {"emoji": "🐼", "color": "esmeralda"}}))
        key = (await recv_json(ws, "room_joined"))["key"]
        hello = await recv_json(ws, "hello")
        return ws, hello, key

    def test_guest_port_serves_page_but_no_api(self):
        base = f"http://127.0.0.1:{self.gport}"
        self.assertIn(b"room.js", urllib.request.urlopen(base + "/").read())
        for path in ("/api/info", "/api/config", "/api/saves", "/api/pairing"):
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(base + path)
            self.assertEqual(e.exception.code, 403)

    def test_friend_joins_as_p2_with_a_play_key(self):
        """friends.py: /ws?play=KEY lets a friend's console in as player 2, without the owner's
        PIN or token; /friends/* answers only with a code or a friend's id."""
        async def run():
            app = self.srv.app
            from screenbridge.friends import Friends
            app.friends = Friends(os.path.join(self.dir.name, "friends.json"))
            fid = "ab12cd34ef56ab78"
            with app.friends.edit() as d:
                d["friends"][fid] = {"nick": "Bia", "host": "100.64.0.2", "since": 0}
            key = app.friends.make_key(fid)
            status, _ = await ws_connect(self.srv.port, "/ws?play=wrong")
            self.assertIn(b"403", status)
            status, ws = await ws_connect(self.srv.port, f"/ws?play={key}")
            self.assertIn(b"101", status)
            hello = await recv_json(ws, "hello")
            self.assertEqual(hello.get("player"), 2)
            c = next(o for o in app.clients.values() if o.friend == fid)
            self.assertTrue(c.guest)
            self.assertEqual(c.nick, "Bia")
            ws.send_text(json.dumps({"t": "config", "set": {"capture": {"fps": "5"}}}))  # ignored: not the owner

            def post(path, body):
                req = urllib.request.Request(f"http://127.0.0.1:{self.srv.port}{path}",
                                             data=json.dumps(body).encode(),
                                             headers={"Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(req, timeout=3) as r:
                        return r.status, json.loads(r.read())
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read())
            loop = asyncio.get_running_loop()
            self.assertEqual((await loop.run_in_executor(None, post, "/friends/ping", {"id": "00" * 8}))[0], 403)
            st, r = await loop.run_in_executor(None, post, "/friends/ping", {"id": fid})
            self.assertEqual(st, 200)
            self.assertNotIn("code", r)
            # leave, so the next tests find P2 free (an open socket would keep holding it)
            await ws.close()
            for _ in range(50):
                if not any(o.friend == fid for o in app.clients.values()):
                    break
                await asyncio.sleep(0.05)
            self.assertFalse(any(o.friend == fid for o in app.clients.values()))

        self.run_async(asyncio.wait_for(run(), 15))

    def test_console_can_disconnect_a_viewer(self):
        """Aparelhos on the console: A drops a PC/iPad; the page is told 'bye' first."""
        async def run():
            app = self.srv.app
            sid = "drop-" + str(time.monotonic())
            _, ws = await ws_connect(self.srv.port)
            await recv_json(ws, "hello")
            ws.send_text(json.dumps({"t": "hello", "client": "web", "sid": sid}))
            await recv_json(ws, "hello")
            c = next(o for o in app.clients.values() if o.sid == sid)
            c.local = False  # the test connects from 127.0.0.1; a real viewer is another device
            self.assertIn(c.id, [v["id"] for v in app.viewers()])

            def post(cid):
                req = urllib.request.Request(f"http://127.0.0.1:{self.srv.port}/api/viewers/drop",
                                             data=json.dumps({"id": cid}).encode(),
                                             headers={"Content-Type": "application/json",
                                                      "X-ScreenBridge-Token": app.token or ""})
                try:
                    with urllib.request.urlopen(req, timeout=3) as r:
                        return r.status, json.loads(r.read())
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read())
            loop = asyncio.get_running_loop()
            status, body = await loop.run_in_executor(None, post, c.id)
            self.assertEqual(status, 200)
            self.assertTrue(body["ok"])
            self.assertEqual((await recv_json(ws, "bye"))["why"], "kicked")
            for _ in range(40):
                if c.id not in app.clients:
                    break
                await asyncio.sleep(0.05)
            self.assertNotIn(c.id, app.clients)
            status, body = await loop.run_in_executor(None, post, c.id)  # already gone
            self.assertEqual(status, 404)
        self.run_async(asyncio.wait_for(run(), 15))

    def test_lobby_seats_pads_and_start(self):
        """0.2.25: the console's lobby. Pads are made before the game opens; a guest picks
        playing or watching; only the owner starts, and only with enough players."""
        async def run():
            app = self.srv.app
            loop = asyncio.get_running_loop()

            def api(path, body=None):
                req = urllib.request.Request(f"http://127.0.0.1:{self.srv.port}{path}",
                                             data=None if body is None else json.dumps(body).encode(),
                                             headers={"Content-Type": "application/json",
                                                      "X-ScreenBridge-Token": app.token or ""})
                try:
                    with urllib.request.urlopen(req, timeout=3) as r:
                        return r.status, r.read()
                except urllib.error.HTTPError as e:
                    return e.code, e.read()

            st, body = await loop.run_in_executor(None, api, "/api/players/prepare", {"count": 3})
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(body)["pads"], [1, 2, 3])
            st, body = await loop.run_in_executor(None, api, "/api/lobby",
                                                  {"game": "Contra", "system": "nes", "min": 2, "max": 2})
            self.assertEqual(json.loads(body)["lobby"], {"game": "Contra", "system": "nes", "max": 2, "min": 2})

            ows = await self.owner()
            ows.send_text(json.dumps({"t": "lobby_start"}))  # alone: not enough players
            await asyncio.sleep(0.2)
            self.assertFalse(app.lobby_go)
            token, pin = await self.invite(ows)
            ws, hello, _key = await self.guest(token, pin, nick="Lia")
            self.assertEqual(hello["player"], 2)
            ws.send_text(json.dumps({"t": "room_seat", "play": False}))   # down: watch
            self.assertEqual((await recv_json(ws, "room_player"))["player"], 0)
            st, body = await loop.run_in_executor(None, api, "/api/lobby")
            lb = json.loads(body)
            self.assertEqual(lb["seated"], 1)
            lia = next(p for p in lb["people"] if p["nick"] == "Lia")
            self.assertEqual((lia["player"], lia["avatar"]), (0, {"emoji": "🐼", "color": "esmeralda"}))
            ws.send_text(json.dumps({"t": "room_seat", "play": True}))    # up: plays again
            self.assertEqual((await recv_json(ws, "room_player"))["player"], 2)
            ws.send_text(json.dumps({"t": "lobby_start"}))  # a guest never starts
            await asyncio.sleep(0.2)
            self.assertFalse(app.lobby_go)
            ows.send_text(json.dumps({"t": "lobby_start"}))
            for _ in range(40):
                if app.lobby_go:
                    break
                await asyncio.sleep(0.05)
            st, body = await loop.run_in_executor(None, api, "/api/lobby?take=1")
            self.assertTrue(json.loads(body)["go"])
            st, body = await loop.run_in_executor(None, api, "/api/lobby")
            self.assertFalse(json.loads(body)["go"])  # taken once
            st, body = await loop.run_in_executor(None, api, "/api/lobby", {"game": None})
            self.assertIsNone(json.loads(body)["lobby"])
            ws.send_text(json.dumps({"t": "room_leave"}))
            await ws.close()
            await ows.close()
            for _ in range(50):
                if not app.guests():
                    break
                await asyncio.sleep(0.05)
        self.run_async(asyncio.wait_for(run(), 20))

    def test_join_play_kick(self):
        async def run():
            app = self.srv.app
            ows = await self.owner()
            token, pin = await self.invite(ows)
            # wrong PIN, then a link that does not exist
            _, g = await ws_connect(self.gport)
            await recv_json(g, "room_join")
            g.send_text(json.dumps({"t": "room_join", "invite": token, "pin": "x", "nick": "Bia"}))
            self.assertEqual((await recv_json(g, "room_join"))["error"], "wrong")
            g.send_text(json.dumps({"t": "room_join", "invite": "nope" * 4, "pin": pin, "nick": "Bia"}))
            self.assertEqual((await recv_json(g, "room_join"))["error"], "invite")
            g.send_text(json.dumps({"t": "start"}))  # nothing before joining
            g.send_text(json.dumps({"t": "input", "kind": "pad", "button": "a", "action": "down"}))
            await asyncio.sleep(0.2)
            self.assertNotIn("a", app.input.backend.pad_down)
            await g.close()

            ws, hello, key = await self.guest(token, pin)
            self.assertEqual((hello["role"], hello["player"]), ("guest", 2))
            self.assertEqual(hello["input"]["modes"], ["pad"])
            for k in ("urls", "visitors", "viewers", "connection"):
                self.assertFalse(hello.get(k))
            room = await recv_json(ows, "room", where=lambda m: any(p["role"] == "guest" for p in m["people"]))
            guest = [p for p in room["people"] if p["role"] == "guest"][0]
            self.assertEqual((guest["nick"], guest["player"], guest["avatar"]["emoji"]), ("Rafa", 2, "🐼"))
            self.assertTrue(room["owner"])

            # its pad: P2 whatever player it asks for; never touch, mouse, P1, settings
            ws.send_text(json.dumps({"t": "input", "kind": "pad", "button": "a", "action": "down", "player": 1}))
            ws.send_text(json.dumps({"t": "input", "kind": "touch", "action": "down", "x": .5, "y": .5}))
            ws.send_text(json.dumps({"t": "settings", "fps": 5}))
            ws.send_text(json.dumps({"t": "players", "use": [1, 3]}))
            ws.send_text(json.dumps({"t": "room_kick", "id": "c1"}))
            await asyncio.sleep(0.3)
            b = app.input.backend
            self.assertIn("a", b.extra[2]["down"])
            self.assertNotIn("a", b.pad_down)
            self.assertFalse(app.pointer.down)
            self.assertNotEqual(app.settings.fps, 5)
            gid = [o.id for o in app.clients.values() if o.guest and o.player == 2][0]
            self.assertEqual(app.input.claims[gid]["use"], {2})  # its "players" message was ignored

            # back in the console's menu: its button is let go and new presses are ignored
            app.game_probe = lambda: False
            await asyncio.sleep(1.5)
            self.assertNotIn("a", b.extra[2]["down"])
            ws.send_text(json.dumps({"t": "input", "kind": "pad", "button": "b", "action": "down"}))
            await asyncio.sleep(0.2)
            self.assertNotIn("b", b.extra[2]["down"])
            app.game_probe = lambda: True
            await asyncio.sleep(1.5)

            # second guest is P3; a third does not fit (max_guests = 2)
            ws2, hello2, key2 = await self.guest(token, pin, "Lu")
            self.assertEqual(hello2["player"], 3)
            _, g3 = await ws_connect(self.gport)
            self.assertTrue((await recv_json(g3, "room_join"))["full"])
            g3.send_text(json.dumps({"t": "room_join", "invite": token, "pin": pin, "nick": "Zé"}))
            self.assertEqual((await recv_json(g3, "room_join"))["error"], "full")
            await g3.close()

            # the same guest reconnecting with its key: no PIN, same player
            await ws.close()
            await asyncio.sleep(0.3)
            ws, hello, _ = await self.guest(None, None, gkey=key)
            self.assertEqual((hello["role"], hello["player"]), ("guest", 2))

            # disconnected by the owner: told so, connection cut, key no longer works
            gid = [o.id for o in app.clients.values() if o.guest and o.player == 2][0]
            ows.send_text(json.dumps({"t": "room_kick", "id": gid}))
            self.assertEqual((await recv_json(ws, "room_bye"))["why"], "kicked")
            await asyncio.sleep(0.5)
            self.assertNotIn(gid, app.clients)
            self.assertFalse(app.room.guest_ok(key))
            _, again = await ws_connect(self.gport, f"/ws?gkey={key}")
            self.assertEqual((await recv_json(again, "room_join"))["t"], "room_join")
            for w in (again, ws2, ows):
                await w.close()
        self.run_async(run())

    def test_chat(self):
        async def run():
            app = self.srv.app
            ows = await self.owner()
            ows.send_text(json.dumps({"t": "profile", "nick": "Dona", "avatar": {"emoji": "🐱", "color": "rubi"}}))
            token, pin = await self.invite(ows)
            ws, _hello, _key = await self.guest(token, pin, "Bia")
            ows.send_text(json.dumps({"t": "chat", "text": "  oi <b>Bia</b>  "}))
            m = await recv_json(ws, "chat")
            self.assertEqual((m["nick"], m["text"], m["role"], m["avatar"]["emoji"]), ("Dona", "oi <b>Bia</b>", "host", "🐱"))
            ws.send_text(json.dumps({"t": "chat", "text": "x" * 1000}))
            m = await recv_json(ows, "chat", where=lambda m: m["nick"] == "Bia")
            self.assertEqual((len(m["text"]), m["player"]), (300, 2))
            for i in range(6):  # a burst: the 6th waits
                ws.send_text(json.dumps({"t": "chat", "text": str(i)}))
            self.assertGreater((await recv_json(ws, "chat_wait"))["wait"], 0)
            # a page that arrives later gets the last messages
            ws2, _h, _k = await self.guest(token, pin, "Lu")
            hist = await recv_json(ws2, "chat_history", where=lambda m: len(m["items"]) >= 2)
            self.assertIn("oi <b>Bia</b>", [i["text"] for i in hist["items"]])
            self.assertTrue(all("avatar" not in i for i in hist["items"]))
            for w in (ws, ws2, ows):
                await w.close()
            await asyncio.sleep(0.3)
            app.chat_log.clear()
        self.run_async(run())

    def test_owner_room_messages_need_the_owner(self):
        async def run():
            ows = await self.owner()
            ows.send_text(json.dumps({"t": "room_status"}))
            st = await recv_json(ows, "room_net")
            self.assertTrue(st["on"])
            self.assertRegex(st["pin"], r"^\d{4}$")
            await ows.close()
        self.run_async(run())

    def test_owner_reorders_lobby(self):
        async def run():
            app = self.srv.app
            app.in_game = True
            ows = await self.owner()
            token, pin = await self.invite(ows)
            ws, hello, _key = await self.guest(token, pin, "Ana")
            self.assertEqual(hello["player"], 2)
            ws2, hello2, _key2 = await self.guest(token, pin, "Bia")
            self.assertEqual(hello2["player"], 3)
            room = await recv_json(ows, "room", where=lambda m: sum(p["role"] == "guest" for p in m["people"]) == 2)
            order = [p["nick"] for p in room["people"] if p["role"] == "guest"]
            self.assertEqual(order, ["Ana", "Bia"])
            by = {p["nick"]: p for p in room["people"]}
            ows.send_text(json.dumps({"t": "room_order", "id": by["Bia"]["id"], "dir": -1}))
            self.assertEqual((await recv_json(ws, "room_player"))["player"], 3)
            self.assertEqual((await recv_json(ws2, "room_player"))["player"], 2)
            moved = await recv_json(ows, "room", where=lambda m: [p["nick"] for p in m["people"] if p["role"] == "guest"][:1] == ["Bia"])
            self.assertEqual([p["nick"] for p in moved["people"] if p["role"] == "guest"], ["Bia", "Ana"])
            ws.send_text(json.dumps({"t": "input", "kind": "pad", "button": "y", "action": "down"}))
            await asyncio.sleep(0.3)
            self.assertIn("y", app.input.backend.extra[3]["down"])
            self.assertNotIn("y", app.input.backend.extra.get(2, {}).get("down", set()))
            ws.send_text(json.dumps({"t": "input", "kind": "pad", "button": "y", "action": "up"}))
            # a guest cannot move the queue
            ws.send_text(json.dumps({"t": "room_order", "id": by["Ana"]["id"], "dir": -1}))
            await asyncio.sleep(0.2)
            self.assertEqual([o.player for o in app.guests() if o.nick == "Ana"], [3])
            for w in (ws, ws2, ows):
                await w.close()
        self.run_async(run())


if __name__ == "__main__":
    unittest.main()


class TestTailscaleAddress(unittest.TestCase):
    def test_split(self):
        from screenbridge.net.links import is_tailscale, split_tailscale
        self.assertTrue(is_tailscale("100.113.73.55"))
        self.assertFalse(is_tailscale("100.63.0.1"))
        self.assertFalse(is_tailscale("100.128.0.1"))
        self.assertFalse(is_tailscale("192.168.0.10"))
        self.assertFalse(is_tailscale("x"))
        self.assertEqual(split_tailscale(["192.168.1.5", "100.113.73.55", "10.0.0.2"]),
                         (["192.168.1.5", "10.0.0.2"], ["100.113.73.55"]))

    def test_console_qr_screen_switches_to_tailscale(self):
        from screenbridge.console_ui.__main__ import Canvas, Controller, H, MenuApp, W
        app = MenuApp(Controller(), demo=True)
        app.screen = "qr"
        app.funnel_st = None  # the room switch has its own test
        self.assertEqual([p[0] for p in app.qr_pages()], ["Rede de casa", "Tailscale"])
        app.act("right")
        self.assertEqual(app.qr_page, 1)
        app.draw(Canvas(W, H))
        app.act("ok")
        self.assertEqual(app.screen, "main")
        app.st["tailscale_urls"] = []
        app.screen = "qr"
        self.assertEqual(len(app.qr_pages()), 1)
        app.act("right")  # nothing to switch to
        app.draw(Canvas(W, H))

    def test_invite_qr(self):
        from screenbridge.app import qr_rows
        rows = qr_rows("https://archr-f846.tail1a2b3.ts.net/#sala=nA0PkR-m_AMlhNfPVj4zCw")
        self.assertTrue(rows and all(len(r) == len(rows) for r in rows))
        self.assertEqual(rows[0][:7], "1111111")  # finder pattern


class TestConsoleRoomSwitch(unittest.TestCase):
    def test_switch_on_the_qr_screen(self):
        from screenbridge.console_ui.__main__ import ROOM_PAGE, Canvas, Controller, H, MenuApp, W
        app = MenuApp(Controller(), demo=True)
        app.screen = "qr"
        names = [p[0] for p in app.qr_pages()]
        self.assertEqual(names[-1], ROOM_PAGE)
        app.qr_page = len(names) - 1
        app.draw(Canvas(W, H))
        app.act("ok")  # A turns it on, and stays on this screen
        for _ in range(50):
            if not app.busy:
                break
            time.sleep(0.02)
        self.assertTrue(app.funnel_st["on"])
        self.assertEqual(app.screen, "qr")
        self.assertEqual(app.qr_pages()[-1][1], ["https://r36s.tail1a2b3.ts.net/"])
        app.draw(Canvas(W, H))
        app.funnel_st = None  # no Tailscale: no switch
        self.assertNotIn(ROOM_PAGE, [p[0] for p in app.qr_pages()])
