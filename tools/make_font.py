"""Generate server/screenbridge/console_ui/font_data.py (dev-time only).

Glyphs come from Aileron Regular (Sora Sagano, CC0 1.0), bundled with Pillow
>= 10.1 as ImageFont.load_default(). That copy only has ASCII, so accented
letters are composed here (base letter + accent built from Aileron's own `,
^, ~, . and , glyphs) and a few symbols (● ○ ✓ ✗ • … – — ° ·) are drawn.
"""
import base64
import struct
import unicodedata
import zlib
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

ACCENTED = "áàâãäéèêëíìîïóòôõöúùûüçñÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇÑ"
SYMBOLS = "●○✓✗•…–—°·"
CHARS = "".join(chr(c) for c in range(32, 127)) + ACCENTED + SYMBOLS
SIZES = (14, 16, 20, 30)  # 14: the compact footer
OUT = Path(__file__).resolve().parents[1] / "server/screenbridge/console_ui/font_data.py"


def glyph(f, ch, h):
    adv = max(1, round(f.getlength(ch)))
    im = Image.new("L", (adv + 6, h), 0)
    ImageDraw.Draw(im).text((0, 0), ch, font=f, fill=255)
    return im, adv


def bbox_rows(im):
    b = im.getbbox()
    return b if b else (0, 0, im.width, 0)


def mark_image(f, mark, h):
    """Accent mark cropped to its ink."""
    if mark in ("̀", "́"):   # grave/acute drawn: Aileron's ` is 2-3 px at menu sizes, too faint to read
        s = f.size
        big = 4
        w, hh = max(4, round(s * 0.26)), max(4, round(s * 0.26))
        im = Image.new("L", (w * big, hh * big), 0)
        lw = max(2, round(s / 9)) * big
        pts = [(w * big * 0.85, lw / 2), (w * big * 0.2, hh * big - lw / 2)]
        if mark == "̀":
            pts = [(w * big - x, y) for x, y in pts]
        ImageDraw.Draw(im).line(pts, fill=255, width=lw)
        return im.resize((w, hh), Image.LANCZOS)
    src = {"̀": "`", "́": "`", "̂": "^", "̃": "~", "̈": ".", "̧": ","}[mark]
    im, _ = glyph(f, src, h)
    im = im.crop(im.getbbox())
    if mark == "́":
        im = ImageOps.mirror(im)  # acute = mirrored grave
    if mark == "̈":  # two dots
        w = im.width
        two = Image.new("L", (w * 3, im.height), 0)
        two.paste(im, (0, 0))
        two.paste(im, (w * 2, 0))
        im = two
    if mark == "̂":  # circumflex/tilde look better a bit flatter
        im = im.resize((im.width, max(2, int(im.height * 0.7))))
    return im


