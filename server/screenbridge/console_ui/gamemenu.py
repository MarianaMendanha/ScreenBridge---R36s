"""What happens when A is pressed on a game for several players (640x480, full screen):

    Jogar sozinho        opens it now, only on this console
    Chamar amigos        friends get the invite on their console, PC or Telegram
    Sala por link        turns the room on here and shows the link + PIN
    Alguém do seu lado   a 6-letter code the other person types on their console

The last three open the lobby, and every lobby has "Chamar mais gente" with those three ways
(MORE). "Entrar numa partida" on Início is the other side: type a code, or answer an invite.

Same look as the "Jogar junto" cards (together.py): thin line icons in tinted tiles, a chip in
the corner, the selection in pink. Sizes the menu's fonts have: 20, 16 and 14 px."""
from __future__ import annotations

from .render import Canvas, font, mix
from . import together

PINK = (240, 122, 144)
CHIP_FG = (26, 16, 32)
TILE = 54
X0, CARD_GAP = 20, 7

PLAY = (
    {"key": "solo", "title": "Jogar sozinho", "chip": "", "icon": "play", "rgb": PINK,
     "text": "Abre o jogo agora, só no seu console."},
    {"key": "friends", "title": "Chamar amigos", "chip": "no console deles", "icon": "people",
     "rgb": (111, 182, 255),
     "text": "{online}. Eles recebem o convite no console, no PC ou no Telegram."},
    {"key": "link", "title": "Sala por link", "chip": "no celular ou PC", "icon": "link",
     "rgb": (141, 226, 154),
     "text": "Liga a Sala e mostra o link e o PIN para mandar. Quem não tem console joga pelo navegador."},
    {"key": "code", "title": "Alguém do seu lado", "chip": "no console da pessoa", "icon": "hash",
     "rgb": (243, 199, 92),
     "text": "Mostra um código de 6 letras. A pessoa digita no console dela e entra no seu lobby."},
)
MORE = PLAY[1:]   # the lobby's "Chamar mais gente"
# Game Boy / GBA trades and battles: each one on their own console, the cable between them
CABLE = {"key": "cable", "title": "Cabo link com amigo", "chip": "no console deles", "icon": "people",
         "rgb": (183, 148, 255),
         "text": "Trocas e batalhas como no cabo do Game Boy. Cada um no próprio console, com a própria cópia."}


def play_cards(g: dict) -> tuple:
    """The cards of "how to play" for g: a link-cable game only makes sense on two consoles."""
    return (PLAY[0], CABLE) if (g or {}).get("link") else PLAY

JOIN = (
    {"key": "code", "title": "Digitar código", "chip": "", "icon": "hash", "rgb": (243, 199, 92),
     "text": "Alguém te passou um código de 6 letras? Digite e entre no lobby da pessoa."},
    {"key": "invites", "title": "Convites recebidos", "chip": "", "icon": "people", "rgb": (111, 182, 255),
     "text": "{invites}"},
)


def online_text(n: int) -> str:
    return "Nenhum amigo online agora" if n == 0 else "1 amigo online" if n == 1 else f"{n} amigos online"


def invites_text(n: int) -> str:
    return ("Nenhum convite agora. Quando um amigo te chamar, aparece aqui." if n == 0 else
            "1 convite esperando sua resposta." if n == 1 else f"{n} convites esperando sua resposta.")


def tile(kind: str, rgb, bg) -> list:
    """A 54 px tile: card colour at 13% inside, a thin border at 40%, the icon in lines."""
    key = ("gm", kind, rgb, bg)
    rows = together._TILES.get(key)
    if rows is not None:
        return rows
    t = Canvas(TILE, TILE)
    t.fill(bg)
    t.round_rect(0, 0, TILE, TILE, mix(bg, rgb, 0.40), 14)
    inner = mix(bg, rgb, 0.13)
    t.round_rect(1, 1, TILE - 2, TILE - 2, inner, 13)
    k = 60.0 / 40.0   # the shapes are drawn for a 60 px tile; the icon itself is ~28 px here
    off = (TILE - 40) / 2.0
    for y in range(6, TILE - 6):
        for x in range(6, TILE - 6):
            a = 1.5 - together._shape_dist(kind, (x - off + 0.5) * k, (y - off + 0.5) * k) / k
            if a <= 0:
                continue
            c = mix(inner, rgb, min(1.0, a))
            o = y * t.pitch + x * 4
            t.buf[o], t.buf[o + 1], t.buf[o + 2] = c[2], c[1], c[0]
    rows = [bytes(t.buf[y * t.pitch:(y + 1) * t.pitch]) for y in range(TILE)]
    together._TILES[key] = rows
    return rows


def cards_box(n: int, top: int, bottom: int) -> list:
    h = (bottom - top - CARD_GAP * (n - 1)) // n
    return [(X0, top + i * (h + CARD_GAP), 640 - 2 * X0, h) for i in range(n)]


_CARDS: dict = {}   # one card, painted, as rows to copy: (card, on, size, text, palette) -> rows
_SNAPS: dict = {}   # one screen without its cards: key -> the whole frame's bytes
_LAST: list = []    # the cards last shown (cards, boxes, P, fill), for prebake()


