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
CARD_Y, CARD_H = 92, 214
BIG, SMALL = 84, 36   # avatar sizes: on a seat, in the strip
STRIP_Y = 378         # centre of the strip's avatars (lower, close to the footer)
FOOT_H = 40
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


def initial_of(nick: str) -> str:
    for ch in nick or "":
        if ch.isalnum():
            return ch.upper()
    return "?"


class Avatars:
    """Pictures of the people in the room, fetched once (by their hash) and cut round."""

    def __init__(self, fetch, on_ready=None):
        self.fetch = fetch            # fetch(client id) -> image bytes or None
        self.on_ready = on_ready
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
        self.host = host              # {"nick", "avatar"}: the console, always P1
        self.av = avatars
        self.pal = palette
        self.people: list = []        # guests from the server (role guest)
        self.seated = 1
        self.chat_seen = None         # last chat number shown (None until the first state)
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
        guests = [p for p in st.get("people") or [] if p.get("role") == "guest"]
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
        n = self.top
        gap = 12
        w = min(146, (640 - 32 - gap * (n - 1)) // n)
        x0 = (640 - (w * n + gap * (n - 1))) // 2
        return x0 + (player - 1) * (w + gap), CARD_Y, w, CARD_H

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
                    "avatar": self.host.get("avatar") or {}}
        return next((p for p in self.people if p["id"] == pid), None)

    def invite_seats(self) -> dict:
        """player -> invitation, on the free seats in order (an invited friend holds a seat)."""
        taken = {p.get("player") for p in self.people if p.get("player")}
        free = [pl for pl in range(2, self.top + 1) if pl not in taken]
        return dict(zip(free, self.invited))

    def _paint_static(self, c: Canvas, draw_hint, draw_button, text_mid) -> None:
        text_mid = _intx(text_mid)
        P = self.pal
        c.wallpaper(P["BG"], P["ACCENT"])
        # title: the game, its system, and how many are in the room
        text_mid(c, 24, 30, self.game.get("name") or "Jogo", 20, P["TEXT"], P["BG"], max_w=400)
        sysname = (self.game.get("system") or "").upper()
        chip = f"Sala ● {1 + len(self.people)} na sala"
        if self.room_on is False:
            chip = "Sala desligada"
        f = font(14)
        cw = f.width(chip) + 24
        c.round_rect(640 - 24 - cw, 16, cw, 28, P["PANEL"], 14)
        text_mid(c, 640 - 24 - cw / 2, 30, chip, 14, P["OK"] if self.room_on is not False else P["BAD"],
                 P["PANEL"], align="center")
        if sysname:
            text_mid(c, 24, 60, f"{sysname} · até {self.top} jogadores · começa com {self.need}", 14,
                     P["MUTED"], P["BG"])
        guests = {p.get("player"): p for p in self.people if p.get("player")}
        inv = self.invite_seats()
        for pl in range(1, self.top + 1):
            x, y, w, h = self.card_box(pl)
            col = PLAYER_RGB[pl]
            who = {"nick": self.host.get("nick") or "Console"} if pl == 1 else guests.get(pl)
            empty_bg = mix(P["BG"], P["PANEL"], 0.55)
            if who:
                c.round_rect(x - 2, y - 2, w + 4, h + 4, col, 16)
                c.round_rect(x, y, w, h, P["PANEL"], 14)
            else:  # free seat: dashed outline
                c.round_rect(x, y, w, h, empty_bg, 14)
                dash = mix(P["LINE"], col, 0.5)
                for i in range(x + 14, x + w - 14, 12):
                    c.rect(i, y, 6, 2, dash)
                    c.rect(i, y + h - 2, 6, 2, dash)
                for j in range(y + 14, y + h - 14, 12):
                    c.rect(x, j, 2, 6, dash)
                    c.rect(x + w - 2, j, 2, 6, dash)
            bg = P["PANEL"] if who else empty_bg
            c.round_rect(x + 10, y + 10, 34, 20, col, 10)
            text_mid(c, x + 27, y + 20, f"P{pl}", 14, (255, 255, 255), col, align="center")
            if who:
                nick = who.get("nick") or "Convidado"
                text_mid(c, x + w / 2, y + 30 + BIG + 26, nick, 16, P["TEXT"], bg, max_w=w - 12, align="center")
                sub = "Console" if pl == 1 else "Pronto"
                text_mid(c, x + w / 2, y + 30 + BIG + 50, sub, 14, P["OK"] if pl > 1 else P["MUTED"], bg,
                         align="center")
            else:
                cx, cy = x + w / 2, y + 30 + BIG / 2
                ph = mix(bg, P["LINE"], 0.35)
                key = ("ph", ph, bg)
                if key not in _PLACEHOLDER:  # a plain disc, made once (round_rect is slow at this size)
                    _PLACEHOLDER[key] = disc_sprite(BIG, lambda y, row=_bgra(ph) * BIG: row, bg)
                _PLACEHOLDER[key].draw(c, cx, cy)
                i = inv.get(pl)
                if i:  # a friend was called: their initial, nick and the answer so far
                    text_mid(c, cx, cy, (i["nick"][:1] or "?").upper(), 30, P["TEXT"], ph, align="center")
                    text_mid(c, cx, y + 30 + BIG + 26, i["nick"], 16, P["TEXT"], bg, max_w=w - 12, align="center")
                    text_mid(c, cx, y + 30 + BIG + 50, i["state"], 14,
                             P["OK"] if i["state"].startswith(("aceitou", "pronto")) else P["MUTED"], bg,
                             align="center")
                else:
                    text_mid(c, cx, cy, "+", 30, P["MUTED"], ph, align="center")
        # the strip of people watching
        w = self.watchers()
        label = f"Assistindo ({len(w)})" if w else "Ninguém assistindo"
        text_mid(c, 320, STRIP_Y - SMALL / 2 - 16, label, 14, P["MUTED"], P["BG"], align="center")
        # footer: A starts (lit only with enough players), B back
        c.rect(0, 480 - FOOT_H, 640, FOOT_H, P["PANEL"])
        c.rect(0, 480 - FOOT_H, 640, 1, P["LINE"])
        fy = 480 - FOOT_H // 2
        if self.can_start():
            a_label, a_fg = f"Começar com {self.seated + self.ready_invites()}", P["TEXT"]
        else:
            miss = seats_needed(self.seated + self.ready_invites(), self.need)
            a_label, a_fg = lobby_missing(miss), mix(P["PANEL"], P["MUTED"], 0.6)
        f16 = font(16)
        more = "Chamar mais gente"
        total = 24 + 8 + f16.width(a_label) + 32 + 24 + 8 + f16.width(more) + 32 + 24 + 8 + f16.width("Voltar")
        x = (640 - total) // 2
        draw_button(c, x + 12, fy, "A", P["PANEL"])
        if not self.can_start():  # the A button looks off until it can start
            pb = (P["PANEL"][2], P["PANEL"][1], P["PANEL"][0])
            for yy in range(fy - 12, fy + 12):
                o = yy * c.pitch + x * 4
                row = c.buf[o:o + 24 * 4]
                for i in range(0, len(row), 4):
                    for k in range(3):
                        row[i + k] = (row[i + k] + pb[k] * 2) // 3
                c.buf[o:o + 24 * 4] = row
        x += 32
        x += text_mid(c, x, fy, a_label, 16, a_fg, P["PANEL"]) + 32
        draw_button(c, x + 12, fy, "Y", P["PANEL"])
        x += 32
        x += text_mid(c, x, fy, more, 16, P["TEXT"], P["PANEL"]) + 32
        draw_button(c, x + 12, fy, "B", P["PANEL"])
        text_mid(c, x + 32, fy, "Voltar", 16, P["TEXT"], P["PANEL"])

    def draw(self, c: Canvas, draw_hint, draw_button, text_mid) -> None:
        tm = _intx(text_mid)
        P = self.pal
        key = (tuple((p["id"], p.get("player"), p.get("nick")) for p in self.people), self.seated,
               self.room_on, self.host.get("nick"), tuple((i["fid"], i["state"]) for i in self.invited))
        if self.snap is None or self.snap_key != key:
            self.snap = Canvas(c.w, c.h)
            self._paint_static(self.snap, draw_hint, draw_button, text_mid)
            self.snap_key = key
        c.buf[:] = self.snap.buf
        now = time.monotonic()
        # waiting dots on free seats
        dots = int((now - self.started) * 3) % 4
        guests = {p.get("player") for p in self.people} | set(self.invite_seats())
        for pl in range(2, self.top + 1):
            if pl not in guests:
                x, y, w, _h = self.card_box(pl)
                bg = mix(P["BG"], P["PANEL"], 0.55)
                tm(c, x + w / 2 - 34, y + 30 + BIG + 30, "esperando" + "." * dots, 14, P["MUTED"], bg)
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
            ring = PLAYER_RGB.get(person.get("player") or 0, P["LINE"])
            sp = self.av.sprite(person, size, bg, ring)
            sp.draw(c, x, y)
            letter = getattr(sp, "letter", None)
            if letter and size >= 24:
                tm(c, x, y, letter, 30 if size >= 60 else 16, (255, 255, 255), sp.letter_bg, align="center")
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
