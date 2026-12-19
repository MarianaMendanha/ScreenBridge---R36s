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


def mix(a, b, t):
    """Linear blend of two RGB tuples. `t` is 0 at `a` and 1 at `b`."""
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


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


_mix = mix


@lru_cache(maxsize=4)
def _bloom(w: int, h: int, light: bool) -> tuple:
    """The wallpaper's accent blooms (how much accent, per 4x4 block): the same for every theme,
    so the exponentials are computed once and a new theme only blends colours."""
    step = 4
    out = []
    for y in range(0, h, step):
        ty = y / max(1, h - 1)
        row = []
        for x in range(0, w, step):
            tx = x / max(1, w - 1)
            k = math.exp(-((tx - 0.12) ** 2 + (ty - 0.08) ** 2) / 0.06) * (0.50 if light else 0.42)
            k += math.exp(-((tx - 0.92) ** 2 + (ty - 0.88) ** 2) / 0.08) * (0.38 if light else 0.32)
            if light:
                k += math.exp(-((tx - 0.78) ** 2 + (ty - 0.16) ** 2) / 0.07) * 0.22
            row.append(k)
        out.append((ty, tuple(row)))
    return tuple(out)


@lru_cache(maxsize=8)
def _wallpaper(w: int, h: int, bg: tuple, accent: tuple) -> bytes:
    """Flat colour field: a vertical wash plus accent blooms. Light themes get a
    stronger wash so the page is not a white slab. Cached per theme."""
    light = (bg[0] + bg[1] + bg[2]) / 3 > 180
    buf = bytearray(w * h * 4)
    step = 4
    ar, ag, ab = accent
    y = 0
    for ty, ks in _bloom(w, h, light):
        if light:
            base = _mix(bg, accent, 0.08 + 0.18 * (1 - ty))
            cap = 0.58
        else:
            base = _mix(bg, accent, 0.05 + 0.06 * (1 - ty))
            cap = 0.50
        br, bgg, bb = base
        dr, dg, db = ar - br, ag - bgg, ab - bb
        row = bytearray()
        for k in ks:
            t = min(cap, k)   # the same sums as mix(), inlined
            row += bytes((int(bb + db * t), int(bgg + dg * t), int(br + dr * t), 255)) * step
        band = bytes(row[:w * 4])
        for dy in range(step):
            yy = y + dy
            if yy < h:
                buf[yy * w * 4:(yy + 1) * w * 4] = band
        y += step
    return bytes(buf)


@lru_cache(maxsize=1024)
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

    def _blend_px(self, x: int, y: int, rgb, a: int) -> None:
        if a <= 0 or not (0 <= x < self.w and 0 <= y < self.h):
            return
        o = y * self.pitch + x * 4
        if a >= 255:
            self.buf[o:o + 4] = px(rgb)
            return
        inv = 255 - a
        br, bg, bb = rgb
        self.buf[o] = (bb * a + self.buf[o] * inv) // 255
        self.buf[o + 1] = (bg * a + self.buf[o + 1] * inv) // 255
        self.buf[o + 2] = (br * a + self.buf[o + 2] * inv) // 255

    def round_rect(self, x, y, w, h, rgb, r=8):
        """Flat rounded rectangle. Corners are supersampled so the curve is smooth."""
        r = int(r)
        if r < 1 or w < 2 or h < 2:
            self.rect(x, y, w, h, rgb)
            return
        r = min(r, w // 2, h // 2)
        self.rect(x + r, y, w - 2 * r, h, rgb)
        if h > 2 * r:
            self.rect(x, y + r, r, h - 2 * r, rgb)
            self.rect(x + w - r, y + r, r, h - 2 * r, rgb)
        # Soft edge, about two pixels wide, so the curve does not stair-step.
        for ox, oy, cx, cy in (
            (x, y, x + r, y + r),
            (x + w - r, y, x + w - r, y + r),
            (x, y + h - r, x + r, y + h - r),
            (x + w - r, y + h - r, x + w - r, y + h - r),
        ):
            for py in range(oy, oy + r):
                if not 0 <= py < self.h:
                    continue
                for px in range(ox, ox + r):
                    if not 0 <= px < self.w:
                        continue
                    dx = (px + 0.5) - cx
                    dy = (py + 0.5) - cy
                    dist = math.hypot(dx, dy)
                    t = (r + 1.0 - dist) / 2.0
                    if t <= 0:
                        continue
                    self._blend_px(px, py, rgb, 255 if t >= 1 else int(t * 255))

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

    def stamp(self, x: int, y: int, text: str, size: int, fg, bg, align="left") -> int:
        """Cached opaque glyphs. `bg` is painted behind the letters, so it has to match
        the flat colour already there. Much faster than `text` on the console."""
        if not text:
            return 0
        w, _h, rows = _text_rows(text, size, tuple(fg), tuple(bg))
        if align == "center":
            x -= w // 2
        elif align == "right":
            x -= w
        self.blit(int(x), int(y), rows)
        return w

    def blit(self, x: int, y: int, rows) -> None:
        """Copy pre-rendered BGRA rows (e.g. the logo) at x, y."""
        for i, row in enumerate(rows):
            yy = y + i
            if 0 <= yy < self.h and 0 <= x and x + len(row) // 4 <= self.w:
                o = yy * self.pitch + x * 4
                self.buf[o:o + len(row)] = row

    def blit_box(self, dx, dy, src, sx=0, sy=0, w=None, h=None, clip=None) -> None:
        """Copy a rectangle from another canvas, 1:1. `clip` is (x, y, w, h) on this canvas."""
        if w is None:
            w = src.w
        if h is None:
            h = src.h
        if w <= 0 or h <= 0:
            return
        x0, y0, x1, y1 = dx, dy, dx + w, dy + h
        if clip:
            cx, cy, cw, ch = clip
            x0, y0 = max(x0, cx), max(y0, cy)
            x1, y1 = min(x1, cx + cw), min(y1, cy + ch)
        x0, y0 = max(x0, 0), max(y0, 0)
        x1, y1 = min(x1, self.w), min(y1, self.h)
        if x1 <= x0 or y1 <= y0:
            return
        sx0, sy0 = sx + (x0 - dx), sy + (y0 - dy)
        bw = min(x1 - x0, src.w - sx0)
        bh = min(y1 - y0, src.h - sy0)
        if bw <= 0 or bh <= 0 or sx0 < 0 or sy0 < 0:
            return
        row_b = bw * 4
        for row in range(bh):
            s = (sy0 + row) * src.pitch + sx0 * 4
            d = (y0 + row) * self.pitch + x0 * 4
            self.buf[d:d + row_b] = src.buf[s:s + row_b]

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
