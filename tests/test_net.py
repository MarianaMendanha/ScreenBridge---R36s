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

from screenbridge.net import dhcp, gadget, links, manager  # noqa: E402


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

    def mgr(self, mode="wifi"):
        return manager.ConnectionManager(mode, root=self.fs.root, run=self.run, ipv4=self.fs.ipv4,
                                         clock=lambda: self.now, dhcp_factory=FakeDhcp, on_saved=self.saved.append)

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


if __name__ == "__main__":
    unittest.main()
