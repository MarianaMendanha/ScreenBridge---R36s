"""A tiny DHCP server for one cable link (console <-> one PC/iPad).

Only used on a cable with nobody else handing out addresses (direct cable to
a PC/iPad, or the USB cable mode). It gives the other side an address in the
console's /24 and nothing else: no router and no DNS, so the PC/iPad keeps
using its Wi-Fi/4G for the internet and only talks to the console over the
cable. Bound to that one interface (SO_BINDTODEVICE), never to the Wi-Fi.
"""

from __future__ import annotations

import logging
import select
import socket
import struct
import threading

log = logging.getLogger("screenbridge.net.dhcp")

MAGIC = b"\x63\x82\x53\x63"
DISCOVER, OFFER, REQUEST, DECLINE, ACK, NAK, RELEASE, INFORM = 1, 2, 3, 4, 5, 6, 7, 8
SO_BINDTODEVICE = 25
_HDR = struct.Struct("!BBBBIHH4s4s4s4s16s64s128s")


def parse(pkt: bytes) -> dict | None:
    if len(pkt) < _HDR.size + 4 or pkt[_HDR.size:_HDR.size + 4] != MAGIC:
        return None
    op, htype, hlen, _hops, xid, _secs, flags, ciaddr, _yi, _si, giaddr, chaddr, _sn, _f = _HDR.unpack_from(pkt)
    if op != 1:
        return None
    opts, i = {}, _HDR.size + 4
    while i < len(pkt):
        code = pkt[i]
        if code == 255:
            break
        if code == 0:
            i += 1
            continue
        if i + 1 >= len(pkt):
            break
        n = pkt[i + 1]
        opts[code] = pkt[i + 2:i + 2 + n]
        i += 2 + n
    return {"xid": xid, "flags": flags, "ciaddr": ciaddr, "giaddr": giaddr, "chaddr": chaddr,
            "mac": ":".join("%02x" % b for b in chaddr[:hlen]), "type": opts.get(53, b"\0")[0], "opts": opts}


def build(req: dict, msg: int, yiaddr: str, server_ip: str, lease: int, mask: str = "255.255.255.0") -> bytes:
    hdr = _HDR.pack(2, 1, 6, 0, req["xid"], 0, req["flags"], b"\0" * 4,
                    socket.inet_aton(yiaddr) if msg != NAK else b"\0" * 4,
                    socket.inet_aton(server_ip), req["giaddr"], req["chaddr"], b"\0" * 64, b"\0" * 128)
    opts = bytes([53, 1, msg]) + bytes([54, 4]) + socket.inet_aton(server_ip)
    if msg != NAK:
        opts += bytes([51, 4]) + struct.pack("!I", lease) + bytes([1, 4]) + socket.inet_aton(mask)
    return hdr + MAGIC + opts + b"\xff"


class Leases:
    """MAC -> address in <net>.<first>..<last>; the console keeps <net>.1."""

    def __init__(self, server_ip: str, first: int = 10, last: int = 50):
        self.server_ip = server_ip
        self.net = server_ip.rsplit(".", 1)[0]
        self.pool = [f"{self.net}.{n}" for n in range(first, last + 1)]
        self.by_mac: dict[str, str] = {}
        self.acked: dict[str, str] = {}  # MAC -> address the client confirmed (REQUEST/ACK)

    def for_mac(self, mac: str) -> str | None:
        if mac in self.by_mac:
            return self.by_mac[mac]
        used = set(self.by_mac.values())
        for ip in self.pool:
            if ip not in used:
                self.by_mac[mac] = ip
                return ip
        return None

    def handle(self, req: dict, lease: int = 3600) -> bytes | None:
        """Reply bytes for a request (OFFER/ACK/NAK), or None to stay quiet."""
        t = req["type"]
        if t == DISCOVER:
            ip = self.for_mac(req["mac"])
            return build(req, OFFER, ip, self.server_ip, lease) if ip else None
        if t == REQUEST:
            sid = req["opts"].get(54)
            if sid and socket.inet_ntoa(sid) != self.server_ip:
                return None  # the client picked another server
            wanted = req["opts"].get(50)
            wanted = socket.inet_ntoa(wanted) if wanted else socket.inet_ntoa(req["ciaddr"])
            ip = self.for_mac(req["mac"])
            if ip and wanted in (ip, "0.0.0.0"):
                self.acked[req["mac"]] = ip
                return build(req, ACK, ip, self.server_ip, lease)
            return build(req, NAK, "0.0.0.0", self.server_ip, lease)
        if t == RELEASE:
            self.by_mac.pop(req["mac"], None)
            self.acked.pop(req["mac"], None)
        return None


class DhcpServer:
    def __init__(self, iface: str, server_ip: str):
        self.iface = iface
        self.leases = Leases(server_ip)
        self._stop = False
        self.thread: threading.Thread | None = None
        self.sock: socket.socket | None = None

    @property
    def clients(self) -> list[str]:
        return list(self.leases.acked.values())

    def start(self) -> "DhcpServer":
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.setsockopt(socket.SOL_SOCKET, SO_BINDTODEVICE, self.iface.encode() + b"\0")
        s.bind(("0.0.0.0", 67))
        self.sock = s
        self.thread = threading.Thread(target=self._run, name=f"dhcp-{self.iface}", daemon=True)
        self.thread.start()
        log.info("DHCP on %s (%s)", self.iface, self.leases.server_ip)
        return self

    def _run(self) -> None:
        while not self._stop:
            r, _, _ = select.select([self.sock], [], [], 0.5)
            if not r:
                continue
            try:
                data, _addr = self.sock.recvfrom(2048)
            except OSError:
                break
            req = parse(data)
            if not req:
                continue
            reply = self.leases.handle(req)
            if reply:
                try:
                    self.sock.sendto(reply, ("255.255.255.255", 68))
                except OSError as e:
                    log.warning("DHCP reply failed: %s", e)

    def stop(self) -> None:
        self._stop = True
        if self.thread:
            self.thread.join(timeout=2)
        if self.sock:
            self.sock.close()
