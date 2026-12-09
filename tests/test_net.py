"""Cable connection modes (server/screenbridge/net) against a fake sysfs tree.

Nothing here touches the real network: commands go to a recorder, DHCP to a
fake server, and the clock is a variable.
"""

import os
import socket
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge.net import dhcp, gadget, hotspot, links, manager  # noqa: E402


class FakeSys:
    """Builds a /sys-like tree: class/net entries are symlinks into devices/ like the kernel's."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.ips = {}
        os.makedirs(os.path.join(self.root, "sys/class/net"))

    def path(self, *p):
        return os.path.join(self.root, *p)

    def add_if(self, name, devpath, kind_type="1", carrier=True, wireless=False, ip=None):
        real = self.path("sys/devices", devpath, "net", name)
        os.makedirs(real)
        for f, v in (("type", kind_type), ("carrier", "1" if carrier else "0"), ("uevent", f"INTERFACE={name}")):
            with open(os.path.join(real, f), "w") as fh:
                fh.write(v + "\n")
        if wireless:
            os.makedirs(os.path.join(real, "wireless"))
        os.symlink(real, self.path("sys/class/net", name))
        self.ips[name] = ip

    def set(self, name, **kw):
        real = os.path.realpath(self.path("sys/class/net", name))
        if "carrier" in kw:
            with open(os.path.join(real, "carrier"), "w") as fh:
                fh.write("1\n" if kw["carrier"] else "0\n")
        if "ip" in kw:
            self.ips[name] = kw["ip"]

    def remove_if(self, name):
        os.unlink(self.path("sys/class/net", name))
        self.ips.pop(name, None)

    def ipv4(self, name):
        return self.ips.get(name)

    def write(self, rel, text=""):
        p = self.path(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write(text)

    def mkdir(self, rel):
        os.makedirs(self.path(rel), exist_ok=True)

    def close(self):
        self.tmp.cleanup()


WLAN = "platform/ff300000.usb/usb1/1-1/1-1:1.0"
ETH = "platform/ff300000.usb/usb1/1-1/1-1:1.0"
GADGET = "platform/ff300000.usb/gadget"


class TestLinks(unittest.TestCase):
    def setUp(self):
        self.fs = FakeSys()

    def tearDown(self):
        self.fs.close()

    def test_kinds(self):
        self.fs.add_if("wlan0", WLAN, wireless=True, ip="192.168.1.50")
        self.fs.add_if("eth0", ETH, carrier=False)
        self.fs.add_if("usb0", GADGET, ip="10.55.0.1")
        self.fs.add_if("dummy0", "virtual/net", carrier=False)
        got = {i["name"]: (i["kind"], i["carrier"], i["ipv4"]) for i in links.interfaces(self.fs.root, self.fs.ipv4)}
        self.assertEqual(got, {"wlan0": ("wifi", True, "192.168.1.50"), "eth0": ("ethernet", False, None),
                               "usb0": ("usb", True, "10.55.0.1"), "dummy0": ("other", False, None)})

    def test_addresses_prefer_and_kind_of_ip(self):
        self.fs.add_if("wlan0", WLAN, wireless=True, ip="192.168.1.50")
        self.fs.add_if("eth0", ETH, ip="10.44.0.1")
        self.assertEqual(links.addresses(self.fs.root, self.fs.ipv4, "wifi")[0], ("192.168.1.50", "wifi"))
        self.assertEqual(links.addresses(self.fs.root, self.fs.ipv4, "ethernet")[0], ("10.44.0.1", "ethernet"))
        self.assertEqual(links.kind_of_ip("10.44.0.1", self.fs.root, self.fs.ipv4), "ethernet")
        self.assertEqual(links.kind_of_ip("1.2.3.4", self.fs.root, self.fs.ipv4), "other")

    def test_no_sysfs(self):
        self.assertEqual(links.interfaces(os.path.join(self.fs.root, "nope")), [])

    def test_usb_nic_without_driver(self):
        self.fs.write("sys/bus/usb/devices/1-1/idVendor", "0bda\n")
        self.fs.write("sys/bus/usb/devices/1-1/idProduct", "8153\n")
        self.fs.write("sys/bus/usb/devices/1-1:1.0/bInterfaceClass", "ff\n")
        self.assertEqual(links.usb_nics_without_driver(self.fs.root), ["Realtek 0bda:8153"])
        self.fs.mkdir("sys/bus/usb/devices/1-1:1.0/driver")  # a driver claimed it
        self.assertEqual(links.usb_nics_without_driver(self.fs.root), [])


def dhcp_packet(mtype, mac=b"\xaa\xbb\xcc\x00\x00\x01", xid=0x1234, opts=b""):
    hdr = struct.pack("!BBBBIHH4s4s4s4s16s64s128s", 1, 1, 6, 0, xid, 0, 0x8000, b"\0" * 4, b"\0" * 4,
                      b"\0" * 4, b"\0" * 4, mac + b"\0" * 10, b"\0" * 64, b"\0" * 128)
    return hdr + dhcp.MAGIC + bytes([53, 1, mtype]) + opts + b"\xff"


class TestDhcp(unittest.TestCase):
    def test_parse(self):
        req = dhcp.parse(dhcp_packet(dhcp.DISCOVER))
        self.assertEqual((req["type"], req["mac"], req["xid"]), (dhcp.DISCOVER, "aa:bb:cc:00:00:01", 0x1234))
        self.assertIsNone(dhcp.parse(b"short"))
        self.assertIsNone(dhcp.parse(dhcp_packet(dhcp.DISCOVER)[:200]))

    def test_discover_request_release(self):
        leases = dhcp.Leases("10.44.0.1")
        raw = leases.handle(dhcp.parse(dhcp_packet(dhcp.DISCOVER)))
        self.assertEqual(raw[0], 2, "BOOTREPLY")
        self.assertEqual(socket.inet_ntoa(raw[16:20]), "10.44.0.10", "yiaddr")
        opts = raw[240:]
        self.assertEqual(opts[:3], bytes([53, 1, dhcp.OFFER]))
        self.assertNotIn(bytes([3, 4]), opts, "no router option: the PC/iPad keeps its internet")
        self.assertNotIn(bytes([6, 4]), opts, "no DNS option")
        self.assertEqual(leases.acked, {}, "an offer is not a connected client yet")
        req = dhcp_packet(dhcp.REQUEST, opts=bytes([50, 4]) + socket.inet_aton("10.44.0.10")
                          + bytes([54, 4]) + socket.inet_aton("10.44.0.1"))
        ack = leases.handle(dhcp.parse(req))
        self.assertEqual(ack[242], dhcp.ACK)
        self.assertEqual(list(leases.acked.values()), ["10.44.0.10"])
        # a second device gets the next address
        raw2 = leases.handle(dhcp.parse(dhcp_packet(dhcp.DISCOVER, mac=b"\xaa\xbb\xcc\x00\x00\x02")))
        self.assertEqual(socket.inet_ntoa(raw2[16:20]), "10.44.0.11")
        leases.handle(dhcp.parse(dhcp_packet(dhcp.RELEASE)))
        self.assertEqual(leases.acked, {})

    def test_request_for_other_server_or_wrong_ip(self):
        leases = dhcp.Leases("10.44.0.1")
        other = dhcp_packet(dhcp.REQUEST, opts=bytes([54, 4]) + socket.inet_aton("192.168.1.1"))
        self.assertIsNone(leases.handle(dhcp.parse(other)))
        wrong = dhcp_packet(dhcp.REQUEST, opts=bytes([50, 4]) + socket.inet_aton("192.168.1.77"))
        self.assertEqual(leases.handle(dhcp.parse(wrong))[242], dhcp.NAK)

    def test_pool_runs_out(self):
        leases = dhcp.Leases("10.44.0.1", 10, 11)
        for n in range(2):
            self.assertIsNotNone(leases.handle(dhcp.parse(dhcp_packet(dhcp.DISCOVER, mac=bytes([1, 2, 3, 4, 5, n])))))
        self.assertIsNone(leases.handle(dhcp.parse(dhcp_packet(dhcp.DISCOVER, mac=bytes([1, 2, 3, 4, 5, 9])))))


class TestGadgetSupport(unittest.TestCase):
    def setUp(self):
        self.fs = FakeSys()

    def tearDown(self):
        self.fs.close()

    def test_no_udc(self):
        info = gadget.support(self.fs.root)
        self.assertEqual(info["state"], "unavailable")
        self.assertIn("UDC", info["reason"])

    def test_host_only_device_tree(self):
        self.fs.mkdir("sys/class/udc/ff300000.usb")
        self.fs.write("proc/device-tree/usb@ff300000/dr_mode", "host\0")
        info = gadget.support(self.fs.root)
        self.assertEqual((info["state"], info["dr_mode"]), ("unavailable", "host"))

    def test_no_modules(self):
        self.fs.mkdir("sys/class/udc/ff300000.usb")
        self.fs.write("proc/device-tree/usb@ff300000/dr_mode", "otg\0")
        self.assertIn("módulos", gadget.support(self.fs.root)["reason"])

    def test_possible_with_g_ether_or_configfs(self):
        self.fs.mkdir("sys/class/udc/ff300000.usb")
        self.fs.write("proc/device-tree/usb@ff300000/dr_mode", "otg\0")
        self.fs.write("lib/modules/4.4.189/kernel/drivers/usb/gadget/function/usb_f_ecm.ko")
        self.fs.mkdir("sys/module/libcomposite")
        info = gadget.support(self.fs.root)
        self.assertEqual((info["state"], info["method"], info["udc"]), ("possible", "configfs", "ff300000.usb"))
        self.fs.write("lib/modules/4.4.189/kernel/drivers/usb/gadget/legacy/g_ether.ko")
        self.assertEqual(gadget.support(self.fs.root)["method"], "g_ether")

    def test_g_ether_start_stop_commands(self):
        calls = []

        class R:
            returncode, stdout, stderr = 0, "", ""

        g = gadget.UsbGadget({"method": "g_ether", "udc": "x"}, run=lambda c, **k: calls.append(c) or R(),
                             root=self.fs.root)
        self.assertEqual(g.start()[0], True)
        self.assertEqual(calls[0][:2], ["modprobe", "g_ether"])
        g.stop()
        self.assertEqual(calls[-1], ["modprobe", "-r", "g_ether"])

    def test_configfs_builds_and_removes_tree(self):
        self.fs.mkdir("sys/kernel/config/usb_gadget")
        g = gadget.UsbGadget({"method": "configfs", "udc": "ff300000.usb"}, run=None, root=self.fs.root)
        ok, msg = g._configfs_up()
        self.assertTrue(ok, msg)
        gd = self.fs.path(gadget.GADGET_DIR)
        with open(os.path.join(gd, "UDC")) as fh:
            self.assertEqual(fh.read(), "ff300000.usb")
        self.assertTrue(os.path.islink(os.path.join(gd, "configs/c.2/ecm.usb0")))
        g._configfs_down()
        # on a real configfs rmdir removes the attribute files too; here only the links must be gone
        self.assertFalse(os.path.lexists(os.path.join(gd, "configs/c.2/ecm.usb0")))


class FakeDhcp:
    started = []

    def __init__(self, iface, ip):
        self.iface, self.ip, self.clients, self.stopped = iface, ip, [], False

    def start(self):
        FakeDhcp.started.append(self)
        return self

    def stop(self):
        self.stopped = True


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(" ".join(cmd))

        class R:
            returncode, stdout, stderr = 0, "", ""
        return R()


class TestManager(unittest.TestCase):
    def setUp(self):
        self.fs = FakeSys()
        self.now = 100.0
        self.run = Recorder()
        self.saved = []
        FakeDhcp.started = []

    def tearDown(self):
        self.fs.close()

    def mgr(self, mode="wifi", hotspot_factory=None):
        # the real Hotspot looks for iwctl/nmcli on this machine: never let it find them here
        hf = hotspot_factory or (lambda *a, **k: hotspot.Hotspot(*a, which=lambda name: None, **k))
        return manager.ConnectionManager(mode, root=self.fs.root, run=self.run, ipv4=self.fs.ipv4,
                                         clock=lambda: self.now, dhcp_factory=FakeDhcp, on_saved=self.saved.append,
                                         on_creds=lambda n, p: self.saved.append((n, p)), hotspot_factory=hf)

    def opts(self, m):
        return {o["id"]: o for o in m.status()["options"]}

    def test_default_wifi_touches_nothing(self):
        self.fs.add_if("wlan0", WLAN, wireless=True, ip="192.168.1.50")
        self.fs.add_if("eth0", ETH, carrier=True)  # cable on a router or direct: wifi mode leaves it alone
        m = self.mgr()
        self.now += 60
        m.tick()
        self.assertEqual(self.run.calls, [])
        o = self.opts(m)
        self.assertEqual(o["wifi"]["state"], "active")
        self.assertEqual(o["ethernet"]["state"], "ready")
        self.assertIn("escolha este modo", o["ethernet"]["detail"])
        self.assertEqual(m.prefer(), "wifi")

    def test_bad_saved_mode_falls_back_to_wifi(self):
        self.assertEqual(self.mgr("usb").mode, "wifi", "USB mode is never restored from the config")
        self.assertEqual(self.mgr("nonsense").mode, "wifi")

    def test_ethernet_direct_cable(self):
        self.fs.add_if("eth0", ETH, carrier=False)
        m = self.mgr()
        self.assertEqual(m.set_mode("ethernet"), (True, "Conexão: Cabo de rede"))
        self.assertEqual(self.saved, ["ethernet"])
        self.assertEqual(self.opts(m)["ethernet"]["state"], "chosen", "adapter but no cable yet")
        self.fs.set("eth0", carrier=True)
        m.tick()
        self.now += manager.DIRECT_AFTER - 1
        m.tick()
        self.assertEqual(self.run.calls, [], "waits for a router's DHCP first")
        self.assertIn("aguardando endereço", self.opts(m)["ethernet"]["detail"])
        self.now += 2
        m.tick()
        self.assertIn("ip addr add 10.44.0.1/24 dev eth0", self.run.calls)
        self.assertEqual(FakeDhcp.started[-1].iface, "eth0")
        self.fs.set("eth0", ip="10.44.0.1")
        o = self.opts(m)["ethernet"]
        self.assertEqual(o["state"], "active")
        self.assertIn("aguardando o PC/iPad", o["detail"])
        FakeDhcp.started[-1].clients.append("10.44.0.10")
        self.assertIn("PC/iPad em 10.44.0.10", self.opts(m)["ethernet"]["detail"])
        self.assertEqual(m.prefer(), "ethernet")
        # cable pulled: everything added is removed
        self.fs.set("eth0", carrier=False, ip=None)
        m.tick()
        self.assertIn("ip addr del 10.44.0.1/24 dev eth0", self.run.calls)
        self.assertTrue(FakeDhcp.started[-1].stopped)
        self.assertEqual(m.owned, {})

    def test_router_address_is_left_alone(self):
        self.fs.add_if("eth0", ETH, carrier=True, ip="192.168.1.80")
        m = self.mgr("ethernet")
        self.now += 60
        m.tick()
        self.assertEqual(self.run.calls, [])
        self.assertEqual(self.opts(m)["ethernet"], {"id": "ethernet", "label": "Cabo de rede", "state": "active",
                                                    "detail": "Cabo ligado · 192.168.1.80"})

    def test_back_to_wifi_releases(self):
        self.fs.add_if("eth0", ETH, carrier=True)
        m = self.mgr("ethernet")
        m.tick()
        self.now += 10
        m.tick()
        self.assertIn("eth0", m.owned)
        m.set_mode("wifi")
        self.assertEqual(m.owned, {})
        self.assertIn("ip addr del 10.44.0.1/24 dev eth0", self.run.calls)
        self.assertEqual(self.saved, ["wifi"])

    def test_driverless_adapter_is_unavailable(self):
        self.fs.write("sys/bus/usb/devices/1-1/idVendor", "0bda\n")
        self.fs.write("sys/bus/usb/devices/1-1/idProduct", "8156\n")
        self.fs.write("sys/bus/usb/devices/1-1:1.0/bInterfaceClass", "ff\n")
        o = self.opts(self.mgr())["ethernet"]
        self.assertEqual(o["state"], "unavailable")
        self.assertIn("driver", o["detail"])

    def test_usb_unavailable_explains_why(self):
        m = self.mgr()
        ok, msg = m.set_mode("usb")
        self.assertFalse(ok)
        self.assertIn("UDC", msg)
        self.assertEqual(self.saved, [])
        self.assertEqual(self.opts(m)["usb"]["state"], "unavailable")

    def _usb_ready(self):
        self.fs.mkdir("sys/class/udc/ff300000.usb")
        self.fs.write("sys/class/udc/ff300000.usb/state", "not attached\n")
        self.fs.write("proc/device-tree/usb@ff300000/dr_mode", "otg\0")
        self.fs.mkdir("sys/module/g_ether")

    def test_usb_times_out_and_reverts(self):
        self._usb_ready()
        m = self.mgr()
        self.assertEqual(self.opts(m)["usb"]["state"], "possible")
        ok, msg = m.set_mode("usb")
        self.assertTrue(ok, msg)
        self.assertIn("modprobe g_ether", " | ".join(self.run.calls))
        self.assertEqual(self.saved, [], "USB mode is never saved")
        self.fs.add_if("usb0", GADGET, carrier=False)
        m.tick()
        self.assertIn("ip addr add 10.55.0.1/24 dev usb0", self.run.calls)
        self.assertIn("ip addr add 169.254.55.1/16 dev usb0", self.run.calls)
        self.assertEqual(m.extra_ips(), ["169.254.55.1"])
        self.assertEqual(m.prefer(), "usb")
        o = self.opts(m)["usb"]
        self.assertEqual(o["state"], "chosen")
        self.assertIn("Aguardando", o["detail"])
        self.now += manager.USB_WAIT + 1
        m.tick()
        self.assertIsNone(m.gadget)
        self.assertIn("modprobe -r g_ether", self.run.calls)
        self.assertIn("ip addr del 169.254.55.1/16 dev usb0", self.run.calls)
        self.assertIn("voltou ao normal", m.status()["message"])
        self.assertEqual(m.status()["mode"], "wifi")

    def test_usb_kept_while_host_connected(self):
        self._usb_ready()
        m = self.mgr()
        m.set_mode("usb")
        self.fs.add_if("usb0", GADGET)
        self.fs.write("sys/class/udc/ff300000.usb/state", "configured\n")
        for _ in range(5):
            self.now += manager.USB_WAIT / 2
            m.tick()
        self.assertIsNotNone(m.gadget)
        self.assertEqual(self.opts(m)["usb"]["state"], "active")
        m.close()
        self.assertIsNone(m.gadget)
        self.assertEqual(m.owned, {})


class FakeRun:
    """Answers commands by prefix (first match wins) and records them."""

    def __init__(self, answers=(), on_call=None):
        self.answers, self.calls, self.on_call = list(answers), [], on_call

    def __call__(self, cmd, **kw):
        line = " ".join(cmd)
        self.calls.append(line)
        if self.on_call:
            self.on_call(line)
        rc, out = 0, ""
        for prefix, ans in self.answers:
            if line.startswith(prefix):
                rc, out = ans
                break

        class R:
            returncode, stdout, stderr = rc, out, ""
        return R()


class TestHotspot(unittest.TestCase):
    def setUp(self):
        self.fs = FakeSys()
        self.fs.add_if("wlan0", WLAN, wireless=True, ip="192.168.1.50")
        self.fs.write("sys/devices/" + WLAN + "/net/wlan0/address", "aa:bb:cc:dd:3f:2a\n")
        self.fs.mkdir("sys/devices/phy/ieee80211/phy1")
        os.symlink(self.fs.path("sys/devices/phy/ieee80211/phy1"), self.fs.path("sys/devices", WLAN, "net/wlan0/phy80211"))
        self.spawned = []
        FakeDhcp.started = []

    def tearDown(self):
        self.fs.close()

    def make(self, run, tools=("iwctl", "wifictl")):
        return hotspot.Hotspot("ScreenBridge-3F2A", "kq7mzr4d", run=run, spawn=self.spawned.append, root=self.fs.root,
                               which=lambda n: "/usr/bin/" + n if n in tools else None, ipv4=self.fs.ipv4,
                               sleep=lambda s: None, dhcp_factory=FakeDhcp)

    IWD = [("pidof iwd", (0, "123")), ("iwctl adapter phy1 show", (0, "  SupportedModes   ad-hoc station ap\n")),
           ("iwctl station wlan0 show", (0, "\x1b[1m  Connected network   Casa da Ana  \x1b[0m\n"))]

    def test_credentials_and_qr(self):
        name, psk = hotspot.make_credentials("aa:bb:cc:dd:3f:2a")
        self.assertEqual(name, "ScreenBridge-3F2A")
        self.assertEqual(len(psk), 8)
        self.assertTrue(set(psk) <= set(hotspot.PSK_CHARS))
        self.assertEqual(hotspot.wifi_qr("a;b", 'p:"q'), 'WIFI:T:WPA;S:a\\;b;P:p\\:\\"q;;')

    def test_iwd_start_and_back_home(self):
        def on_call(line):
            if line.startswith("iwctl ap wlan0 start-profile"):
                self.fs.set("wlan0", ip=hotspot.IP)  # iwd gives itself the address and runs DHCP
        run = FakeRun(self.IWD, on_call)
        h = self.make(run)
        self.assertEqual(h.support()["state"], "possible")
        self.assertEqual(h.start(), (True, "Rede ScreenBridge-3F2A criada"))
        prof = self.fs.path(hotspot.AP_DIR, "ScreenBridge-3F2A.ap")
        with open(prof) as f:
            text = f.read()
        self.assertIn("Passphrase=kq7mzr4d", text)
        self.assertIn("Address=10.66.0.1", text)
        self.assertEqual(os.stat(prof).st_mode & 0o077, 0, "the password file is private")
        self.assertIn("iwctl device wlan0 set-property Mode ap", run.calls)
        self.assertIn("iwctl ap wlan0 start-profile ScreenBridge-3F2A", run.calls)
        self.assertEqual(h.prev, "Casa da Ana")
        self.assertEqual(FakeDhcp.started, [], "iwd hands out the addresses itself")
        h.stop()
        self.assertIn("iwctl ap wlan0 stop", run.calls)
        self.assertEqual(run.calls[-1], "iwctl device wlan0 set-property Mode station")
        self.assertFalse(os.path.exists(prof))
        self.assertEqual(self.spawned, [["wifictl", "connect"]], "Arch-R's own tool rejoins the saved network")

    def test_iwd_without_wifictl_rejoins_previous(self):
        h = self.make(FakeRun(self.IWD, lambda l: l.startswith("iwctl ap wlan0 start") and self.fs.set("wlan0", ip=hotspot.IP)),
                      tools=("iwctl",))
        h.start()
        h.stop()
        self.assertEqual(self.spawned, [["sh", "-c", "sleep 2; iwctl station wlan0 connect 'Casa da Ana'"]])

    def test_iwd_without_network_config_runs_our_dhcp(self):
        run = FakeRun(self.IWD)
        h = self.make(run)
        self.assertTrue(h.start()[0])
        self.assertIn("ip addr add 10.66.0.1/24 dev wlan0", run.calls)
        self.assertEqual(FakeDhcp.started[-1].iface, "wlan0")
        h.stop()
        self.assertTrue(FakeDhcp.started[-1].stopped)
        self.assertIn("ip addr del 10.66.0.1/24 dev wlan0", run.calls)

    def test_adapter_without_ap_mode(self):
        run = FakeRun([("pidof iwd", (0, "1")), ("iwctl adapter", (0, "SupportedModes  station\n"))])
        h = self.make(run)
        self.assertEqual(h.support()["state"], "unavailable")
        self.assertFalse(h.start()[0])
        self.assertNotIn("iwctl device wlan0 set-property Mode ap", run.calls, "nothing changed")

    def test_iwd_refuses_and_everything_goes_back(self):
        run = FakeRun(self.IWD[:1] + [("iwctl ap wlan0 start-profile", (1, "Operation failed"))] + self.IWD[1:])
        h = self.make(run)
        ok, msg = h.start()
        self.assertFalse(ok)
        self.assertIn("Operation failed", msg)
        self.assertIn("iwctl device wlan0 set-property Mode station", run.calls)
        self.assertFalse(os.path.exists(self.fs.path(hotspot.AP_DIR, "ScreenBridge-3F2A.ap")))
        self.assertFalse(h.active)

    def test_networkmanager(self):
        run = FakeRun([("nmcli -t -f WIFI-PROPERTIES.AP", (0, "WIFI-PROPERTIES.AP:yes\n")),
                       ("nmcli -t -f NAME,DEVICE", (0, "Casa\\:5G:wlan0\nlo:lo\n"))],
                      lambda l: l.startswith("nmcli connection up") and self.fs.set("wlan0", ip=hotspot.IP))
        h = self.make(run, tools=("nmcli",))
        self.assertTrue(h.start()[0])
        add = next(c for c in run.calls if c.startswith("nmcli connection add"))
        for part in ("con-name ScreenBridge-Rede", "autoconnect no", "802-11-wireless.mode ap", "wifi-sec.psk kq7mzr4d",
                     "ipv4.addresses 10.66.0.1/24"):
            self.assertIn(part, add)
        self.assertEqual(FakeDhcp.started[-1].ip, hotspot.IP, "NetworkManager in manual mode: our DHCP")
        h.stop()
        self.assertIn("nmcli connection delete ScreenBridge-Rede", run.calls)
        self.assertEqual(self.spawned, [["nmcli", "connection", "up", "Casa:5G"]])

    def test_no_backend_or_no_adapter(self):
        self.assertEqual(self.make(FakeRun(), tools=()).support()["state"], "unavailable")
        self.fs.remove_if("wlan0")
        self.assertIn("Nenhum adaptador", self.make(FakeRun(self.IWD)).support()["reason"])

    def test_clients_from_arp(self):
        self.fs.write("proc/net/arp", "IP address  HW type  Flags  HW address  Mask  Device\n"
                      "10.66.0.23  0x1  0x2  aa:bb:cc:00:00:01  *  wlan0\n"
                      "10.66.0.24  0x1  0x0  00:00:00:00:00:00  *  wlan0\n"
                      "192.168.1.1  0x1  0x2  aa:bb:cc:00:00:02  *  eth0\n")
        h = self.make(FakeRun(self.IWD))
        h.iface = "wlan0"
        self.assertEqual(h.clients(), ["10.66.0.23"])


class FakeHotspot:
    made = []

    def __init__(self, ssid, psk, **kw):
        self.ssid, self.psk, self.who, self.stopped = ssid, psk, [], False
        FakeHotspot.made.append(self)

    def mac(self):
        return "aa:bb:cc:dd:3f:2a"

    def support(self):
        return {"state": "possible", "backend": "iwd", "reason": "O console cria a própria rede Wi-Fi."}

    def start(self):
        return True, f"Rede {self.ssid} criada"

    def stop(self):
        self.stopped = True

    def clients(self):
        return self.who


class TestManagerHotspot(unittest.TestCase):
    setUp, tearDown, mgr, opts = TestManager.setUp, TestManager.tearDown, TestManager.mgr, TestManager.opts

    def test_hotspot_on_then_back_home_when_nobody_joins(self):
        self.fs.add_if("wlan0", WLAN, wireless=True, ip="192.168.1.50")
        FakeHotspot.made = []
        m = self.mgr(hotspot_factory=FakeHotspot)
        self.assertEqual(self.opts(m)["hotspot"]["state"], "possible")
        ok, msg = m.set_mode("hotspot")
        self.assertTrue(ok)
        h = FakeHotspot.made[-1]
        self.assertEqual(h.ssid, "ScreenBridge-3F2A")
        self.assertIn(("ScreenBridge-3F2A", h.psk), self.saved, "name and password kept for next time")
        self.assertNotIn("hotspot", self.saved, "the mode itself is never saved")
        st = m.status()
        self.assertEqual(st["mode"], "hotspot")
        self.assertEqual(st["hotspot"]["qr"], hotspot.wifi_qr(h.ssid, h.psk))
        self.assertIn("Fora do Wi-Fi", self.opts(m)["wifi"]["detail"])
        self.assertEqual(m.active_mode(), "hotspot")
        h.who = ["10.66.0.23"]
        self.now += manager.HOTSPOT_WAIT + 10
        m.tick()
        self.assertFalse(h.stopped, "someone is on it")
        self.assertEqual(self.opts(m)["hotspot"]["state"], "active")
        h.who = []
        self.now += manager.HOTSPOT_WAIT + 1
        m.tick()
        self.assertTrue(h.stopped)
        self.assertIsNone(m.hotspot)
        self.assertIn("voltou para o Wi-Fi de casa", m.status()["message"])

    def test_saved_credentials_reused_and_wifi_turns_it_off(self):
        FakeHotspot.made = []
        m = manager.ConnectionManager("wifi", root=self.fs.root, run=self.run, ipv4=self.fs.ipv4,
                                      clock=lambda: self.now, creds=("MinhaRede", "senha1234"),
                                      hotspot_factory=FakeHotspot)
        m.set_mode("hotspot")
        self.assertEqual((FakeHotspot.made[-1].ssid, FakeHotspot.made[-1].psk), ("MinhaRede", "senha1234"))
        m.set_mode("wifi")
        self.assertTrue(FakeHotspot.made[-1].stopped)
        m.set_mode("hotspot")
        m.close()
        self.assertTrue(FakeHotspot.made[-1].stopped, "server exit puts the home Wi-Fi back")


if __name__ == "__main__":
    unittest.main()
