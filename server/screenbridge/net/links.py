"""What network links the console has, read from sysfs (no changes made).

Every function takes `root` so tests can point it at a fake sysfs tree.
"""

from __future__ import annotations

import fcntl
import os
import socket
import struct

SIOCGIFADDR = 0x8915
# USB network chips we can name when they show up without a driver
KNOWN_USB_NICS = {"0bda": "Realtek", "0b95": "ASIX", "0fe6": "Kontron/Davicom", "2001": "D-Link", "13b1": "Linksys"}
KIND_LABELS = {"wifi": "Wi-Fi", "ethernet": "Cabo de rede", "usb": "Cabo USB", "other": "Rede"}


def _read(path: str) -> str:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def ipv4_of(name: str) -> str | None:
    """IPv4 address of an interface (ioctl, stdlib only), or None."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        res = fcntl.ioctl(s.fileno(), SIOCGIFADDR, struct.pack("256s", name[:15].encode()))
        return socket.inet_ntoa(res[20:24])
    except OSError:
        return None
    finally:
        s.close()


def interfaces(root: str = "/", ipv4=ipv4_of) -> list[dict]:
    """[{name, kind, carrier, ipv4, usb}] for every non-loopback interface."""
    base = os.path.join(root, "sys/class/net")
    out = []
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return out
    for n in names:
        if n == "lo":
            continue
        d = os.path.join(base, n)
        uevent = _read(os.path.join(d, "uevent"))
        real = os.path.realpath(d)  # /sys/devices/... path tells the bus
        if os.path.isdir(os.path.join(d, "wireless")) or "DEVTYPE=wlan" in uevent:
            kind = "wifi"
        elif "/gadget" in real or "DEVTYPE=gadget" in uevent:
            kind = "usb"       # the console itself is the USB device (cable to PC/iPad)
        elif "/usb" in real and _read(os.path.join(d, "type")) == "1":
            kind = "ethernet"  # USB-Ethernet adapter in the OTG port
        elif _read(os.path.join(d, "type")) == "1" and "/virtual/" not in real:
            kind = "ethernet"
        else:
            kind = "other"
        carrier = _read(os.path.join(d, "carrier")) == "1"
        out.append({"name": n, "kind": kind, "carrier": carrier, "ipv4": ipv4(n)})
    return out


def is_tailscale(ip: str) -> bool:
    """Tailscale gives each device an address in 100.64.0.0/10 (reached from anywhere,
    but only by devices in the same Tailscale account)."""
    try:
        a, b = (int(x) for x in ip.split(".")[:2])
    except (ValueError, AttributeError):
        return False
    return a == 100 and 64 <= b < 128


def split_tailscale(ips: list) -> tuple:
    """(home network addresses, Tailscale addresses)."""
    return [ip for ip in ips if not is_tailscale(ip)], [ip for ip in ips if is_tailscale(ip)]


def addresses(root: str = "/", ipv4=ipv4_of, prefer: str = "wifi") -> list[tuple[str, str]]:
    """[(ip, kind)] with addresses of the preferred kind first."""
    order = {"wifi": 1, "ethernet": 2, "usb": 3, "other": 4}
    order[prefer] = 0
    found = [(i["ipv4"], i["kind"]) for i in interfaces(root, ipv4) if i["ipv4"] and not i["ipv4"].startswith("127.")]
    return sorted(found, key=lambda a: order.get(a[1], 9))


def local_addresses(fib_trie: str = "/proc/net/fib_trie") -> set | None:
    """Every IPv4 address assigned to this machine right now (secondary ones
    too, which SIOCGIFADDR does not show), or None when it cannot be read."""
    try:
        with open(fib_trie) as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    found, last = set(), ""
    for line in lines:
        s = line.strip()
        if s.startswith("|--"):
            last = s.split()[-1]
        elif s.startswith("+--"):
            last = ""
        elif s == "/32 host LOCAL" and last:
            found.add(last)
    return found


def kind_of_ip(ip: str, root: str = "/", ipv4=ipv4_of) -> str:
    for i in interfaces(root, ipv4):
        if i["ipv4"] == ip:
            return i["kind"]
    return "other"


def usb_nics_without_driver(root: str = "/") -> list[str]:
    """Names of plugged-in USB network adapters that no driver claimed."""
    base = os.path.join(root, "sys/bus/usb/devices")
    out = []
    try:
        entries = os.listdir(base)
    except OSError:
        return out
    for e in entries:
        if ":" not in e:
            continue
        d = os.path.join(base, e)
        cls = _read(os.path.join(d, "bInterfaceClass"))
        if os.path.exists(os.path.join(d, "driver")):
            continue
        parent = os.path.join(base, e.split(":")[0])
        vendor = _read(os.path.join(parent, "idVendor"))
        if vendor in KNOWN_USB_NICS and cls in ("ff", "02", "0a"):
            name = f"{KNOWN_USB_NICS[vendor]} {vendor}:{_read(os.path.join(parent, 'idProduct'))}"
            if name not in out:
                out.append(name)
    return out
