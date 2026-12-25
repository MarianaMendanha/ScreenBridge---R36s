"""The lobby before a game for several players (console screen, 640x480).

Big cards for P1..Pmax (the console is P1), a strip of the people watching below, a chat
bubble over whoever just wrote, and the footer: A starts (the host only, once enough
players are in), B goes back to the list.

Drawing stays cheap on the RK3326: everything that only changes when someone joins, leaves
or changes seat is painted once into a snapshot; a frame copies it and draws on top just
the avatars that are flying, the bubbles and the "esperando..." dots.
"""
from __future__ import annotations

import math
import os
import tempfile
import threading
import time

from .render import Canvas, font, mix

FLY_S = 0.35          # an avatar flying between a seat and the strip
BUBBLE_S = 4.0        # how long a chat line stays over its author
CARD_Y, CARD_H = 140, 200
BIG, SMALL = 84, 36   # avatar sizes: on a seat, in the strip
STRIP_Y = 404         # centre of the strip's avatars (lower, close to the footer)
FOOT_H = 40
# how each person plays: the colour of their ring and tag (her design, v4)
KIND_RGB = {"host": (236, 72, 153), "own": (34, 197, 94), "video": (234, 179, 8),
            "web": (59, 130, 246), "wait": (150, 150, 162)}
BADGE_BG, BADGE_FG = (226, 226, 234), (40, 40, 52)
LEGEND = ("A cor do círculo e da etiqueta: verde = joga com o próprio jogo · "
          "amarelo e azul = joga vendo a sua tela (console ou celular)")
LEGEND_GUEST = ("A cor do círculo e da etiqueta: verde = joga com o próprio jogo · "
                "amarelo e azul = joga vendo a tela do dono da sala (console ou celular)")
WATCH_HINT = "para cima: jogar · para baixo: só assistir"
CABLE_INFO = ("Cada um joga o próprio jogo, com o próprio save. Serve para trocar e batalhar, "
              "como o cabo de verdade. Os jogos podem ser diferentes (Red com Blue).")
# P1 pink, P2 blue, P3 green, P4 yellow, as on the page
PLAYER_RGB = {1: (236, 72, 153), 2: (59, 130, 246), 3: (34, 197, 94), 4: (234, 179, 8)}
AVATAR_RGB = {"ametista": (124, 58, 237), "rubi": (225, 29, 72), "safira": (29, 91, 224),
              "esmeralda": (5, 150, 105), "ambar": (217, 119, 6), "grafite": (82, 82, 91)}


def ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def _intx(text_mid):
    """text_mid wants whole pixels for x; the layout here works in floats."""
    return lambda c, x, cy, *a, **k: text_mid(c, int(round(x)), cy, *a, **k)


def lobby_missing(n: int) -> str:
    return "Falta 1 jogador" if n == 1 else f"Faltam {n} jogadores"


def seats_needed(seated: int, need: int) -> int:
    return max(0, need - seated)


# -- round sprites: one slice per row, so a frame copies spans instead of pixels -----------
class Sprite:
    """A round picture of size s: rows of (x offset, BGRA bytes), edge blended on `bg`."""

    def __init__(self, s: int, spans: list):
        self.s, self.spans = s, spans

    def draw(self, c: Canvas, cx: float, cy: float) -> None:
        x0, y0 = int(round(cx - self.s / 2)), int(round(cy - self.s / 2))
        pitch, buf, cw, ch = c.pitch, c.buf, c.w, c.h
        for dy, (ox, row) in enumerate(self.spans):
            y = y0 + dy
            if not row or not 0 <= y < ch:
                continue
            x = x0 + ox
            n = len(row) // 4
            if x < 0 or x + n > cw:
                continue
            o = y * pitch + x * 4
            buf[o:o + len(row)] = row


def _bgra(rgb) -> bytes:
    r, g, b = rgb
    return bytes((b, g, r, 255))


def disc_sprite(s: int, row_at, bg, ring=None, ring_w: int = 0) -> Sprite:
    """row_at(y) -> a full BGRA row of s pixels. The circle's middle is copied from it as one
    slice; only the edge (the ring and its soft rim) is worked out pixel by pixel."""
    r = s / 2.0
    inner = r - (ring_w if ring else 0) - 1.0
    spans = []
    for y in range(s):
        dy = y + 0.5 - r
        if abs(dy) > r:
            spans.append((0, b""))
            continue
        half = math.sqrt(max(0.0, r * r - dy * dy))
        x0, x1 = max(0, int(math.floor(r - half))), min(s, int(math.ceil(r + half)))
        if inner > abs(dy):
            hin = math.sqrt(inner * inner - dy * dy)
            i0, i1 = max(x0, int(math.ceil(r - hin))), min(x1, int(math.floor(r + hin)))
        else:
            i0 = i1 = x1
        src = row_at(y)

        def px(x):
            d = math.hypot(x + 0.5 - r, dy)
            a = max(0.0, min(1.0, r - d + 0.5))
            if ring and d > r - ring_w:
                col = ring
            else:
                col = (src[x * 4 + 2], src[x * 4 + 1], src[x * 4])
            if a < 1:
                col = mix(bg, col, a)
            return _bgra(col)
        left = b"".join(px(x) for x in range(x0, i0))
        right = b"".join(px(x) for x in range(max(i1, i0), x1))
        spans.append((x0, left + bytes(src[i0 * 4:i1 * 4]) + right))
    return Sprite(s, spans)


