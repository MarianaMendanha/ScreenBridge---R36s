"""Colour themes and the logo for the on-console menu.

The menu draws flat colours (text is pre-blended onto a known background), so
each theme is a solid palette tinted with its accent — the same five accents and
two appearances as the PC/iPad page.
"""

from __future__ import annotations

from functools import lru_cache

from .render import px

ORDER = [(a, t) for a in ("dark", "light") for t in ("grafite", "rubi", "ametista", "safira", "esmeralda")]

_BASE = {
    "dark": {"TEXT": (242, 242, 247), "MUTED": (150, 150, 162), "OK": (52, 211, 153), "BAD": (255, 105, 97)},
    "light": {"TEXT": (29, 29, 31), "MUTED": (108, 108, 118), "OK": (22, 163, 74), "BAD": (220, 38, 38)},
}
# BG, PANEL, LINE, ACCENT, ON_ACCENT, logo gradient (a, b)
_TINTS = {
    ("dark", "grafite"): ((15, 15, 19), (28, 28, 34), (50, 50, 60), (214, 214, 220), (17, 17, 20), ((90, 94, 106), (21, 23, 28))),
    ("dark", "rubi"): ((22, 11, 15), (40, 19, 27), (70, 34, 47), (255, 110, 138), (48, 6, 18), ((255, 107, 136), (179, 18, 63))),
    ("dark", "ametista"): ((16, 12, 28), (31, 23, 50), (56, 43, 88), (183, 148, 255), (24, 12, 48), ((183, 148, 255), (109, 40, 217))),
    ("dark", "safira"): ((9, 15, 30), (19, 30, 54), (36, 55, 94), (90, 169, 255), (6, 20, 44), ((90, 169, 255), (29, 78, 216))),
    ("dark", "esmeralda"): ((8, 21, 17), (17, 39, 32), (33, 68, 56), (62, 224, 168), (4, 36, 26), ((62, 224, 168), (4, 120, 87))),
    ("light", "grafite"): ((242, 242, 247), (250, 250, 252), (218, 218, 226), (29, 29, 31), (255, 255, 255), ((98, 102, 111), (29, 31, 37))),
    ("light", "rubi"): ((253, 238, 242), (255, 248, 250), (246, 206, 216), (234, 28, 72), (255, 255, 255), ((255, 79, 116), (224, 17, 95))),
    ("light", "ametista"): ((245, 239, 255), (250, 246, 255), (226, 212, 251), (128, 52, 245), (255, 255, 255), ((166, 107, 255), (106, 0, 244))),
    ("light", "safira"): ((236, 244, 255), (246, 250, 255), (204, 222, 249), (10, 112, 240), (255, 255, 255), ((59, 155, 255), (0, 80, 216))),
    ("light", "esmeralda"): ((233, 250, 243), (244, 252, 248), (198, 237, 221), (0, 150, 106), (255, 255, 255), ((25, 211, 154), (0, 135, 95))),
}


def palette(appearance: str, theme: str) -> dict:
    key = (appearance, theme) if (appearance, theme) in _TINTS else ("dark", "ametista")
    bg, panel, line, accent, on_accent, logo = _TINTS[key]
    dark = key[0] == "dark"
    p = dict(_BASE[key[0]])
    p.update(BG=bg, PANEL=panel, LINE=line, ACCENT=accent, DARK=on_accent, LOGO=logo,
             PILL_ON=(20, 60, 45) if dark else (214, 245, 228), PILL_OFF=line, TOAST=line if dark else panel)
    return p


# ---- logo (same geometry as client/web/logo.svg, 64x64 units) -----------------------------
def _in_rrect(x, y, X, Y, W, H, r):
    if x < X or y < Y or x > X + W or y > Y + H:
        return False
    cx = min(max(x, X + r), X + W - r)
    cy = min(max(y, Y + r), Y + H - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def _logo_shape(u, v):
    """Where (u, v) falls in the logo, in 0..64 units: None outside it, else (t, alphas): the
    gradient position and the white layers over it, in order. The same for every theme."""
    if not _in_rrect(u, v, 2, 2, 60, 60, 16):
        return None
    t = ((u - 2) + (v - 2)) / 120
    overs = []
    if v < 35:                                   # glass shine
        overs.append(0.38 * (1 - (v - 2) / 33))
    if not _in_rrect(u, v, 3.2, 3.2, 57.6, 57.6, 14.8):  # rim
        overs.append(0.28)
    if _in_rrect(u, v, 9.5, 33.5, 21, 17, 5.1) and not _in_rrect(u, v, 12.5, 36.5, 15, 11, 2.1):
        overs.append(1)                           # console (outline)
    elif _in_rrect(u, v, 30.5, 14.5, 23.5, 18, 4.2):
        overs.append(1)                           # big screen
    else:
        for cx, cy, r, al in ((18.5, 29.2, 1.35, .7), (20.6, 23.6, 1.75, .85), (25.2, 19.6, 2.15, 1)):
            if (u - cx) ** 2 + (v - cy) ** 2 <= r * r:
                overs.append(al)
    return t, tuple(overs)


def _logo_sample(u, v, a, b, bg):
    """Colour of the logo at (u, v) in 0..64 units."""
    return _logo_color(_logo_shape(u, v), a, b, bg)


def _logo_color(shape, a, b, bg):
    if shape is None:
        return bg
    t, overs = shape
    col = [a[i] + (b[i] - a[i]) * t for i in range(3)]
    for alpha in overs:
        for i in range(3):
            col[i] += (255 - col[i]) * alpha
    return col


@lru_cache(maxsize=4)
def _logo_shapes(size: int, ss: int) -> tuple:
    """Every sample of every pixel (ss x ss each), computed once for all themes."""
    out = []
    for y in range(size):
        for x in range(size):
            px_ = []
            for sy in range(ss):
                for sx in range(ss):
                    u = (x + (sx + 0.5) / ss) * 64 / size
                    v = (y + (sy + 0.5) / ss) * 64 / size
                    px_.append(_logo_shape(u, v))
            out.append(tuple(px_))
    return tuple(out)


@lru_cache(maxsize=16)
def logo_rows(size: int, a: tuple, b: tuple, bg: tuple, ss: int = 4) -> tuple:
    """Anti-aliased (ss x ss supersampled) logo as BGRA rows, composited on bg."""
    shapes = _logo_shapes(size, ss)
    n = ss * ss
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            acc = [0.0, 0.0, 0.0]
            for shape in shapes[y * size + x]:
                c = _logo_color(shape, a, b, bg)
                for i in range(3):
                    acc[i] += c[i]
            row.append(px(tuple(min(255, round(acc[i] / n)) for i in range(3))))
        rows.append(b"".join(row))
    return tuple(rows)
