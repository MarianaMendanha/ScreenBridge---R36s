"""Minimal RFC 6455 WebSocket implementation on asyncio streams (stdlib only).

Server side only needs: handshake, unmasking client frames, sending
unmasked frames, ping/pong and close. `build_frame` also supports masking so
tests (and Python clients) can reuse it.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import struct
import time

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_CONT, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA
MAX_MESSAGE = 1 << 20  # client messages are tiny JSON; refuse anything huge


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def _mask(data: bytes, key: bytes) -> bytes:
    n = len(data)
    if not n:
        return b""
    k = (key * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "little") ^ int.from_bytes(k, "little")).to_bytes(n, "little")


def build_frame(opcode: int, payload: bytes, mask: bool = False, fin: bool = True) -> bytes:
    b0 = (0x80 if fin else 0) | opcode
    n = len(payload)
    mbit = 0x80 if mask else 0
    if n < 126:
        head = struct.pack("!BB", b0, mbit | n)
    elif n < 65536:
        head = struct.pack("!BBH", b0, mbit | 126, n)
    else:
        head = struct.pack("!BBQ", b0, mbit | 127, n)
    if mask:
        key = os.urandom(4)
        return head + key + _mask(payload, key)
    return head + payload


class ConnectionClosed(Exception):
    pass


class WebSocket:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, client_side: bool = False):
        self.reader = reader
        self.writer = writer
        self.client_side = client_side
        self.closed = False
        self.last_rx = time.monotonic()  # when the peer last sent anything (pongs too)

    # -- sending (synchronous writes; flow control is done with acks) --------
    def _send(self, opcode: int, payload: bytes) -> None:
        if self.closed or self.writer.is_closing():
            raise ConnectionClosed()
        self.writer.write(build_frame(opcode, payload, mask=self.client_side))

    def send_text(self, text: str) -> None:
        self._send(OP_TEXT, text.encode())

    def send_binary(self, data: bytes) -> None:
        self._send(OP_BINARY, data)

    def ping(self, payload: bytes = b"") -> None:
        """Protocol ping: browsers answer it themselves, even from a hidden tab."""
        self._send(OP_PING, payload)

    def buffered(self) -> int:
        t = self.writer.transport
        return t.get_write_buffer_size() if t else 0

    async def drain(self) -> None:
        await self.writer.drain()

    # -- receiving ------------------------------------------------------------
    async def _read_frame(self):
        h = await self.reader.readexactly(2)
        self.last_rx = time.monotonic()
        fin, opcode = h[0] & 0x80, h[0] & 0x0F
        masked, n = h[1] & 0x80, h[1] & 0x7F
        if n == 126:
            n = struct.unpack("!H", await self.reader.readexactly(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", await self.reader.readexactly(8))[0]
        if n > MAX_MESSAGE:
            raise ConnectionClosed("message too large")
        key = await self.reader.readexactly(4) if masked else None
        payload = await self.reader.readexactly(n) if n else b""
        if key:
            payload = _mask(payload, key)
        return bool(fin), opcode, payload

    async def recv(self):
        """Return (opcode, payload) for a data message, or None when closed."""
        buf, op = b"", None
        try:
            while True:
                fin, opcode, payload = await self._read_frame()
                if opcode == OP_PING:
                    self._send(OP_PONG, payload)
                    continue
                if opcode == OP_PONG:
                    continue
                if opcode == OP_CLOSE:
                    if not self.closed:
                        try:
                            self._send(OP_CLOSE, payload[:2])
                        except ConnectionClosed:
                            pass
                    self.closed = True
                    return None
                if opcode != OP_CONT:
                    op, buf = opcode, payload
                else:
                    buf += payload
                if len(buf) > MAX_MESSAGE:
                    raise ConnectionClosed("message too large")
                if fin:
                    return op, buf
        except (asyncio.IncompleteReadError, ConnectionError, ConnectionClosed):
            self.closed = True
            return None

    def abort(self) -> None:
        """Drop the connection now, without waiting to flush what is queued
        (a peer that stopped reading would never take it)."""
        self.closed = True
        t = self.writer.transport
        try:
            if t is not None:
                t.abort()
            else:
                self.writer.close()
        except Exception:
            pass

    async def close(self) -> None:
        if not self.closed:
            try:
                self._send(OP_CLOSE, struct.pack("!H", 1000))
            except ConnectionClosed:
                pass
        self.closed = True
        try:
            self.writer.close()
        except Exception:
            pass
