"""The ready-made profile pictures (client/web/avatars/*.png): drawn here, ScreenBridge's own.

    python scripts/make_avatars.py        # needs Pillow; writes 12 PNGs of 160x160

Each one is a soft two-colour gradient with a simple white shape, drawn 4x larger and
shrunk for smooth edges. The console and the pages both read these files.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "client" / "web" / "avatars"
S = 160
K = 4                      # supersampling
N = S * K
WHITE = (255, 255, 255, 255)
SOFT = (255, 255, 255, 120)


def gradient(c1, c2) -> Image.Image:
    im = Image.new("RGBA", (N, N))
    px = im.load()
    for y in range(N):
        for x in range(N):
            t = (x + y) / (2 * N)
            px[x, y] = tuple(int(a + (b - a) * t) for a, b in zip(c1, c2)) + (255,)
    return im


def u(v: float) -> int:
    return int(v * N)


def controle(d):
    d.rounded_rectangle((u(.16), u(.34), u(.84), u(.70)), radius=u(.16), fill=WHITE)
    d.rectangle((u(.27), u(.48), u(.41), u(.53)), fill=(0, 0, 0, 0))
    d.rectangle((u(.315), u(.43), u(.365), u(.58)), fill=(0, 0, 0, 0))
    for cx, cy in ((.63, .46), (.71, .54)):
        d.ellipse((u(cx - .035), u(cy - .035), u(cx + .035), u(cy + .035)), fill=(0, 0, 0, 0))


def estrela(d):
    pts = []
    for i in range(10):
        r = .34 if i % 2 == 0 else .15
        a = -math.pi / 2 + i * math.pi / 5
        pts.append((u(.5 + r * math.cos(a)), u(.53 + r * math.sin(a))))
    d.polygon(pts, fill=WHITE)


def coracao(d):
    d.ellipse((u(.22), u(.28), u(.52), u(.58)), fill=WHITE)
    d.ellipse((u(.48), u(.28), u(.78), u(.58)), fill=WHITE)
    d.polygon([(u(.235), u(.48)), (u(.765), u(.48)), (u(.5), u(.80))], fill=WHITE)


def gato(d):
    d.polygon([(u(.24), u(.42)), (u(.30), u(.18)), (u(.46), u(.34))], fill=WHITE)
    d.polygon([(u(.76), u(.42)), (u(.70), u(.18)), (u(.54), u(.34))], fill=WHITE)
    d.ellipse((u(.20), u(.28), u(.80), u(.80)), fill=WHITE)
    for cx in (.39, .61):
        d.ellipse((u(cx - .045), u(.48), u(cx + .045), u(.58)), fill=(0, 0, 0, 0))
    d.polygon([(u(.47), u(.62)), (u(.53), u(.62)), (u(.5), u(.66))], fill=(0, 0, 0, 0))


def fantasma(d):
    d.ellipse((u(.24), u(.18), u(.76), u(.70)), fill=WHITE)
    d.rectangle((u(.24), u(.44), u(.76), u(.76)), fill=WHITE)
    for i in range(3):
        x = .24 + i * (.52 / 3)
        d.ellipse((u(x), u(.70), u(x + .52 / 3), u(.84)), fill=WHITE)
    for cx in (.40, .60):
        d.ellipse((u(cx - .05), u(.38), u(cx + .05), u(.52)), fill=(0, 0, 0, 0))


def foguete(d):
    d.ellipse((u(.38), u(.14), u(.62), u(.62)), fill=WHITE)
    d.rectangle((u(.38), u(.36), u(.62), u(.68)), fill=WHITE)
    d.polygon([(u(.38), u(.52)), (u(.26), u(.72)), (u(.38), u(.68))], fill=WHITE)
    d.polygon([(u(.62), u(.52)), (u(.74), u(.72)), (u(.62), u(.68))], fill=WHITE)
    d.ellipse((u(.45), u(.34), u(.55), u(.44)), fill=(0, 0, 0, 0))
    d.polygon([(u(.42), u(.70)), (u(.58), u(.70)), (u(.5), u(.86))], fill=SOFT)


def lua(d):
    d.ellipse((u(.22), u(.20), u(.78), u(.76)), fill=WHITE)
    d.ellipse((u(.38), u(.12), u(.90), u(.64)), fill=(0, 0, 0, 0))
    for cx, cy, r in ((.74, .70, .025), (.82, .54, .018)):
        d.ellipse((u(cx - r), u(cy - r), u(cx + r), u(cy + r)), fill=WHITE)


def planeta(d):
    d.ellipse((u(.30), u(.30), u(.70), u(.70)), fill=WHITE)
    d.ellipse((u(.12), u(.43), u(.88), u(.60)), outline=WHITE, width=u(.035))
    d.ellipse((u(.31), u(.31), u(.69), u(.52)), fill=WHITE)


def flor(d):
    for i in range(6):
        a = i * math.pi / 3
        cx, cy = .5 + .17 * math.cos(a), .5 + .17 * math.sin(a)
        d.ellipse((u(cx - .13), u(cy - .13), u(cx + .13), u(cy + .13)), fill=WHITE)
    d.ellipse((u(.41), u(.41), u(.59), u(.59)), fill=(0, 0, 0, 0))


def raio(d):
    d.polygon([(u(.56), u(.14)), (u(.28), u(.56)), (u(.48), u(.56)), (u(.42), u(.86)),
               (u(.72), u(.42)), (u(.52), u(.42))], fill=WHITE)


def nota(d):
    d.ellipse((u(.26), u(.60), u(.46), u(.78)), fill=WHITE)
    d.ellipse((u(.56), u(.54), u(.76), u(.72)), fill=WHITE)
    d.rectangle((u(.41), u(.24), u(.46), u(.69)), fill=WHITE)
    d.rectangle((u(.71), u(.18), u(.76), u(.63)), fill=WHITE)
    d.polygon([(u(.41), u(.24)), (u(.76), u(.18)), (u(.76), u(.28)), (u(.41), u(.34))], fill=WHITE)


def sorriso(d):
    d.ellipse((u(.20), u(.20), u(.80), u(.80)), fill=WHITE)
    for cx in (.40, .60):
        d.ellipse((u(cx - .045), u(.38), u(cx + .045), u(.50)), fill=(0, 0, 0, 0))
    d.arc((u(.34), u(.40), u(.66), u(.68)), 20, 160, fill=(0, 0, 0, 0), width=u(.04))


AVATARS = [  # name, colours, shape
    ("controle", (124, 58, 237), (236, 72, 153), controle),
    ("estrela", (245, 158, 11), (239, 68, 68), estrela),
    ("coracao", (236, 72, 153), (244, 63, 94), coracao),
    ("gato", (20, 184, 166), (59, 130, 246), gato),
    ("fantasma", (99, 102, 241), (168, 85, 247), fantasma),
    ("foguete", (14, 165, 233), (99, 102, 241), foguete),
    ("lua", (30, 41, 99), (124, 58, 237), lua),
    ("planeta", (249, 115, 22), (219, 39, 119), planeta),
    ("flor", (34, 197, 94), (20, 184, 166), flor),
    ("raio", (234, 179, 8), (249, 115, 22), raio),
    ("nota", (217, 70, 239), (99, 102, 241), nota),
    ("sorriso", (16, 185, 129), (132, 204, 22), sorriso),
]
NAMES = [a[0] for a in AVATARS]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, c1, c2, shape in AVATARS:
        bg = gradient(c1, c2)
        layer = Image.new("RGBA", (N, N), (0, 0, 0, 0))
        shape(ImageDraw.Draw(layer))
        # holes in the shape (alpha 0 drawn on white) show the gradient: the layer is a stencil
        bg.alpha_composite(layer)
        bg.convert("RGB").resize((S, S), Image.LANCZOS).save(OUT / f"{name}.png", optimize=True)
    print(f"{len(AVATARS)} avatars in {OUT}")


if __name__ == "__main__":
    main()