def compose(f, ch, h):
    base, mark = unicodedata.normalize("NFD", ch)[:2]
    im, adv = glyph(f, base, h)
    m = mark_image(f, mark, h)
    bx0, by0, bx1, by1 = bbox_rows(im)
    cx = (bx0 + bx1) // 2
    if mark == "̧":  # cedilla below
        y = by1 - 1
    else:
        gap = max(1, h // 14)
        y = max(0, by0 - gap - m.height)
        if base in "iI":  # drop the dot of i
            im = Image.new("L", im.size, 0)
            ImageDraw.Draw(im).text((0, 0), "l" if base == "i" else "I", font=f, fill=255)
            if base == "i":
                # shorten "l" to x-height
                xh = bbox_rows(glyph(f, "x", h)[0])[1]
                ImageDraw.Draw(im).rectangle((0, 0, im.width, xh - 1), fill=0)
                bx0, by0, bx1, by1 = bbox_rows(im)
                y = max(0, by0 - gap - m.height)
    canvas = im.copy()
    layer = Image.new("L", im.size, 0)
    layer.paste(m, (cx - m.width // 2, y))
    return ImageChops.lighter(canvas, layer), adv


def symbol(f, ch, h):
    asc, _ = f.getmetrics()
    s = f.size
    adv = {"…": int(s * 0.9), "—": int(s * 0.9), "–": int(s * 0.55)}.get(ch, int(s * 0.6))
    big = 4
    im = Image.new("L", (adv * big, h * big), 0)
    d = ImageDraw.Draw(im)
    xh = bbox_rows(glyph(f, "x", h)[0])[1]
    mid = (xh + asc) / 2 * big
    r = s * 0.24 * big
    cx = adv * big / 2
    lw = max(1, round(s / 12)) * big
    if ch in "●○":
        d.ellipse((cx - r, mid - r, cx + r, mid + r), fill=255 if ch == "●" else None, outline=255, width=lw)
    elif ch == "•":
        d.ellipse((cx - r * .5, mid - r * .5, cx + r * .5, mid + r * .5), fill=255)
    elif ch == "·":
        d.ellipse((cx - r * .3, mid - r * .3, cx + r * .3, mid + r * .3), fill=255)
    elif ch == "✓":
        d.line([(cx - r, mid), (cx - r * .3, mid + r * .8), (cx + r * 1.1, mid - r * 1.1)], fill=255, width=lw, joint="curve")
    elif ch == "✗":
        d.line([(cx - r, mid - r), (cx + r, mid + r)], fill=255, width=lw)
        d.line([(cx - r, mid + r), (cx + r, mid - r)], fill=255, width=lw)
    elif ch == "…":
        base = asc * big - lw
        for i in range(3):
            x = adv * big * (0.2 + 0.3 * i)
            d.ellipse((x - lw, base - lw, x + lw, base + lw), fill=255)
    elif ch in "–—":
        d.rectangle((adv * big * .08, mid - lw / 2, adv * big * .92, mid + lw / 2), fill=255)
    elif ch == "°":
        top = (asc - xh * 0 - s * 0.75) * big
        d.ellipse((cx - r * .7, top, cx + r * .7, top + r * 1.4), outline=255, width=lw)
    return im.resize((adv, h), Image.LANCZOS), adv


def main():
    chunks = {}
    for size in SIZES:
        f = ImageFont.load_default(size=size)
        asc, desc = f.getmetrics()
        h = asc + desc + max(2, size // 6)  # headroom for accents on capitals
        blob = bytearray(struct.pack("<HHH", size, h, len(CHARS)))
        for ch in CHARS:
            if ch in ACCENTED:
                im, adv = compose(f, ch, h)
            elif ch in SYMBOLS:
                im, adv = symbol(f, ch, h)
            else:
                im, adv = glyph(f, ch, h)
            # shift everything down to make room for capital accents
            shift = max(2, size // 6)
            if ch not in SYMBOLS:
                moved = Image.new("L", im.size, 0)
                moved.paste(im.crop((0, 0, im.width, h - shift)), (0, shift))
                if ch in ACCENTED and unicodedata.normalize("NFD", ch)[0].isupper():
                    moved, _ = compose_upper(f, ch, h, shift)
                im = moved
            else:
                im2 = Image.new("L", im.size, 0)
                im2.paste(im.crop((0, 0, im.width, h - shift)), (0, shift))
                im = im2
            w = max(1, adv)
            im = im.crop((0, 0, w, h))
            blob += struct.pack("<HBB", ord(ch), w, adv) + im.tobytes()
        chunks[size] = base64.b64encode(zlib.compress(bytes(blob), 9)).decode()
    lines = ['"""Bitmap font generated by tools/make_font.py from Aileron Regular',
             '(Sora Sagano, CC0 1.0 public domain, as bundled with Pillow). Do not edit."""', "", "DATA = {"]
    for size, b in chunks.items():
        lines.append(f"    {size}: (")
        lines += [f'        "{b[i:i + 96]}"' for i in range(0, len(b), 96)]
        lines.append("    ),")
    lines.append("}")
    OUT.write_text("\n".join(lines) + "\n")
    print(OUT, OUT.stat().st_size // 1024, "KB")


def compose_upper(f, ch, h, shift):
    """Capitals: render base shifted down, then place the accent in the headroom."""
    base, mark = unicodedata.normalize("NFD", ch)[:2]
    im, adv = glyph(f, base, h)
    moved = Image.new("L", im.size, 0)
    moved.paste(im.crop((0, 0, im.width, h - shift)), (0, shift))
    m = mark_image(f, mark, h)
    bx0, by0, bx1, by1 = bbox_rows(moved)
    cx = (bx0 + bx1) // 2
    y = by1 - 1 if mark == "̧" else max(0, by0 - 1 - m.height)
    if mark != "̧" and m.height > by0 - 1:
        m = m.resize((m.width, max(2, by0 - 1)))
        y = 0
    layer = Image.new("L", moved.size, 0)
    layer.paste(m, (cx - m.width // 2, y))
    return ImageChops.lighter(moved, layer), adv


if __name__ == "__main__":
    main()
