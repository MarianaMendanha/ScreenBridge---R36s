"""Small covers for the menu's game list: SDL2_image when the system has it (ArchR does: the
emulators use it), else PNG in pure Python and JPEG with libturbojpeg.

A cover is decoded once, shrunk to the list's box and kept as raw BGRA under
~/.cache/screenbridge/covers/, so the next time the list opens it costs a file read. Decoding
runs in a background thread (a 500x700 PNG takes ~1 s on the console's CPU in
pure Python; a JPEG ~20 ms with libturbojpeg's 1/8 scaling).
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import struct
import threading
import zlib
from pathlib import Path

from ..library import CACHE_DIR as _CACHE

CACHE_DIR = _CACHE / "covers"
MAX_FILE = 16 << 20
MAX_PIXELS = 4096 * 4096


class Thumb:
    """BGRA rows of exactly w x h (letterboxed onto bg)."""

    def __init__(self, w: int, h: int, rows: list):
        self.w, self.h, self.rows = w, h, rows


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def decode_png(data: bytes):
    """(w, h, rows of RGBA bytes) for 8-bit, non-interlaced PNGs (grey, RGB, palette,
    grey+alpha, RGBA); palette PNGs of 1/2/4 bits too. None for anything else."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, idat, plte, trns, hdr = 8, [], b"", b"", None
    while pos + 8 <= len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if kind == b"IHDR":
            hdr = struct.unpack(">IIBBBBB", body)
        elif kind == b"PLTE":
            plte = body
        elif kind == b"tRNS":
            trns = body
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if not hdr:
        return None
    w, h, depth, ctype, _c, _f, interlace = hdr
    if interlace or w * h > MAX_PIXELS or w == 0 or h == 0:
        return None
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype)
    if channels is None or (depth != 8 and not (ctype == 3 and depth in (1, 2, 4))):
        return None
    raw = zlib.decompress(b"".join(idat))
    bpp = max(1, channels * depth // 8)
    stride = (w * channels * depth + 7) // 8
    prev = bytearray(stride)
    out = []
    pal = None
    if ctype == 3:
        pal = [bytes(plte[i * 3:i * 3 + 3]) + bytes([trns[i] if i < len(trns) else 255])
               for i in range(len(plte) // 3)]
        pal += [b"\0\0\0\xff"] * (256 - len(pal))
    for y in range(h):
        o = y * (stride + 1)
        f, line = raw[o], bytearray(raw[o + 1:o + 1 + stride])
        if f == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif f == 2:
            line = bytearray((a + b) & 255 for a, b in zip(line, prev))
        elif f == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif f == 4:
            for i in range(stride):
                if i >= bpp:
                    line[i] = (line[i] + _paeth(line[i - bpp], prev[i], prev[i - bpp])) & 255
                else:
                    line[i] = (line[i] + prev[i]) & 255
        prev = line
        out.append(line)
    rows = []
    for line in out:
        if ctype == 6:
            rows.append(bytes(line))
        elif ctype == 2:
            rgba = bytearray(w * 4)
            rgba[0::4], rgba[1::4], rgba[2::4], rgba[3::4] = line[0::3], line[1::3], line[2::3], b"\xff" * w
            rows.append(bytes(rgba))
        elif ctype == 0:
            rgba = bytearray(w * 4)
            rgba[0::4] = rgba[1::4] = rgba[2::4] = line
            rgba[3::4] = b"\xff" * w
            rows.append(bytes(rgba))
        elif ctype == 4:
            rgba = bytearray(w * 4)
            rgba[0::4] = rgba[1::4] = rgba[2::4] = line[0::2]
            rgba[3::4] = line[1::2]
            rows.append(bytes(rgba))
        else:  # palette
            if depth == 8:
                idx = line
            else:
                per, mask = 8 // depth, (1 << depth) - 1
                idx = [(line[i // per] >> (8 - depth * (i % per + 1))) & mask for i in range(w)]
            rows.append(b"".join(pal[i] for i in idx[:w]))
    return w, h, rows


# -- SDL2_image (C, fast; on the console a 512x460 RGB PNG takes ~4-8 s in pure Python) ---
class _Surface(ctypes.Structure):
    _fields_ = [("flags", ctypes.c_uint32), ("format", ctypes.c_void_p), ("w", ctypes.c_int),
                ("h", ctypes.c_int), ("pitch", ctypes.c_int), ("pixels", ctypes.c_void_p)]


SDL_PIXELFORMAT_RGBA32 = 0x16762004  # ABGR8888 = bytes R, G, B, A on little endian
_img = None


def _sdl_image():
    global _img
    if _img is None:
        import ctypes.util
        import sys as _sys
        _img = False
        if _sys.byteorder != "little":
            return None
        names = [ctypes.util.find_library("SDL2_image"), "libSDL2_image-2.0.so.0", "libSDL2_image.so"]
        sdl_names = [ctypes.util.find_library("SDL2"), "libSDL2-2.0.so.0", "libSDL2.so"]
        img = sdl = None
        for n in filter(None, sdl_names):
            try:
                sdl = ctypes.CDLL(n)
                break
            except OSError:
                continue
        for n in filter(None, names):
            try:
                img = ctypes.CDLL(n)
                break
            except OSError:
                continue
        if img is None or sdl is None:
            return None
        img.IMG_Load.restype = ctypes.POINTER(_Surface)
        img.IMG_Load.argtypes = [ctypes.c_char_p]
        sdl.SDL_ConvertSurfaceFormat.restype = ctypes.POINTER(_Surface)
        sdl.SDL_ConvertSurfaceFormat.argtypes = [ctypes.POINTER(_Surface), ctypes.c_uint32, ctypes.c_uint32]
        sdl.SDL_FreeSurface.argtypes = [ctypes.POINTER(_Surface)]
        _img = (img, sdl)
    return _img or None


def decode_sdl(path: str):
    """(w, h, rows of RGBA bytes) through SDL2_image, None when it is missing or fails."""
    libs = _sdl_image()
    if not libs:
        return None
    img, sdl = libs
    with _tj_lock:
        surf = img.IMG_Load(path.encode())
        if not surf:
            return None
        try:
            conv = sdl.SDL_ConvertSurfaceFormat(surf, SDL_PIXELFORMAT_RGBA32, 0)
        finally:
            sdl.SDL_FreeSurface(surf)
        if not conv:
            return None
        try:
            c = conv.contents
            w, h, pitch = c.w, c.h, c.pitch
            if w <= 0 or h <= 0 or w * h > MAX_PIXELS:
                return None
            raw = ctypes.string_at(c.pixels, pitch * h)
        finally:
            sdl.SDL_FreeSurface(conv)
    return w, h, [raw[y * pitch:y * pitch + w * 4] for y in range(h)]


# -- JPEG through libturbojpeg (shipped for the encoder) -------------------------------
_tj = None
_tj_lock = threading.Lock()


def _turbojpeg():
    global _tj
    if _tj is None:
        from ..streaming.encoder import TurboJpegEncoder
        import ctypes.util
        lib = None
        found = ctypes.util.find_library("turbojpeg")
        for cand in ([found] if found else []) + TurboJpegEncoder.CANDIDATES + TurboJpegEncoder.bundled():
            try:
                lib = ctypes.CDLL(cand)
                break
            except OSError:
                continue
        if lib is None:
            _tj = False
            return None
        lib.tjInitDecompress.restype = ctypes.c_void_p
        lib.tjDecompressHeader3.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_ulong] + \
            [ctypes.POINTER(ctypes.c_int)] * 4
        lib.tjDecompress2.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_ulong, ctypes.c_void_p,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lib.tjDestroy.argtypes = [ctypes.c_void_p]
        _tj = lib
    return _tj or None


def decode_jpeg(data: bytes, want_w: int, want_h: int):
    """(w, h, rows of RGBA bytes), decoded at the smallest 1/8..1 scale still >= the box."""
    lib = _turbojpeg()
    if lib is None:
        return None
    with _tj_lock:
        hnd = lib.tjInitDecompress()
        if not hnd:
            return None
        try:
            w, h, ss, cs = ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
            if lib.tjDecompressHeader3(hnd, data, len(data), ctypes.byref(w), ctypes.byref(h),
                                       ctypes.byref(ss), ctypes.byref(cs)) != 0:
                return None
            if w.value * h.value > MAX_PIXELS:
                return None
            sw, sh = w.value, h.value
            for num in (1, 2, 4, 8):  # 1/8, 2/8, 4/8, 8/8
                tw, th = (w.value * num + 7) // 8, (h.value * num + 7) // 8
                if tw >= want_w and th >= want_h or num == 8:
                    sw, sh = tw, th
                    break
            buf = ctypes.create_string_buffer(sw * sh * 4)
            TJPF_RGBA = 7
            if lib.tjDecompress2(hnd, data, len(data), buf, sw, sw * 4, sh, TJPF_RGBA, 0) != 0:
                return None
            raw = buf.raw
            return sw, sh, [raw[y * sw * 4:(y + 1) * sw * 4] for y in range(sh)]
        finally:
            lib.tjDestroy(hnd)


def fit(img, box_w: int, box_h: int, bg, cover: bool = False) -> Thumb:
    """Shrink (nearest, alpha over bg) into box_w x box_h, centred; BGRA rows. cover: fill the
    box (the middle is kept, the rest cut off; smaller pictures grow), for profile pictures."""
    w, h, rows = img
    if cover and w and h:
        side = min(w, h)
        x0, y0 = (w - side) // 2, (h - side) // 2
        rows = [r[x0 * 4:(x0 + side) * 4] for r in rows[y0:y0 + side]]
        w = h = side
        img = (w, h, rows)
        s = min(box_w / w, box_h / h)
        tw, th = max(1, int(w * s)), max(1, int(h * s))
        x0, y0 = (box_w - tw) // 2, (box_h - th) // 2
        br, bgc, bb = bg
        bg_px = bytes((bb, bgc, br, 255))
        xs = [min(w - 1, int((x + 0.5) * w / tw)) for x in range(tw)]
        return _scale(rows, w, h, xs, tw, th, x0, y0, box_w, box_h, bg, bg_px)

    s = min(box_w / w, box_h / h, 1.0) if w and h else 1.0
    tw, th = max(1, int(w * s)), max(1, int(h * s))
    x0, y0 = (box_w - tw) // 2, (box_h - th) // 2
    br, bgc, bb = bg
    bg_px = bytes((bb, bgc, br, 255))
    xs = [min(w - 1, int((x + 0.5) * w / tw)) for x in range(tw)]
    return _scale(rows, w, h, xs, tw, th, x0, y0, box_w, box_h, bg, bg_px)


def _scale(rows, w, h, xs, tw, th, x0, y0, box_w, box_h, bg, bg_px) -> Thumb:
    br, bgc, bb = bg
    out = []
    for y in range(box_h):
        if y < y0 or y >= y0 + th:
            out.append(bg_px * box_w)
            continue
        src = rows[min(h - 1, int((y - y0 + 0.5) * h / th))]
        line = bytearray(bg_px * box_w)
        for i, sx in enumerate(xs):
            o = sx * 4
            r, g, b, a = src[o], src[o + 1], src[o + 2], src[o + 3]
            if a < 255:
                r = (r * a + br * (255 - a)) // 255
                g = (g * a + bgc * (255 - a)) // 255
                b = (b * a + bb * (255 - a)) // 255
            d = (x0 + i) * 4
            line[d:d + 4] = bytes((b, g, r, 255))
        out.append(bytes(line))
    return Thumb(box_w, box_h, out)


def _key(path: str, w: int, h: int, bg) -> str:
    st = os.stat(path)
    return hashlib.sha1(f"{path}|{st.st_size}|{st.st_mtime_ns}|{w}x{h}|{bg}".encode()).hexdigest()[:20]


def load(path: str, w: int, h: int, bg, cache_dir: Path = CACHE_DIR, cover: bool = False):
    """The cover at `path` as a Thumb, from the cache or decoded now; None if unreadable."""
    try:
        key = _key(path, w, h, bg)
    except OSError:
        return None
    cached = cache_dir / (key + ".bgra")
    try:
        raw = cached.read_bytes()
        if len(raw) == w * h * 4:
            return Thumb(w, h, [raw[y * w * 4:(y + 1) * w * 4] for y in range(h)])
    except OSError:
        pass
    try:
        if os.path.getsize(path) > MAX_FILE:
            return None
        data = Path(path).read_bytes()
    except OSError:
        return None
    jpeg = data[:2] == b"\xff\xd8"
    img = None
    try:
        if jpeg:
            img = decode_jpeg(data, w, h)  # scaled while decoding: faster than SDL2_image here
        if img is None:
            img = decode_sdl(path)
        if img is None and not jpeg:
            img = decode_png(data)
    except (zlib.error, struct.error, IndexError, ValueError, OSError):
        img = None
    if not img:
        return None
    t = fit(img, w, h, bg, cover)
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = cached.with_suffix(".tmp")
        tmp.write_bytes(b"".join(t.rows))
        os.replace(tmp, cached)
    except OSError:
        pass
    return t


class Loader:
    """Decodes covers one at a time in the background; get() never blocks."""

    def __init__(self, w: int, h: int, on_ready=None):
        self.w, self.h, self.on_ready = w, h, on_ready
        self.done: dict = {}
        self.queue: list = []
        self.lock = threading.Lock()
        self.busy = False

    def get(self, path: str, bg):
        if not path:
            return None
        key = (path, tuple(bg))
        with self.lock:
            if key in self.done:
                return self.done[key]
            if key not in self.queue:
                self.queue.insert(0, key)  # newest request first: what is on screen now
                del self.queue[24:]
            if not self.busy:
                self.busy = True
                threading.Thread(target=self._work, daemon=True).start()
        return None

    def _work(self):
        while True:
            with self.lock:
                if not self.queue:
                    self.busy = False
                    return
                key = self.queue.pop(0)
            t = load(key[0], self.w, self.h, key[1])
            with self.lock:
                self.done[key] = t
            if self.on_ready:
                self.on_ready()
