"""Software renderer for the on-console menu: a BGRA byte buffer, rectangles,
anti-aliased bitmap text and QR codes. Every primitive works on whole rows
(bytes slicing), so even the Cortex-A35 redraws a screen in a few ms."""

from __future__ import annotations

import base64
import math
import struct
import zlib
from functools import lru_cache

from .font_data import DATA


class Font:
    def __init__(self, size: int):
        raw = zlib.decompress(base64.b64decode("".join(DATA[size])))
        self.size, self.height, n = struct.unpack_from("<HHH", raw)
        off = 6
        self.glyphs = {}
        for _ in range(n):
            cp, w, adv = struct.unpack_from("<HBB", raw, off)
            off += 4
            self.glyphs[chr(cp)] = (w, adv, raw[off:off + w * self.height])
            off += w * self.height
        self.fallback = self.glyphs["?"]

    def width(self, text: str) -> int:
        return sum(self.glyphs.get(c, self.fallback)[1] for c in text)

    def fit(self, text: str, max_w: int) -> str:
        if self.width(text) <= max_w:
            return text
        while text and self.width(text + "…") > max_w:
            text = text[:-1]
        return text + "…"


FONTS: dict[int, Font] = {}


def font(size: int) -> Font:
    if size not in FONTS:
        FONTS[size] = Font(size)
    return FONTS[size]


def px(rgb) -> bytes:
    r, g, b = rgb
    return bytes((b, g, r, 255))


def _mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


@lru_cache(maxsize=8)
def _wallpaper(w: int, h: int, bg: tuple, accent: tuple) -> bytes:
    """Soft colour field: a vertical wash plus two accent blooms. Cached per theme."""
    buf = bytearray(w * h * 4)
    step = 4
    for y in range(0, h, step):
        ty = y / max(1, h - 1)
        base = _mix(bg, accent, 0.05 + 0.06 * (1 - ty))
        row = bytearray()
        for x in range(0, w, step):
            tx = x / max(1, w - 1)
            k = math.exp(-((tx - 0.12) ** 2 + (ty - 0.08) ** 2) / 0.06) * 0.42
            k += math.exp(-((tx - 0.92) ** 2 + (ty - 0.88) ** 2) / 0.08) * 0.32
            col = px(_mix(base, accent, min(0.5, k)))
            row += col * step
        band = bytes(row[:w * 4])
        for dy in range(step):
            yy = y + dy
            if yy < h:
                buf[yy * w * 4:(yy + 1) * w * 4] = band
    return bytes(buf)


@lru_cache(maxsize=512)
def _text_rows(text: str, size: int, fg: tuple, bg: tuple):
    f = font(size)
    pal = [px(tuple(round(bg[i] + (fg[i] - bg[i]) * a / 255) for i in range(3))) for a in range(256)]
    w = f.width(text)
    rows = []
    glyphs = [f.glyphs.get(c, f.fallback) for c in text]
    for y in range(f.height):
        parts = []
        for gw, adv, alpha in glyphs:
            line = alpha[y * gw:(y + 1) * gw]
            parts.append(b"".join(pal[a] for a in line))
            if adv > gw:
                parts.append(pal[0] * (adv - gw))
        rows.append(b"".join(parts))
    return w, f.height, rows