_PLACEHOLDER: dict = {}

_RINGED: dict = {}


def ring_parts(size: int):
    """A photo keeps all of its picture: the colour goes in a ring around it, with a thin gap."""
    rw = max(3, size // 14)
    gap = max(2, size // 40)
    return rw, gap, size - 2 * (rw + gap)


def ringed(inner: Sprite, key, size: int, bg, ring) -> Sprite:
    """inner (the photo, cut round at the inner size) inside a ring of the person's colour."""
    k = (key, size, bg, ring)
    sp = _RINGED.get(k)
    if sp is not None:
        return sp
    rw, gap, _n = ring_parts(size)
    t = Canvas(size, size)
    t.fill(bg)
    solid = _bgra(ring) * size
    disc_sprite(size, lambda y: solid, bg).draw(t, size / 2, size / 2)
    hole = size - 2 * rw
    hb = _bgra(bg) * hole
    disc_sprite(hole, lambda y: hb, ring).draw(t, size / 2, size / 2)
    inner.draw(t, size / 2, size / 2)
    rows = [bytes(t.buf[y * t.pitch:y * t.pitch + size * 4]) for y in range(size)]
    sp = disc_sprite(size, lambda y: rows[y], bg)
    if len(_RINGED) > 120:
        _RINGED.clear()
    _RINGED[k] = sp
    return sp



def initial_of(nick: str) -> str:
    for ch in nick or "":
        if ch.isalnum():
            return ch.upper()
    return "?"


# -- pieces shared by the host's lobby and a guest's view of it -----------------------------
def tag_text(kind: str, host_view: bool, host_nick: str, state: str = "") -> str:
    """What the tag under a name says: where the person plays · what they see (her wording, 25/12)."""
    if kind == "host":
        return "dono da sala"
    if kind == "own":
        return "console dele · jogo próprio"
    if kind == "video":
        return "console dele · vê a sua tela" if host_view else f"console · vê a tela de {host_nick}"
    if kind == "web":
        return "celular · vê a sua tela" if host_view else f"celular · vê a tela de {host_nick}"
    return state or "esperando alguém"


LONGEST_TAG = "console dele · vê a sua tela"


def short_tag(text: str) -> str:
    """The narrow cards (4 seats) keep only what tells the people apart."""
    if text.endswith("jogo próprio"):
        return "jogo próprio"
    if text.startswith("celular"):
        return "celular"
    if text == "console dele · vê a sua tela":
        return "vê a sua tela"
    if " · vê a tela de " in text:
        return "vê a tela"
    if text.startswith("no console de "):
        return "dono da sala"
    return text


def ring_of(kind: str):
    return KIND_RGB.get(kind, KIND_RGB["wait"])


def draw_badge(c: Canvas, x: int, y: int, pl: int, text_mid) -> None:
    c.round_rect(x, y, 34, 20, BADGE_BG, 10)
    text_mid(c, x + 17, y + 10, f"P{pl}", 14, BADGE_FG, BADGE_BG, align="center")


def draw_tag(c: Canvas, cx: float, cy: float, text: str, kind: str, bg, P: dict, text_mid, max_w: int) -> None:
    """A pill in the person's colour; an empty seat gets a dashed grey one."""
    f = font(14)
    if f.width(LONGEST_TAG) + 14 > max_w:   # narrow cards (3-4 seats): all say it the short way
        text = short_tag(text)
    t = f.fit(text, max_w - 12)
    w, h = min(max_w, f.width(t) + 14), 22
    x, y = int(cx - w / 2), int(cy - h / 2)
    col = ring_of(kind)
    if kind == "wait":
        dash = mix(bg, col, 0.8)
        for i in range(x + 8, x + w - 8, 8):
            c.rect(i, y, 4, 1, dash)
            c.rect(i, y + h - 1, 4, 1, dash)
        for j in range(y + 6, y + h - 5, 6):
            c.rect(x + 1, j, 1, 3, dash)
            c.rect(x + w - 2, j, 1, 3, dash)
        text_mid(c, int(cx), int(cy), t, 14, mix(bg, col, 0.9), bg, align="center")
        return
    fill = mix(bg, col, 0.22)
    c.round_rect(x, y, w, h, fill, h // 2)
    text_mid(c, int(cx), int(cy), t, 14, mix(col, P["TEXT"], 0.35), fill, align="center")


def draw_dashed_circle(c: Canvas, cx: float, cy: float, size: int, rgb) -> None:
    r = size / 2 - 2
    n = 40
    for i in range(n):
        if i % 2:
            continue
        for k in range(5):
            a = 2 * math.pi * (i + k / 5.0) / n
            c.rect(int(cx + r * math.cos(a)) - 1, int(cy + r * math.sin(a)) - 1, 2, 2, rgb)


def draw_eye(c: Canvas, cx: int, cy: int, rgb, bg) -> None:
    """A small eye in lines (the "você vê a tela de..." note)."""
    for x in range(-10, 11):
        for y in range(-7, 8):
            # two arcs make the lid, a disc the pupil
            top = abs(y + 7 - 0.07 * x * x) < 1.0 and y < 1
            bot = abs(-y + 7 - 0.07 * x * x) < 1.0 and y > -1
            pupil = x * x + y * y <= 7
            if top or bot or pupil:
                c.rect(cx + x, cy + y, 1, 1, rgb)


def wrap_lines(text: str, size: int, width: int, lines: int) -> list:
    from .together import wrap
    return wrap(text, size, width, lines)


def draw_strip_head(c: Canvas, n: int, P: dict, text_mid, draw_button) -> None:
    """ "Assistindo" on the left, the d-pad and what it does on the right. """
    y = STRIP_Y - SMALL // 2 - 16
    text_mid(c, 24, y, f"Assistindo ({n})" if n else "Assistindo: ninguém", 14, P["MUTED"], P["BG"])
    f = font(14)
    x = 640 - 24 - f.width(WATCH_HINT)
    text_mid(c, x, y, WATCH_HINT, 14, P["MUTED"], P["BG"])
    draw_button(c, x - 16, y, "updown", P["BG"], h=18)


def draw_footer(c: Canvas, hint: str, P: dict, draw_hint) -> None:
    c.rect(0, 480 - FOOT_H, 640, FOOT_H, P["PANEL"])
    c.rect(0, 480 - FOOT_H, 640, 1, P["LINE"])
    draw_hint(c, hint, 480 - FOOT_H // 2, P["PANEL"], P["TEXT"])


def draw_seat(c: Canvas, box, pl: int, who: dict | None, P: dict, text_mid) -> None:
    """One card without its picture (pictures move, so the frame draws them).
    who: {"nick", "kind", "tag"} or None for a free seat."""
    x, y, w, h = box
    if who:
        c.round_rect(x, y, w, h, P["LINE"], 16)
        c.round_rect(x + 1, y + 1, w - 2, h - 2, P["PANEL"], 15)
        bg = P["PANEL"]
    else:
        bg = mix(P["BG"], P["PANEL"], 0.55)
        c.round_rect(x, y, w, h, bg, 14)
    draw_badge(c, x + 10, y + 10, pl, text_mid)
    cx = x + w / 2
    if who:
        text_mid(c, int(cx), y + 30 + BIG + 24, who.get("nick") or "Convidado", 16, P["TEXT"], bg,
                 max_w=w - 12, align="center")
        draw_tag(c, cx, y + 30 + BIG + 52, who.get("tag") or "", who.get("kind") or "wait", bg, P, text_mid, w - 6)
    else:
        draw_dashed_circle(c, cx, y + 30 + BIG / 2, BIG, mix(bg, KIND_RGB["wait"], 0.8))
        draw_tag(c, cx, y + 30 + BIG + 52, "esperando alguém", "wait", bg, P, text_mid, w - 6)


def draw_header(c: Canvas, title: str, pill: str, pill_fg, P: dict, text_mid) -> None:
    text_mid(c, 24, 28, title or "Jogo", 20, P["TEXT"], P["BG"], max_w=360)
    if pill:
        f = font(14)
        cw = f.width(pill) + 26
        c.round_rect(640 - 24 - cw, 14, cw, 28, P["PANEL"], 14)
        text_mid(c, int(640 - 24 - cw / 2), 28, pill, 14, pill_fg, P["PANEL"], align="center")


def draw_note(c: Canvas, text: str, P: dict, text_mid, eye: bool = False) -> None:
    """The line under the header: the colour legend, or (eye) what playing by video means."""
    x = 24 + (26 if eye else 0)
    lines = wrap_lines(text, 14, 640 - 24 - x, 3)
    y0 = 60 if len(lines) < 3 else 54
    if eye:
        draw_eye(c, 34, y0 + 1, P["MUTED"], P["BG"])
    for i, line in enumerate(lines):
        text_mid(c, x, y0 + i * 18, line, 14, P["MUTED"], P["BG"])


def short_game(name: str) -> str:
    """'Pokemon - Red Version (USA, Europe)' -> 'Red Version': fits the cable cards' boxes."""
    n = (name or "").split("(")[0].strip()
    return n.split(" - ", 1)[1].strip() if " - " in n else n


def seat_box(top: int, player: int):
    n = top
    gap = 12
    w = min({2: 204, 3: 184}.get(n, 146), (640 - 32 - gap * (n - 1)) // n)
    x0 = (640 - (w * n + gap * (n - 1))) // 2
    return x0 + (player - 1) * (w + gap), CARD_Y, w, CARD_H


def _tip(game: str) -> str:
    try:
        from .. import library
        return library.tip_for(game)
    except Exception:  # the lobby must draw even if the list is broken
        return ""


def video_note(host_nick: str, system: str, tip: str = "") -> str:
    """tip: how to join this game together; it takes the place of the lag warning (3 lines at most)."""
    port = "Este jogo é um port, então ele roda só no console de {n}. " if (system or "").lower() == "ports" \
        else "O jogo roda só no console de {n}. "
    return (f"Você vai jogar vendo a tela de {host_nick}. " + port.format(n=host_nick) +
            (tip or "Funciona, mas com um pouco mais de atraso e a imagem pode perder qualidade."))


def paint_guest(c: Canvas, room: dict, people: list, me_id, host_nick: str, faces, face_of, P: dict,
                draw_hint, draw_button, text_mid, video: bool, own: str = "") -> None:
    """own: "" / "can" (same file: X asks to play on this console) / "asked" (waiting for the host)."""
    """A guest's console in a friend's lobby: same cards as the owner's, no "Começar"."""
    lb = (room or {}).get("lobby") or {}
    c.wallpaper(P["BG"], P["ACCENT"]) if hasattr(c, "wallpaper") else c.fill(P["BG"])
    draw_header(c, lb.get("game") or "Jogo", f"Esperando {host_nick} começar", P["TEXT"], P, text_mid)
    if video:
        draw_note(c, video_note(host_nick, lb.get("system") or "", _tip(lb.get("game") or "")), P, text_mid, eye=True)
    else:
        draw_note(c, LEGEND_GUEST, P, text_mid)
    top = max(2, min(4, int(lb.get("max") or lb.get("top") or 2)))
    seats, watch = {}, []
    for x in people:
        kind = "host" if x.get("role") == "host" else ("video" if x.get("friend") else "web")
        nick = host_nick if kind == "host" else (x.get("nick") or "Convidado")
        if x.get("id") == me_id and kind != "host":
            nick += " (você)"
        who = {"nick": nick, "kind": kind, "tag": tag_text(kind, False, host_nick),
               "face": face_of(x) if face_of else "", "fid": x.get("friend") or ""}
        pl = 1 if kind == "host" else x.get("player")
        if pl and 1 <= pl <= top and pl not in seats:
            seats[pl] = who
        else:
            watch.append(who)
    for pl in range(1, top + 1):
        box = seat_box(top, pl)
        who = seats.get(pl)
        draw_seat(c, box, pl, who, P, text_mid)
        if who:
            x, y, w, _h = box
            _face(c, faces, who, x + w / 2, y + 30 + BIG / 2, BIG, P["PANEL"], text_mid)
    draw_strip_head(c, len(watch), P, text_mid, draw_button)
    step = SMALL + 12
    for i, who in enumerate(watch[:10]):
        _face(c, faces, who, 320 - (min(len(watch), 10) - 1) * step / 2 + i * step, STRIP_Y, SMALL, P["BG"], text_mid)
    if own == "can":
        draw_footer(c, "X Jogar no meu console   B Sair do lobby", P, draw_hint)
    elif own == "asked":
        draw_footer(c, f"Esperando {host_nick} responder   B Sair do lobby", P, draw_hint)
    else:
        draw_footer(c, "Y Chamar mais gente   B Sair do lobby", P, draw_hint)


def _face(c: Canvas, faces, who: dict, cx: float, cy: float, size: int, bg, text_mid) -> None:
    ring = ring_of(who.get("kind") or "wait")
    sp = None
    if faces is not None:
        _rw, _gap, inner = ring_parts(size)
        photo = faces.sprite(who.get("face") or "", who.get("nick") or "?", inner, bg, None, fid=who.get("fid") or "")
        if not getattr(photo, "letter", None):   # a real picture: keep it whole, the colour around it
            ringed(photo, ("face", who.get("face")), size, bg, ring).draw(c, cx, cy)
            return
        sp = photo
    if sp is None:
        solid = _bgra(ring) * size
        sp = disc_sprite(size, lambda y: solid, bg, ring, max(2, size // 22))
        sp.letter, sp.letter_bg = initial_of(who.get("nick")), ring
    elif getattr(sp, "letter", None):   # no photo: the initial on the person's colour
        key = ("init", sp.letter, size, bg, ring)
        sp2 = _PLACEHOLDER.get(key)
        if sp2 is None:
            solid = _bgra(ring) * size
            sp2 = disc_sprite(size, lambda y: solid, bg, ring, max(2, size // 22))
            sp2.letter, sp2.letter_bg = sp.letter, ring
            _PLACEHOLDER[key] = sp2
        sp = sp2
    sp.draw(c, cx, cy)
    if getattr(sp, "letter", None):
        text_mid(c, int(cx), int(cy), sp.letter, 30 if size >= 60 else 16, (255, 255, 255), sp.letter_bg,
                 align="center")


def paint_pair(c: Canvas, P: dict, title: str, pill: str, cards: list, ready: bool, footer: str, faces,
               text_mid, draw_hint, info: str = CABLE_INFO) -> None:
    """The link-cable lobby: two big cards (photo, name, Jogo, Save), the cable between them."""
    draw_header(c, title, pill, P["TEXT"], P, text_mid)
    lines = wrap_lines(info, 14, 592, 3)
    w, h, gap = 236, 250, 88
    block = h + 22 + 18 * len(lines)
    top = 56 + (480 - FOOT_H - 56 - block) // 2
    xs = (320 - gap // 2 - w, 320 + gap // 2)
    for x, who in zip(xs, cards):
        bg = P["PANEL"] if who else mix(P["BG"], P["PANEL"], 0.55)
        c.round_rect(x, top, w, h, P["LINE"] if who else bg, 18)
        c.round_rect(x + 1, top + 1, w - 2, h - 2, bg, 17)
        cx = x + w // 2
        if who:
            _face(c, faces, who, cx, top + 62, 92, bg, text_mid)
            text_mid(c, cx, top + 126, who["nick"], 20, P["TEXT"], bg, max_w=w - 20, align="center")
            if who["kind"] == "wait":
                draw_tag(c, cx, top + 154, who.get("state") or "convidado…", "wait", bg, P, text_mid, w - 20)
            for j, (label, val) in enumerate((("Jogo", who["game"]), ("Save", who["save"]))):
                by = top + 172 + j * 36
                box = mix(bg, P["BG"], 0.5)
                c.round_rect(x + 14, by, w - 28, 30, box, 10)
                text_mid(c, x + 26, by + 15, label, 14, P["MUTED"], box)
                text_mid(c, x + w - 26, by + 15, val, 14, P["TEXT"], box, max_w=w - 84, align="right")
        else:
            draw_dashed_circle(c, cx, top + 62, 92, mix(bg, KIND_RGB["wait"], 0.8))
            draw_tag(c, cx, top + 126, "esperando alguém", "wait", bg, P, text_mid, w - 20)
    # the cable: a line with a plug on each end, "ligado" under it once both are in
    cy = top + 62
    col = KIND_RGB["own"] if ready else mix(P["BG"], KIND_RGB["wait"], 0.8)
    x0, x1 = xs[0] + w + 8, xs[1] - 8
    c.rect(x0 + 8, cy - 1, x1 - x0 - 16, 3, col)
    c.round_rect(x0, cy - 6, 10, 13, col, 3)
    c.round_rect(x1 - 10, cy - 6, 10, 13, col, 3)
    text_mid(c, 320, cy + 20, "ligado" if ready else "esperando", 14, col, P["BG"], align="center")
    for i, line in enumerate(lines):
        text_mid(c, 320, top + h + 22 + i * 18, line, 14, P["MUTED"], P["BG"], align="center")
    draw_footer(c, footer, P, draw_hint)


def paint_npwait(c: Canvas, P: dict, game: dict, host: dict, me: dict, cable: bool, faces, draw_hint,
                 draw_button, text_mid) -> None:
    """A friend called this console to play on its own console (netplay or the cable): the same
    lobby look, from the guest's side. host/me: {"nick", "face", "fid"}."""
    c.wallpaper(P["BG"], P["ACCENT"])
    pill = f"Esperando {host['nick']} começar"
    if cable:
        cards = [dict(host, kind="own", game=f"o de {host['nick']}", save=f"o de {host['nick']}"),
                 dict(me, kind="own", game=short_game(game.get("name") or ""), save="o seu")]
        paint_pair(c, P, game.get("name") or "Jogo", pill, cards, True,
                   "B Sair do lobby", faces, text_mid, draw_hint,
                   info="Cada um joga o próprio jogo, com o próprio save. Os jogos abrem sozinhos "
                        f"quando {host['nick']} começar.")
        return
    draw_header(c, game.get("name") or "Jogo", pill, P["TEXT"], P, text_mid)
    draw_note(c, "Vocês têm o mesmo arquivo do jogo: cada um joga no próprio console, sem atraso de imagem. "
                 f"O jogo abre sozinho quando {host['nick']} começar.", P, text_mid)
    for pl, who in ((1, dict(host, kind="host", tag=tag_text("host", False, host["nick"]))),
                    (2, dict(me, nick=me["nick"] + " (você)", kind="own", tag=tag_text("own", False, host["nick"])))):
        box = seat_box(2, pl)
        draw_seat(c, box, pl, who, P, text_mid)
        x, y, w, _h = box
        _face(c, faces, who, x + w / 2, y + 30 + BIG / 2, BIG, P["PANEL"], text_mid)
    draw_footer(c, "B Sair do lobby", P, draw_hint)


class Avatars:
    """Pictures of the people in the room, fetched once (by their hash) and cut round."""

    def __init__(self, fetch, on_ready=None, faces=None):
        self.fetch = fetch            # fetch(client id) -> image bytes or None
        self.on_ready = on_ready
        self.faces = faces            # profile pictures (faces.Faces): this console's and friends'
        self.files: dict = {}         # hash -> local file
        self.pending: set = set()
        self.cache: dict = {}         # (key, size, ring, bg) -> Sprite
        self.lock = threading.Lock()

    def want(self, cid: str, h: str) -> None:
        if not h or h in self.files or h in self.pending:
            return
        self.pending.add(h)
        threading.Thread(target=self._get, args=(cid, h), daemon=True).start()

    def _get(self, cid: str, h: str) -> None:
        try:
            data = self.fetch(cid)
            if data:
                path = os.path.join(tempfile.gettempdir(), f"sb-avatar-{h}.img")
                with open(path, "wb") as f:
                    f.write(data)
                with self.lock:
                    self.files[h] = path
                if self.on_ready:
                    self.on_ready()
        finally:
            self.pending.discard(h)

    def sprite(self, person: dict, size: int, bg, ring) -> Sprite:
        face = person.get("face") or ""
        if face and self.faces is not None and not (person.get("avatar") or {}).get("img"):
            # a profile picture ("preset:..." / "img:..."): the console's own or a friend's
            return self.faces.sprite(face, person.get("nick") or "?", size, bg, ring, fid=person.get("fid") or "")
        av = person.get("avatar") or {}
        h = av.get("img") or ""
        path = self.files.get(h) if h else None
        key = (h if path else "init:" + initial_of(person.get("nick")) + ":" + str(av.get("color")),
               size, ring, bg)
        sp = self.cache.get(key)
        if sp is not None:
            return sp
        thumb = None
        if path:
            from . import thumbs
            thumb = thumbs.load(path, size, size, bg, cache_dir=thumbs.CACHE_DIR / "avatars")
        if thumb is not None:
            rows = thumb.rows
            sp = disc_sprite(size, lambda y: rows[y], bg, ring, max(2, size // 22))
        else:
            col = AVATAR_RGB.get(av.get("color"), (124, 92, 246))
            solid = _bgra(col) * size
            sp = disc_sprite(size, lambda y: solid, bg, ring, max(2, size // 22))
            sp.letter = initial_of(person.get("nick"))
            sp.letter_bg = col
        if len(self.cache) > 160:
            self.cache.clear()
        self.cache[key] = sp
        return sp


class Lobby:
    def __init__(self, game: dict, need: int, top: int, host: dict, avatars: Avatars, palette: dict):
        self.game, self.need, self.top = game, need, max(1, min(top, 4))
        self.host = host              # {"nick", "avatar", "face"}: the console, always P1
        self.face_of = None           # friend id -> their picture reference (set by the menu)
        self.av = avatars
        self.pal = palette
        self.people: list = []        # guests from the server (role guest)
        self.seated = 1
        self.chat_seen = None         # last chat number shown (None until the first state)
        self.asks: list = []          # friends' consoles asking to play on their own (same file)
        self.bubbles: dict = {}       # person id -> (text, until)
        self.pos: dict = {}           # person id -> (x, y, size) where it is drawn now
        self.fly: dict = {}           # person id -> (from x, y, s, to x, y, s, t0)
        self.snap: Canvas | None = None
        self.snap_key = None
        self.room_on = None
        self.invited: list = []       # friends called from "Jogar junto": {fid, nick, t, state}
        self.started = time.monotonic()
        self._retarget(self.started)  # P1 is there from the start

    # -- state from the server ----------------------------------------------------------
    def update(self, st: dict) -> bool:
        """Take /api/lobby's answer; True when something on the screen changed."""
        if not st:
            return False
        changed = st.get("room_on") != self.room_on
        self.room_on = st.get("room_on")
        asks = [a for a in st.get("asks") or [] if isinstance(a, dict)]
        if [a.get("id") for a in asks] != [a.get("id") for a in self.asks]:
            changed = True
        self.asks = asks
        guests = [p for p in st.get("people") or [] if p.get("role") == "guest"]
        for p in guests:
            if p.get("friend") and self.face_of:
                p["face"], p["fid"] = self.face_of(p["friend"]), p["friend"]
        seated = int(st.get("seated") or 1)
        changed = changed or seated != self.seated
        self.seated = seated
        now = time.monotonic()

        def sig(ps):
            return [(p.get("id"), p.get("player"), p.get("nick"), (p.get("avatar") or {}).get("img")) for p in ps]
        moved = sig(guests) != sig(self.people)
        self.people = guests
        for p in guests:
            self.av.want(p["id"], (p.get("avatar") or {}).get("img"))
        for p in st.get("people") or []:   # the owner's page photo is the console's (P1)
            if p.get("role") == "host" and (p.get("avatar") or {}) and not self.host.get("avatar"):
                self.host["avatar"] = p["avatar"]
                self.host["id"] = p["id"]
                self.av.want(p["id"], (p.get("avatar") or {}).get("img"))
                moved = True
        chat = st.get("chat") or []
        if self.chat_seen is None:
            self.chat_seen = max([m.get("n", 0) for m in chat] or [0])
        for m in chat:
            if m.get("n", 0) > self.chat_seen:
                self.chat_seen = m["n"]
                self.bubbles[m.get("from")] = (m.get("text") or "", now + BUBBLE_S)
                changed = True
        if moved:
            self._retarget(now)
        return changed or moved

    # -- layout --------------------------------------------------------------------------
    def card_box(self, player: int):
        return seat_box(self.top, player)

    def seat_target(self, player: int):
        x, y, w, _h = self.card_box(player)
        return (x + w / 2, y + 30 + BIG / 2, BIG)

    def watchers(self) -> list:
        return [p for p in self.people if not p.get("player") or p.get("player") > self.top]

    def strip_target(self, i: int, n: int):
        step = SMALL + 12
        x0 = 320 - (n - 1) * step / 2
        return (x0 + i * step, STRIP_Y, SMALL)

    def targets(self) -> dict:
        out = {"host": self.seat_target(1)}
        for p in self.people:
            pl = p.get("player") or 0
            if 2 <= pl <= self.top:
                out[p["id"]] = self.seat_target(pl)
        w = self.watchers()
        for i, p in enumerate(w):
            out[p["id"]] = self.strip_target(i, len(w))
        return out

    def _retarget(self, now: float) -> None:
        tg = self.targets()
        for pid, t in tg.items():
            cur = self.pos.get(pid)
            if cur is None:  # just arrived: grows from small where it lands
                self.fly[pid] = (t[0], t[1], 12, t[0], t[1], t[2], now)
            elif cur != t:
                fx, fy, fs = self._now_pos(pid, now)
                self.fly[pid] = (fx, fy, fs, t[0], t[1], t[2], now)
            self.pos[pid] = t
        for pid in [k for k in self.pos if k not in tg]:
            self.pos.pop(pid, None)
            self.fly.pop(pid, None)
        self.snap_key = None

    def _now_pos(self, pid, now):
        f = self.fly.get(pid)
        if not f:
            return self.pos.get(pid)
        fx, fy, fs, tx, ty, ts, t0 = f
        k = ease_out((now - t0) / FLY_S)
        return (fx + (tx - fx) * k, fy + (ty - fy) * k, fs + (ts - fs) * k)

    def moving(self) -> bool:
        now = time.monotonic()
        for pid, f in list(self.fly.items()):
            if now - f[6] >= FLY_S:
                self.fly.pop(pid, None)
        return bool(self.fly)

    def ready_invites(self) -> int:
        """Friends who accepted to play on their own console (netplay): they count as players."""
        return sum(1 for i in self.invited if i.get("ready"))

    def can_start(self) -> bool:
        return self.seated + self.ready_invites() >= self.need

    # -- drawing --------------------------------------------------------------------------
    def _person(self, pid):
        if pid == "host":
            return {"id": "host", "nick": self.host.get("nick") or "Console", "player": 1,
                    "avatar": self.host.get("avatar") or {}, "face": self.host.get("face") or ""}
        return next((p for p in self.people if p["id"] == pid), None)

    def kind_of(self, person: dict) -> str:
        """host (this console), video (a friend's console playing on this screen), web (a browser)."""
        if person.get("id") == "host":
            return "host"
        return "video" if person.get("friend") else "web"

    @property
    def cable(self) -> bool:
        """A Game Boy link-cable game: two consoles, each with its own game (the two-card lobby)."""
        from ..netplay import cable_ok
        return bool(self.game.get("link")) and cable_ok(self.game.get("system"), self.game.get("name", ""))

    def invite_seats(self) -> dict:
        """player -> invitation, on the free seats in order (an invited friend holds a seat)."""
        taken = {p.get("player") for p in self.people if p.get("player")}
        free = [pl for pl in range(2, self.top + 1) if pl not in taken]
        return dict(zip(free, self.invited))

    def _paint_static(self, c: Canvas, draw_hint, draw_button, text_mid) -> None:
        text_mid = _intx(text_mid)
        P = self.pal
        c.wallpaper(P["BG"], P["ACCENT"])
        if self.cable:
            self._paint_cable(c, draw_hint, text_mid)
            return
        chip = f"Sala ● {1 + len(self.people)} na sala"
        if self.room_on is False:
            chip = "Sala desligada"
        draw_header(c, self.game.get("name") or "Jogo", chip,
                    P["OK"] if self.room_on is not False else P["BAD"], P, text_mid)
        draw_note(c, LEGEND, P, text_mid)
        guests = {p.get("player"): p for p in self.people if p.get("player")}
        inv = self.invite_seats()
        host_nick = self.host.get("nick") or "Console"
        for pl in range(1, self.top + 1):
            box = self.card_box(pl)
            if pl == 1:
                who = {"nick": host_nick, "kind": "host", "tag": tag_text("host", True, host_nick)}
            elif guests.get(pl):
                g = guests[pl]
                k = self.kind_of(g)
                who = {"nick": g.get("nick") or "Convidado", "kind": k, "tag": tag_text(k, True, host_nick)}
            elif inv.get(pl):
                i = inv[pl]
                k = "own" if i.get("ready") else "wait"
                who = {"nick": i["nick"], "kind": k, "tag": tag_text(k, True, host_nick, i.get("state", ""))}
            else:
                who = None
            draw_seat(c, box, pl, who, P, text_mid)
            i = inv.get(pl)
            if i and pl not in guests:   # a called friend: their picture, drawn here (it does not move)
                x, y, w, _h = box
                _face(c, self.av.faces, {"nick": i["nick"], "kind": who["kind"], "fid": i.get("fid") or "",
                                         "face": self.face_of(i["fid"]) if self.face_of and i.get("fid") else ""},
                      x + w / 2, y + 30 + BIG / 2, BIG, P["PANEL"], text_mid)
        draw_strip_head(c, len(self.watchers()), P, text_mid, draw_button)
        hint = ("A Começar   Y Chamar mais gente   B Fechar lobby" if self.can_start() else
                f"A {lobby_missing(seats_needed(self.seated + self.ready_invites(), self.need))}"
                "   Y Chamar mais gente   B Fechar lobby")
        draw_footer(c, hint, P, draw_hint)

    def _paint_cable(self, c: Canvas, draw_hint, text_mid) -> None:
        """Two big cards (this console and the friend), the cable between them."""
        friend = self.invited[0] if self.invited else None
        ready = bool(friend and friend.get("ready"))
        host_nick = self.host.get("nick") or "Console"
        cards = [
            {"nick": host_nick, "face": self.host.get("face") or "", "fid": "",
             "game": short_game(self.game.get("name") or ""), "save": "o seu", "kind": "own"},
            ({"nick": friend["nick"], "face": self.face_of(friend["fid"]) if self.face_of else "",
              "fid": friend["fid"], "game": short_game(friend.get("game") or "") or f"o de {friend['nick']}",
              "save": f"o de {friend['nick']}", "kind": "own" if ready else "wait",
              "state": friend.get("state") or "convidado…"} if friend else None),
        ]
        paint_pair(c, self.pal, self.game.get("name") or "Jogo", "Cabo link", cards, ready,
                   "A Abrir os dois jogos   B Fechar lobby", self.av.faces, text_mid, draw_hint)

    def draw(self, c: Canvas, draw_hint, draw_button, text_mid) -> None:
        tm = _intx(text_mid)
        P = self.pal
        key = (tuple((p["id"], p.get("player"), p.get("nick")) for p in self.people), self.seated,
               self.room_on, self.host.get("nick"), tuple((i["fid"], i["state"], bool(i.get("ready"))) for i in self.invited))
        if self.snap is None or self.snap_key != key:
            self.snap = Canvas(c.w, c.h)
            self._paint_static(self.snap, draw_hint, draw_button, text_mid)
            self.snap_key = key
        c.buf[:] = self.snap.buf
        now = time.monotonic()
        if self.cable:   # the two-card lobby: everything is in the snapshot
            return
        # avatars: still ones on their place, flying ones in between (drawn last, on top)
        for pid in sorted(self.pos, key=lambda k: k in self.fly):
            person = self._person(pid)
            if person is None:
                continue
            x, y, s = self._now_pos(pid, now)
            flying = pid in self.fly
            size = max(12, int(round(s / 12.0)) * 12) if flying else int(s)
            on_seat = size > (BIG + SMALL) / 2
            bg = P["PANEL"] if on_seat else P["BG"]
            ring = ring_of(self.kind_of(person))
            _rw, _gap, inner = ring_parts(size)
            sp = self.av.sprite(person, inner, bg, None)
            letter = getattr(sp, "letter", None)
            if not letter:   # a real picture: whole, with the colour in a ring around it
                sp = ringed(sp, ("av", person.get("face") or (person.get("avatar") or {}).get("img")), size, bg, ring)
            if letter:   # no photo: the initial on the person's colour
                key = ("init", letter, size, bg, ring)
                sp = _PLACEHOLDER.get(key)
                if sp is None:
                    solid = _bgra(ring) * size
                    sp = disc_sprite(size, lambda y, row=solid: row, bg, ring, max(2, size // 22))
                    sp.letter, sp.letter_bg = letter, ring
                    _PLACEHOLDER[key] = sp
            sp.draw(c, x, y)
            if letter and size >= 24:
                tm(c, x, y, letter, 30 if size >= 60 else 16, (255, 255, 255), ring, align="center")
        # chat bubbles over their authors
        for pid, (txt, until) in list(self.bubbles.items()):
            if now > until:
                self.bubbles.pop(pid, None)
                continue
            where = self.pos.get(pid) or (self.pos.get("host") if pid and pid == self.host.get("id") else None)
            if not where:
                continue
            self._bubble(c, where[0], where[1] - where[2] / 2 - 2, txt)

    def has_bubbles(self) -> bool:
        return bool(self.bubbles)

    def _bubble(self, c: Canvas, cx: float, bottom: float, text: str) -> None:
        f = font(14)
        t = text
        if f.width(t) > 220:
            while len(t) > 1 and f.width(t + "…") > 220:
                t = t[:-1]
            t += "…"
        w, h = f.width(t) + 20, 26
        x = int(max(6, min(640 - 6 - w, cx - w / 2)))
        y = int(max(4, bottom - h - 7))
        bg = (250, 250, 252)
        c.round_rect(x, y, w, h, bg, 12)
        tx = int(max(x + 12, min(x + w - 12, cx)))
        for i in range(7):  # the tail, pointing down at the avatar
            c.rect(tx - 6 + i, y + h + i - 1, max(1, 12 - 2 * i), 1, bg)
        c.text(x + 10, y + 2, t, 14, (30, 30, 40), bg)


def ask_text(nick: str) -> str:
    return (f"{nick} tem o mesmo arquivo do jogo e quer jogar no próprio console, sem atraso de imagem. "
            "O jogo e o save continuam os seus.")


def draw_ask(c: Canvas, ask: dict, P: dict, text_mid, draw_hint, wrap) -> None:
    """The host's question when a friend asks "jogar no meu console" (over the lobby)."""
    x, y, w, h = 60, 150, 520, 180
    c.round_rect(x - 2, y - 2, w + 4, h + 4, KIND_RGB["own"], 18)
    c.round_rect(x, y, w, h, P["PANEL"], 16)
    text_mid(c, x + 24, y + 30, "Jogar no próprio console?", 20, P["TEXT"], P["PANEL"])
    for i, t in enumerate(wrap(ask_text(ask.get("nick") or "Amigo"), 16, w - 48, 3)):
        text_mid(c, x + 24, y + 66 + i * 22, t, 16, P["MUTED"], P["PANEL"])
    draw_hint(c, "A Aceitar   B Agora não", y + h - 28, P["PANEL"], P["TEXT"])


def draw_pick(c: Canvas, title: str, note: str, rows: list, sel: int, P: dict, text_mid, draw_hint) -> None:
    """A small list over the lobby (the guest's "Chamar mais gente")."""
    n = min(len(rows), 5)
    x, w, h = 90, 460, 110 + n * 34
    y = (480 - h) // 2
    c.round_rect(x - 2, y - 2, w + 4, h + 4, P["ACCENT"], 18)
    c.round_rect(x, y, w, h, P["PANEL"], 16)
    text_mid(c, x + 22, y + 26, title, 20, P["TEXT"], P["PANEL"])
    text_mid(c, x + 22, y + 52, note, 14, P["MUTED"], P["PANEL"])
    top = max(0, min(sel - 2, len(rows) - n))
    for i, name in enumerate(rows[top:top + n]):
        ry = y + 72 + i * 34
        on = top + i == sel
        if on:
            c.round_rect(x + 14, ry, w - 28, 30, P["ACCENT"], 10)
        text_mid(c, x + 28, ry + 15, name, 16, P["BG"] if on else P["TEXT"], P["ACCENT"] if on else P["PANEL"])
    draw_hint(c, "A Chamar   B Voltar", y + h - 18, P["PANEL"], P["TEXT"])
