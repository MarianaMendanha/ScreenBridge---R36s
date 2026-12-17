"""The friend's game picture on this console's screen (player 2 over Tailscale/LAN).

The friend's ScreenBridge already sends every viewer the same encoded frames
(it encodes once, whatever the number of viewers), so this console just asks
for them like the web page does ("start", then an "ack" per frame) and
decodes them with libjpeg-turbo straight into one BGRA buffer, which the menu
shows through an SDL texture. Patches (only the strips that changed) are
decoded into their rows; when one does not apply to the picture we have, we
ask for the whole picture again ("refresh").

No sound yet: the friend's console keeps playing it.
"""

from __future__ import annotations

import ctypes
import threading

from ..streaming.delta import parse_patches
from ..streaming.protocol import BASE_ALL, HEADER, KIND_JPEG, KIND_PATCHES, MAGIC

TJPF_BGRA = 8           # SDL's ARGB8888 is B, G, R, A in memory on these (little-endian) consoles
MAX_W, MAX_H = 1920, 1920


def _lib():
    from .thumbs import _turbojpeg
    lib = _turbojpeg()
    if lib is not None and not getattr(lib, "_sb_view", False):
        lib.tjDecompress2.restype = ctypes.c_int
        lib._sb_view = True
    return lib


def available() -> bool:
    return _lib() is not None


class FrameView:
    """Latest picture of the friend's game. feed() runs on the network thread;
    the menu's loop calls show(display) when `fresh` is set."""

    def __init__(self, lib=None):
        self.lib = lib if lib is not None else _lib()
        self.lock = threading.Lock()
        self.w = self.h = 0
        self.buf = bytearray()
        self.seq = -1           # last frame fully applied
        self.fresh = False
        self.frames = 0

    # -- decoding ------------------------------------------------------------------
    def _size(self, w: int, h: int) -> bool:
        if not (0 < w <= MAX_W and 0 < h <= MAX_H):
            return False
        if (w, h) != (self.w, self.h):
            self.w, self.h = w, h
            self.buf = bytearray(w * h * 4)
            self.seq = -1
        return True

    def _decode_into(self, jpeg: bytes, y: int, rows: int) -> bool:
        lib = self.lib
        if y < 0 or rows <= 0 or y + rows > self.h:
            return False
        hnd = lib.tjInitDecompress()
        if not hnd:
            return False
        try:
            jw, jh, ss, cs = ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
            if lib.tjDecompressHeader3(hnd, jpeg, len(jpeg), ctypes.byref(jw), ctypes.byref(jh),
                                       ctypes.byref(ss), ctypes.byref(cs)) != 0:
                return False
            if jw.value != self.w or jh.value != rows:
                return False
            pitch = self.w * 4
            arr = (ctypes.c_char * len(self.buf)).from_buffer(self.buf)
            dst = ctypes.addressof(arr) + y * pitch
            return lib.tjDecompress2(hnd, jpeg, len(jpeg), ctypes.c_void_p(dst), self.w, pitch, rows,
                                     TJPF_BGRA, 0) == 0
        finally:
            lib.tjDestroy(hnd)

    def feed(self, msg: bytes):
        """One binary message from the friend's console.
        Returns ("ack", seq, t_capture), ("refresh", seq, t_capture) or None (not a picture)."""
        if len(msg) < HEADER.size or msg[0] != MAGIC:
            return None
        magic, kind, flags, seq, tc, _c, _e, w, h = HEADER.unpack_from(msg)
        if kind not in (KIND_JPEG, KIND_PATCHES):
            return None  # sound and anything newer
        body = msg[HEADER.size:]
        with self.lock:
            if not self._size(w, h):
                return ("refresh", seq, tc)
            if kind == KIND_JPEG:
                ok = self._decode_into(body, 0, h)
            else:
                try:
                    base, parts = parse_patches(body)
                except Exception:  # noqa: BLE001 - a broken message: ask for the whole picture
                    return ("refresh", seq, tc)
                if base != BASE_ALL and base != self.seq:
                    return ("refresh", seq, tc)
                ok = all(self._decode_into(jpeg, y, rows) for y, rows, jpeg in parts)
            if not ok:
                self.seq = -1
                return ("refresh", seq, tc)
            self.seq = seq
            self.fresh = True
            self.frames += 1
        return ("ack", seq, tc)

    def show(self, display) -> None:
        with self.lock:
            if self.w:
                display.show_frame(self.buf, self.w, self.h)
            self.fresh = False
