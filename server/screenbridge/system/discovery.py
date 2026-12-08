"""LAN discovery: answer UDP broadcasts so clients find the console by itself.

Client sends DISCOVERY_REQUEST to <broadcast>:47800; server replies (unicast)
with a small JSON document. Idle cost: one sleeping socket.
"""

from __future__ import annotations

import asyncio
import json
import logging
import socket

from ..streaming.protocol import DISCOVERY_REQUEST

log = logging.getLogger("screenbridge.discovery")


class _Responder(asyncio.DatagramProtocol):
    def __init__(self, info_fn):
        self.info_fn = info_fn
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        if data.strip() == DISCOVERY_REQUEST:
            self.transport.sendto(json.dumps(self.info_fn()).encode(), addr)


async def start_responder(port: int, info_fn):
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("0.0.0.0", port))
    transport, _ = await loop.create_datagram_endpoint(lambda: _Responder(info_fn), sock=sock)
    log.info("discovery responder on udp/%d", port)
    return transport


def local_ipv4_addresses(prefer: str = "wifi") -> list[str]:
    """Addresses the PC/iPad can open, the preferred link kind first."""
    try:
        from ..net.links import addresses
        found = addresses(prefer=prefer)
        if found:
            return list(dict.fromkeys(ip for ip, _kind in found))
    except Exception:  # noqa: BLE001 - not Linux: fall back below
        pass
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # no packet is sent
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))
