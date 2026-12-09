"""Wire protocol shared by server and clients (see docs/ARCHITECTURE.md).

Binary messages (server -> client): 28-byte little-endian header + payload.

  off size field
  0   1    magic      0x53 ('S')
  1   1    kind       1 = JPEG frame, 2 = patches (only the strips that changed)
  2   2    flags      bit0 = key/refresh frame
  4   4    seq        frame sequence number
  8   8    t_capture  server monotonic clock, milliseconds (float64)
  16  4    capture_ms time spent capturing (float32)
  20  4    encode_ms  time spent encoding (float32)
  24  2    width
  26  2    height

kind 2 payload (see streaming/delta.py):
  base       uint32  the patches turn frame `base` into frame `seq`
                     (0xFFFFFFFF: they cover the whole frame)
  count      uint16
  count x    y uint16, height uint16, length uint32
  then the count JPEGs, each `height` rows tall, drawn at row y, in order.

Text messages are JSON objects with a "t" (type) field.
"""

from __future__ import annotations

import struct

MAGIC = 0x53
KIND_JPEG = 1
KIND_PATCHES = 2
KIND_AUDIO = 3      # console sound: flags = codec (1 Opus, 2 PCM s16le), width = channels, height = samples
BASE_ALL = 0xFFFFFFFF
HEADER = struct.Struct("<BBHIdffHH")
assert HEADER.size == 28

DISCOVERY_REQUEST = b"SCREENBRIDGE_DISCOVER_V1"
DEFAULT_DISCOVERY_PORT = 47800


def pack_frame_header(seq: int, t_capture: float, capture_ms: float, encode_ms: float,
                      width: int, height: int, flags: int = 0, kind: int = KIND_JPEG) -> bytes:
    return HEADER.pack(MAGIC, kind, flags, seq & 0xFFFFFFFF, t_capture, capture_ms, encode_ms, width, height)


def unpack_frame_header(buf: bytes) -> dict:
    magic, kind, flags, seq, tc, cms, ems, w, h = HEADER.unpack_from(buf)
    if magic != MAGIC:
        raise ValueError("bad magic")
    return {"kind": kind, "flags": flags, "seq": seq, "t_capture": tc,
            "capture_ms": cms, "encode_ms": ems, "width": w, "height": h}