class Canvas:
    def __init__(self, w: int = 640, h: int = 480):
        self.w, self.h = w, h
        self.pitch = w * 4
        self.buf = bytearray(self.pitch * h)

    def fill(self, rgb):
        self.buf[:] = px(rgb) * (self.w * self.h)

    def wallpaper(self, bg, accent) -> None:
        self.buf[:] = _wallpaper(self.w, self.h, tuple(bg), tuple(accent))

    def rect(self, x: int, y: int, w: int, h: int, rgb) -> None:
        x0, y0, x1, y1 = max(0, x), max(0, y), min(self.w, x + w), min(self.h, y + h)
        if x1 <= x0 or y1 <= y0:
            return
        row = px(rgb) * (x1 - x0)
        for yy in range(y0, y1):
            o = yy * self.pitch + x0 * 4
            self.buf[o:o + len(row)] = row

    def round_rect(self, x, y, w, h, rgb, r=8, lift=True):
        # Offset copy reads as a raised card. Highlight sits on the top rim.
        if lift and w > 16 and h > 16:
            sh = tuple(max(0, int(c * 0.40)) for c in rgb)
            self.round_rect(x + 2, y + 3, w, h, sh, r, lift=False)
        self.rect(x + r, y, w - 2 * r, h, rgb)
        for i in range(r):
            # quarter-circle insets for the side strips
            dy = r - i
            inset = r - int((r * r - dy * dy) ** 0.5)
            self.rect(x + inset, y + i, r - inset, 1, rgb)
            self.rect(x + w - r, y + i, r - inset, 1, rgb)
            self.rect(x + inset, y + h - 1 - i, r - inset, 1, rgb)
            self.rect(x + w - r, y + h - 1 - i, r - inset, 1, rgb)
        self.rect(x, y + r, r, h - 2 * r, rgb)
        self.rect(x + w - r, y + r, r, h - 2 * r, rgb)
        if lift and h > 14 and w > 2 * r + 4:
            hi = tuple(min(255, c + int((255 - c) * 0.34)) for c in rgb)
            self.rect(x + r, y + 1, w - 2 * r, 2, hi)

    def text(self, x: int, y: int, text: str, size: int, fg, bg, max_w: int | None = None, align="left") -> int:
        """Draw onto whatever is already there, so letters sit on a card or on the wallpaper."""
        if not text:
            return 0
        f = font(size)
        if max_w:
            text = f.fit(text, max_w)
        glyphs = [f.glyphs.get(c, f.fallback) for c in text]
        w = sum(g[1] for g in glyphs)
        if align == "center":
            x -= w // 2
        elif align == "right":
            x -= w
        fr, fg_, fb = fg
        for gy in range(f.height):
            yy = y + gy
            if not 0 <= yy < self.h:
                continue
            xcur = x
            for gw, adv, alpha in glyphs:
                line = alpha[gy * gw:(gy + 1) * gw]
                for i, a in enumerate(line):
                    if a < 8:
                        continue
                    xx = xcur + i
                    if not 0 <= xx < self.w:
                        continue
                    o = yy * self.pitch + xx * 4
                    inv = 255 - a
                    self.buf[o] = (fb * a + self.buf[o] * inv) // 255
                    self.buf[o + 1] = (fg_ * a + self.buf[o + 1] * inv) // 255
                    self.buf[o + 2] = (fr * a + self.buf[o + 2] * inv) // 255
                xcur += adv
        return w

    def blit(self, x: int, y: int, rows) -> None:
        """Copy pre-rendered BGRA rows (e.g. the logo) at x, y."""
        for i, row in enumerate(rows):
            yy = y + i
            if 0 <= yy < self.h and 0 <= x and x + len(row) // 4 <= self.w:
                o = yy * self.pitch + x * 4
                self.buf[o:o + len(row)] = row

    def qr(self, x: int, y: int, size: int, modules, dark=(0, 0, 0), light=(255, 255, 255), quiet: int = 2) -> int:
        """Draw a QR code as large as fits a size x size box, centred in it.

        Modules are whole pixels (sharp for phone cameras); the white square
        includes a `quiet`-module margin. Returns the side of the white square.
        """
        n = len(modules)
        scale = max(1, size // (n + 2 * quiet))
        total = scale * (n + 2 * quiet)
        x += (size - total) // 2
        y += (size - total) // 2
        self.rect(x, y, total, total, light)
        dk = px(dark) * scale
        for my, line in enumerate(modules):
            row = bytearray(px(light) * (scale * n))
            for mx, v in enumerate(line):
                if v:
                    row[mx * scale * 4:(mx + 1) * scale * 4] = dk
            for k in range(scale):
                yy = y + (quiet + my) * scale + k
                o = yy * self.pitch + (x + quiet * scale) * 4
                self.buf[o:o + len(row)] = row
        return total

    def to_png(self, path: str) -> None:  # dev/doc screenshots only (needs Pillow)
        from PIL import Image
        Image.frombuffer("RGB", (self.w, self.h), bytes(self.buf), "raw", "BGRX", self.pitch, 1).save(path)
