"""The "Jogar junto" screen (640x480): three ways to play with someone, chosen with up/down.

    1. Convidar amigos           (friends, each on their own console)
    2. Partida rápida por link   (anyone, in a browser, through the online room)
    3. Partida rápida por código (someone with a console who is not a friend)

Every card leads to the game list and then to the lobby. Y enters a code someone sent.
The icons are thin line drawings made once into 60 px tiles (never emoji); the screen
is painted once per choice and copied after that, so moving costs a copy."""
from __future__ import annotations

import math

from .render import Canvas, font, mix

PINK = (236, 72, 153)
CARDS = (
    {"key": "friends", "title": "Convidar amigos", "chip": "no console deles", "icon": "people",
     "rgb": (59, 130, 246),
     "text": "Para quem tem um R36S com ScreenBridge e é seu amigo. Cada um joga no próprio console.",
     "steps": ("Escolher jogo", "marcar amigos online", "lobby")},
    {"key": "link", "title": "Partida rápida por link", "chip": "no celular ou PC", "icon": "link",
     "rgb": (34, 197, 94),
     "text": "Qualquer pessoa, sem console e sem conta. Ela abre o link no navegador e joga com os "
             "controles da tela.",
     "steps": ("Escolher jogo", "mandar link + PIN", "lobby")},
    {"key": "code", "title": "Partida rápida por código", "chip": "no console da pessoa", "icon": "hash",
     "rgb": (234, 179, 8),
     "text": "Alguém com R36S + ScreenBridge que não é seu amigo. Você passa um código de 6 letras "
             "(vale 10 min).",
     "steps": ("Escolher jogo", "mandar código", "lobby")},
)
TITLE_Y = 62
CARD_Y, CARD_H, CARD_GAP = 94, 96, 6
TILE = 68
ASK_Y = 418          # "Recebeu um código de alguém?"

_TILES: dict = {}


def _seg(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / float(dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _shape_dist(kind: str, x: float, y: float) -> float:
    """Distance from (x, y) to the icon's lines, in the 60 px tile."""
    if kind == "people":
        d = abs(math.hypot(x - 25, y - 24) - 6.5)
        if y <= 45:  # shoulders: the top half of a ring
            d = min(d, abs(math.hypot(x - 25, y - 45) - 12))
        d = min(d, abs(math.hypot(x - 39, y - 21) - 5))
        if y <= 39 and x >= 34:  # the friend behind, partly hidden
            d = min(d, abs(math.hypot(x - 39, y - 39) - 9.5))
        return d
    if kind == "link":
        d = 1e9
        for (ax, ay, bx, by) in ((19, 41, 28, 32), (32, 28, 41, 19)):
            d = min(d, abs(_seg(x, y, ax, ay, bx, by) - 7))
        return d
    if kind == "play":   # a triangle pointing right, outlined
        return min(_seg(x, y, 23, 17, 23, 43), _seg(x, y, 23, 17, 44, 30), _seg(x, y, 23, 43, 44, 30))
    # hash
    return min(_seg(x, y, 27, 17, 23, 43), _seg(x, y, 38, 17, 34, 43),
               _seg(x, y, 17, 26, 44, 26), _seg(x, y, 16, 35, 43, 35))


def icon_tile(kind: str, rgb, bg) -> list:
    """60x60 rows: tinted tile, thin border in the card colour, the icon drawn in lines."""
    key = (kind, rgb, bg)
    rows = _TILES.get(key)
    if rows is not None:
        return rows
    t = Canvas(TILE, TILE)
    t.fill(bg)
    t.round_rect(0, 0, TILE, TILE, mix(bg, rgb, 0.55), 14)
    t.round_rect(1, 1, TILE - 2, TILE - 2, mix(bg, rgb, 0.16), 13)
    tint = mix(bg, rgb, 0.16)
    k = 60.0 / TILE  # the shapes are drawn for a 60 px tile
    for y in range(8, TILE - 8):
        for x in range(8, TILE - 8):
            a = 1.6 - _shape_dist(kind, (x + 0.5) * k, (y + 0.5) * k) / k
            if a <= 0:
                continue
            a = min(1.0, a)
            c = mix(tint, rgb, a)
            o = y * t.pitch + x * 4
            t.buf[o], t.buf[o + 1], t.buf[o + 2] = c[2], c[1], c[0]
    rows = [bytes(t.buf[y * t.pitch:(y + 1) * t.pitch]) for y in range(TILE)]
    _TILES[key] = rows
    return rows


def wrap(text: str, size: int, width: int, lines: int) -> list:
    f = font(size)
    out, cur = [], ""
    for word in text.split():
        nxt = (cur + " " + word).strip()
        if f.width(nxt) <= width or not cur:
            cur = nxt
        else:
            out.append(cur)
            cur = word
    if cur:
        out.append(cur)
    if len(out) > lines:
        out = out[:lines]
        out[-1] = f.fit(out[-1] + "…", width)
    return out


def card_box(i: int) -> tuple:
    return 16, CARD_Y + i * (CARD_H + CARD_GAP), 640 - 32, CARD_H


def draw(c: Canvas, sel: int, pal: dict, draw_button) -> None:
    """The body of the screen (the menu's top bar and footer are drawn around it)."""
    P = pal
    c.text(24, TITLE_Y, "Jogar junto", 20, P["TEXT"], P["BG"])
    for i, card in enumerate(CARDS):
        x, y, w, h = card_box(i)
        on = i == sel
        c.round_rect(x, y, w, h, PINK if on else P["LINE"], 14)
        c.round_rect(x + (2 if on else 1), y + (2 if on else 1), w - (4 if on else 2), h - (4 if on else 2),
                     P["PANEL"], 13)
        bg = P["PANEL"]
        c.blit(x + 14, y + (h - TILE) // 2, icon_tile(card["icon"], card["rgb"], bg))
        tx = x + 14 + TILE + 16
        f14 = font(14)
        cw = f14.width(card["chip"]) + 18
        cx = x + w - 14 - cw  # the chip sits in the card's top right corner
        c.text(tx, y + 6, card["title"], 20, P["TEXT"], bg, max_w=cx - tx - 10)
        chip_bg = mix(bg, card["rgb"], 0.22)
        c.round_rect(cx, y + 11, cw, 22, chip_bg, 11)
        c.text(cx + 9, y + 12, card["chip"], 14, mix(card["rgb"], (255, 255, 255), 0.35), chip_bg)
        for j, line in enumerate(wrap(card["text"], 14, x + w - 14 - tx, 2)):
            c.text(tx, y + 36 + j * 18, line, 14, P["MUTED"], bg)
        sx = tx
        for j, step in enumerate(card["steps"]):
            if j:
                sx += c.text(sx + 6, y + 73, ">", 14, card["rgb"], bg) + 12
            sx += c.text(sx, y + 73, step, 14, P["TEXT"] if j == len(card["steps"]) - 1 else P["MUTED"], bg)
    # someone sent you a code: Y
    f14, f16 = font(14), font(16)
    ask, act = "Recebeu um código de alguém?", "Entrar com código"
    total = f14.width(ask) + 12 + 24 + 8 + f16.width(act)
    x = (640 - total) // 2
    x += c.text(x, ASK_Y - 10, ask, 14, P["MUTED"], P["BG"]) + 12
    draw_button(c, x + 12, ASK_Y, "Y", P["BG"])
    c.text(x + 32, ASK_Y - 11, act, 16, P["TEXT"], P["BG"])
