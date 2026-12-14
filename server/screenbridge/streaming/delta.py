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

import ctypes
import struct

from ..capture.base import Frame
from .protocol import KIND_JPEG, KIND_PATCHES, pack_frame_header

STRIP = 16
PATCH_HEAD = struct.Struct("<IH")      # base seq, patch count
PATCH_ENTRY = struct.Struct("<HHI")    # y, height, JPEG length


def _load_memcmp():
    """libc memcmp: compares two strips where they lie, without copying them
    (slicing bytes copies both strips first: 2.4 MB per 640x480 frame)."""
    for name in (None, "libc.so.6", "libc.dylib", "msvcrt"):
        try:
            fn = ctypes.CDLL(name).memcmp
        except (OSError, AttributeError, TypeError):
            continue
        fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
        fn.restype = ctypes.c_int
        return fn
    return None


_memcmp = _load_memcmp()


def _address(buf: bytes) -> int:
    return ctypes.cast(ctypes.c_char_p(buf), ctypes.c_void_p).value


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

    def encode(self, frame: Frame, seq: int, enc, enabled: bool = True, align=None):
        """Encode `frame` as frame number `seq` with enc(Frame) -> JPEG bytes.

        `align(y0, y1, height)`, when given, may widen a run of changed rows
        (for the hardware encoder, which wants a few fixed heights); it must
        return strip-aligned (y0, y1) covering the run. The extra rows are
        the current picture, so drawing them changes nothing on the viewer.

        Returns (patches snapshot, encoded bytes) or None when nothing changed.
        """
        data = frame.data if isinstance(frame.data, bytes) else bytes(frame.data)
        w, h, pitch = frame.width, frame.height, frame.pitch
        key = (w, h, pitch, frame.fmt)
        n = (h + self.strip - 1) // self.strip
        full = not enabled or self.prev is None or key != self.key or len(self.strips) != n
        runs = []
        if not full:
            changed = self._changed(data, self.prev, n, h, pitch)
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
            elif align is not None:
                runs = self._aligned(runs, align, h, n)
                if runs is None:
                    full = True
        nbytes = 0
        if full:
            p = Patch(seq, 0, h, enc(frame))
            self.strips = [p] * n
            nbytes = len(p.jpeg)
            self.last_area = 1.0
        else:
            rows = 0
            view = memoryview(data)
            for a, b in runs:
                y0, y1 = a * self.strip, min(b * self.strip, h)
                start, end = y0 * pitch, (y1 * pitch if y1 < h else len(data))
                # a view, not a copy: the encoder reads these rows where they are
                sub = Frame(view[start:end], w, y1 - y0, pitch, frame.fmt, frame.t_capture, frame.capture_ms,
                            src=data, src_off=start)
                p = Patch(seq, y0, y1 - y0, enc(sub))
                for i in range(a, b):
                    self.strips[i] = p
                nbytes += len(p.jpeg)
                rows += y1 - y0
            self.last_area = rows / h
        self.prev, self.key = data, key
        return tuple(self.strips), nbytes

    def _changed(self, data: bytes, prev: bytes, n: int, h: int, pitch: int) -> list:
        s = self.strip
        changed = []
        if _memcmp is not None and len(data) == len(prev):
            pa, pb = _address(data), _address(prev)
            for i in range(n):
                a = i * s * pitch
                b = min((i + 1) * s, h) * pitch if i < n - 1 else len(data)
                if _memcmp(pa + a, pb + a, b - a):
                    changed.append(i)
            return changed
        for i in range(n):
            a = i * s * pitch
            b = min((i + 1) * s, h) * pitch if i < n - 1 else len(data)
            if data[a:b] != prev[a:b]:
                changed.append(i)
        return changed

    def _aligned(self, runs: list, align, h: int, n: int):
        """Runs widened by `align` (strip units), overlapping ones merged.
        None when they end up covering the whole frame."""
        s = self.strip
        wide = []
        for a, b in runs:
            y0, y1 = align(a * s, min(b * s, h), h)
            a2, b2 = max(0, y0 // s), min(n, (y1 + s - 1) // s)
            wide.append((min(a, a2), max(b, b2)))  # never less than what changed
        out = []
        for a, b in sorted(wide):
            if out and a <= out[-1][1]:
                out[-1] = (out[-1][0], max(out[-1][1], b))
            else:
                out.append((a, b))
        if len(out) == 1 and out[0] == (0, n):
            return None
        return out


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
