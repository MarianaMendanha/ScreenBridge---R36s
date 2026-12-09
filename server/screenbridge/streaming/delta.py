"""Send only the parts of the screen that changed.

The frame is cut in horizontal strips of 16 rows (JPEG works in 8/16-row
blocks, so strip edges never cut a block). Each captured frame is compared
strip by strip with the previous one (a plain memory comparison, well under a
millisecond) and only runs of changed strips are encoded, each as its own
small JPEG ("patch"). Encoding less picture is also less work for the console,
so this costs nothing when little changes and about nothing when everything
changes (then one JPEG of the whole frame is made, as before).

The encoder keeps, for every strip, the newest patch that covers it. A viewer
that already shows the picture up to frame `base` needs exactly the patches
newer than `base`; drawn in order they give the current frame. So viewers that
skipped frames (slow Wi-Fi, frames dropped for the newest) still get a correct
picture, with no extra encoding per viewer.
"""

from __future__ import annotations

import struct

from ..capture.base import Frame
from .protocol import KIND_JPEG, KIND_PATCHES, pack_frame_header

STRIP = 16
PATCH_HEAD = struct.Struct("<IH")      # base seq, patch count
PATCH_ENTRY = struct.Struct("<HHI")    # y, height, JPEG length


class Patch:
    __slots__ = ("seq", "y", "h", "jpeg")

    def __init__(self, seq: int, y: int, h: int, jpeg: bytes):
        self.seq, self.y, self.h, self.jpeg = seq, y, h, jpeg


class DeltaEncoder:
    def __init__(self, strip: int = STRIP, full_above: float = 0.7):
        self.strip = strip
        self.full_above = full_above  # changed share of the frame from which one whole JPEG is cheaper
        self.prev: bytes | None = None
        self.key = None
        self.strips: list[Patch] = []
        self.last_area = 1.0

    def reset(self) -> None:
        """Next frame is encoded whole (settings changed, new source...)."""
        self.prev = None

    def encode(self, frame: Frame, seq: int, enc, enabled: bool = True):
        """Encode `frame` as frame number `seq` with enc(Frame) -> JPEG bytes.

        Returns (patches snapshot, encoded bytes) or None when nothing changed.
        """
        data = frame.data if isinstance(frame.data, bytes) else bytes(frame.data)
        w, h, pitch = frame.width, frame.height, frame.pitch
        key = (w, h, pitch, frame.fmt)
        n = (h + self.strip - 1) // self.strip
        full = not enabled or self.prev is None or key != self.key or len(self.strips) != n
        runs = []
        if not full:
            prev, s = self.prev, self.strip
            changed = []
            for i in range(n):
                a = i * s * pitch
                b = min((i + 1) * s, h) * pitch if i < n - 1 else len(data)
                if data[a:b] != prev[a:b]:
                    changed.append(i)
            if not changed:
                return None
            start = last = changed[0]
            for i in changed[1:]:
                if i != last + 1:
                    runs.append((start, last + 1))
                    start = i
                last = i
            runs.append((start, last + 1))
            if len(changed) / n > self.full_above:
                full = True
        nbytes = 0
        if full:
            p = Patch(seq, 0, h, enc(frame))
            self.strips = [p] * n
            nbytes = len(p.jpeg)
            self.last_area = 1.0
        else:
            rows = 0
            for a, b in runs:
                y0, y1 = a * self.strip, min(b * self.strip, h)
                end = y1 * pitch if y1 < h else len(data)
                sub = Frame(data[y0 * pitch:end], w, y1 - y0, pitch, frame.fmt, frame.t_capture, frame.capture_ms)
                p = Patch(seq, y0, y1 - y0, enc(sub))
                for i in range(a, b):
                    self.strips[i] = p
                nbytes += len(p.jpeg)
                rows += y1 - y0
            self.last_area = rows / h
        self.prev, self.key = data, key
        return tuple(self.strips), nbytes


def patches_since(snapshot, base: int) -> list:
    """The patches a viewer showing frame `base` needs, oldest first."""
    seen, out = set(), []
    for p in snapshot:
        if p.seq > base and id(p) not in seen:
            seen.add(id(p))
            out.append(p)
    out.sort(key=lambda p: p.seq)
    return out


def build_message(snapshot, base: int, seq: int, t_capture: float, capture_ms: float, encode_ms: float,
                  width: int, height: int, flags: int = 0) -> bytes:
    """Binary frame message for a viewer at `base`: a plain JPEG frame when one
    patch covers everything, else a patches message (see protocol.py)."""
    ps = patches_since(snapshot, base)
    if len(ps) == 1 and ps[0].y == 0 and ps[0].h == height:
        return pack_frame_header(seq, t_capture, capture_ms, encode_ms, width, height, flags, KIND_JPEG) + ps[0].jpeg
    parts = [pack_frame_header(seq, t_capture, capture_ms, encode_ms, width, height, flags, KIND_PATCHES),
             PATCH_HEAD.pack(base & 0xFFFFFFFF, len(ps))]
    parts += [PATCH_ENTRY.pack(p.y, p.h, len(p.jpeg)) for p in ps]
    parts += [p.jpeg for p in ps]
    return b"".join(parts)


def parse_patches(buf: bytes):
    """(base, [(y, h, jpeg), ...]) of a patches message body (after the 28-byte header)."""
    base, n = PATCH_HEAD.unpack_from(buf, 0)
    off = PATCH_HEAD.size
    entries = []
    for _ in range(n):
        entries.append(PATCH_ENTRY.unpack_from(buf, off))
        off += PATCH_ENTRY.size
    out = []
    for y, h, ln in entries:
        out.append((y, h, buf[off:off + ln]))
        off += ln
    return base, out