def _pal(P: dict) -> tuple:
    return tuple(P[k] for k in sorted(P))


def _paint_card(c: Canvas, card, on: bool, x: int, y: int, w: int, h: int, P: dict, fill: dict) -> None:
    off = bool(fill.get("off:" + card["key"]))   # nothing there now: dimmed text
    bg = mix(P["PANEL"], PINK, 0.18) if on else P["PANEL"]
    c.round_rect(x, y, w, h, PINK if on else P["LINE"], 16)
    b = 2 if on else 1
    c.round_rect(x + b, y + b, w - 2 * b, h - 2 * b, bg, 16 - b)
    c.blit(x + 14, y + (h - TILE) // 2, tile(card["icon"], card["rgb"], bg))
    tx = x + 14 + TILE + 14
    right = x + w - 12
    chip = card["chip"] or fill.get("chip:" + card["key"], "")
    if chip:
        cw = font(14).width(chip) + 16
        right = x + w - 12 - cw
        c.round_rect(right, y + 10, cw, 22, card["rgb"], 10)
        c.text(right + 8, y + 11, chip, 14, CHIP_FG, card["rgb"])
        right -= 8
    lines = together.wrap(card["text"].format(**fill), 14, x + w - 16 - tx, 2)
    block = 22 + 18 * len(lines)
    ty = y + max(6, (h - block) // 2 - 2)
    c.text(tx, ty, card["title"], 16, mix(bg, P["TEXT"], 0.55) if off else P["TEXT"], bg, max_w=right - tx)
    for j, line in enumerate(lines):
        c.text(tx, ty + 24 + j * 18, line, 14, mix(bg, P["TEXT"], 0.5 if off else 0.8), bg)


def _card_key(card, on: bool, w: int, h: int, P: dict, fill: dict) -> tuple:
    k = card["key"]
    return (k, card["title"], card["icon"], card["rgb"], card["chip"], card["text"].format(**fill),
            fill.get("chip:" + k, ""), bool(fill.get("off:" + k)), on, w, h, _pal(P))


def card_rows(card, on: bool, w: int, h: int, P: dict, fill: dict) -> list:
    """The card painted once on the screen's flat BG, then copied: an up/down costs two copies
    instead of the text of four cards drawn letter by letter (~0.3 s on the console)."""
    key = _card_key(card, on, w, h, P, fill)
    rows = _CARDS.get(key)
    if rows is None:
        if len(_CARDS) >= 24:
            _CARDS.clear()
        t = Canvas(w, h)
        t.fill(P["BG"])
        _paint_card(t, card, on, 0, 0, w, h, P, fill)
        rows = [bytes(t.buf[y * t.pitch:(y + 1) * t.pitch]) for y in range(h)]
        _CARDS[key] = rows
    return rows


def draw_cards(c: Canvas, cards, sel: int, boxes, P: dict, fill: dict | None = None) -> None:
    """Every card on the flat P["BG"] the screen was filled with."""
    fill = fill or {}
    _LAST[:] = [(cards, boxes, P, fill)]
    for i, card in enumerate(cards):
        x, y, w, h = boxes[i]
        c.blit(x, y, card_rows(card, i == sel, w, h, P, fill))


def prebake() -> bool:
    """While nothing moves: paint ONE card (selected or not) of the screen shown that the next
    up/down will need, so even the first press is only copies. True if it painted one."""
    if not _LAST:
        return False
    cards, boxes, P, fill = _LAST[0]
    for on in (True, False):
        for i, card in enumerate(cards):
            _x, _y, w, h = boxes[i]
            if _card_key(card, on, w, h, P, fill) not in _CARDS:
                card_rows(card, on, w, h, P, fill)
                return True
    return False


def _chrome(c: Canvas, key: tuple, paint) -> None:
    """Title, cover and footer change only with the game, the theme or the counts: painted once,
    then the frame starts as a copy of them."""
    snap = _SNAPS.get(key)
    if snap is not None and len(snap) == len(c.buf):
        c.buf[:] = snap
        return
    if len(_SNAPS) >= 4:
        _SNAPS.clear()
    paint()
    _SNAPS[key] = bytes(c.buf)


def row_rows(text: str, on: bool, P: dict, w: int = 600, h: int = 46) -> list:
    """One line of a list (Convites recebidos), painted once on the flat BG, then copied."""
    key = ("row", text, on, w, h, _pal(P))
    rows = _CARDS.get(key)
    if rows is None:
        if len(_CARDS) >= 24:
            _CARDS.clear()
        t = Canvas(w, h)
        t.fill(P["BG"])
        bg = mix(P["PANEL"], PINK, 0.18) if on else P["PANEL"]
        t.round_rect(0, 0, w, h, PINK if on else P["LINE"], 14)
        b = 2 if on else 1
        t.round_rect(b, b, w - 2 * b, h - 2 * b, bg, 12)
        t.text(16, 12, text, 16, P["TEXT"], bg, max_w=w - 40)
        rows = [bytes(t.buf[y * t.pitch:(y + 1) * t.pitch]) for y in range(h)]
        _CARDS[key] = rows
    return rows


def footer(c: Canvas, P: dict, draw_hint, text: str) -> None:
    """The pill at the bottom, 12 px from the edge."""
    from .render import font as _f
    w = 0
    for part in text.split("   "):
        w += _f(16).width(part) + 46
    w = min(600, w)
    h = 36
    x, y = (640 - w) // 2, 480 - 12 - h
    c.round_rect(x, y, w, h, P["PANEL"], h // 2)
    draw_hint(c, text, y + h // 2, P["PANEL"], P["MUTED"])


def draw_play(c: Canvas, g: dict, sel: int, P: dict, cover, online: int, draw_hint) -> None:
    """The whole screen for game g. cover: Thumb rows (44x44) or None."""
    cards = play_cards(g)
    hint = "Cima/Baixo Escolher   A Continuar   X Ajustes   B Voltar"

    def paint():
        c.fill(P["BG"])
        if cover is not None:
            c.blit(X0, 14, cover)
        else:
            c.round_rect(X0, 14, 44, 44, P["LINE"], 10)
            c.text(X0 + 22, 22, (g.get("name") or "?")[:1].upper(), 20, P["MUTED"], P["LINE"], align="center")
        tx = X0 + 44 + 12
        c.text(tx, 10, g.get("name") or "Jogo", 20, P["TEXT"], P["BG"], max_w=640 - tx - X0)
        sub = f"{(g.get('system') or '').upper()} · até {min(4, int(g.get('players') or 2))} jogadores"
        c.text(tx, 38, sub, 14, mix(P["BG"], P["TEXT"], 0.7), P["BG"], max_w=640 - tx - X0)
        footer(c, P, draw_hint, hint)
    _chrome(c, ("play", g.get("name"), g.get("system"), g.get("players"), g.get("image"),
                None if cover is None else id(cover), _pal(P), draw_hint), paint)
    top, bottom = 72, 480 - 12 - 36 - 10
    if len(cards) < len(PLAY):   # two cards: as tall as with four, in the middle
        h = (bottom - top - CARD_GAP * 3) // 4
        top += (bottom - top - (2 * h + CARD_GAP)) // 2
        bottom = top + 2 * h + CARD_GAP
    draw_cards(c, cards, sel, cards_box(len(cards), top, bottom), P, {"online": online_text(online)})


def draw_more(c: Canvas, sel: int, P: dict, online: int, draw_hint) -> None:
    """The lobby's "Chamar mais gente", over the lobby."""
    def paint():
        c.fill(P["BG"])
        c.text(X0, 14, "Chamar mais gente", 20, P["TEXT"], P["BG"])
        c.text(X0, 42, "Quem entrar vai para o lobby deste jogo.", 14, P["MUTED"], P["BG"])
        footer(c, P, draw_hint, "Cima/Baixo Escolher   A Continuar   B Voltar")
    _chrome(c, ("more", _pal(P), draw_hint), paint)
    draw_cards(c, MORE, sel, cards_box(len(MORE), 74, 480 - 12 - 36 - 16), P, {"online": online_text(online)})


def draw_join(c: Canvas, sel: int, P: dict, invites: int, draw_hint) -> None:
    def paint():
        c.fill(P["BG"])
        c.text(X0, 14, "Entrar numa partida", 20, P["TEXT"], P["BG"])
        c.text(X0, 42, "Alguém te chamou para jogar? Entre por aqui.", 14, P["MUTED"], P["BG"])
        footer(c, P, draw_hint, "Cima/Baixo Escolher   A Continuar   B Voltar")
    _chrome(c, ("join", _pal(P), draw_hint), paint)
    fill = {"invites": invites_text(invites)}
    if invites:
        fill["chip:invites"] = str(invites)
    else:
        fill["off:invites"] = "1"
    top = 80 + (480 - 12 - 36 - 80 - (2 * 96 + CARD_GAP)) // 2 - 20   # in the middle of the free space
    draw_cards(c, JOIN, sel, cards_box(len(JOIN), top, top + 2 * 96 + CARD_GAP), P, fill)


def draw_share(c: Canvas, P: dict, title: str, big: str, lines: list, qr_modules, draw_hint, hint: str) -> None:
    """Link + PIN or a 6-letter code, big, with a QR when there is a link."""
    c.fill(P["BG"])
    c.text(320, 14, title, 20, P["TEXT"], P["BG"], align="center")
    y = 52
    if qr_modules is not None:
        side = c.qr(320 - 110, y, 220, qr_modules)
        y += side + 14
    else:
        y += 60
    if big:
        c.text(320, y, big, 30, P["ACCENT"], P["BG"], max_w=600, align="center")
        y += 46
    for t in lines:
        c.text(320, y, t, 16, P["TEXT"] if t.startswith("PIN") else P["MUTED"], P["BG"], max_w=600, align="center")
        y += 24
    footer(c, P, draw_hint, hint)
