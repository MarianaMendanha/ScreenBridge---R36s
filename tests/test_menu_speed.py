"""Console menu: the screens that keep painted pieces (cards, list lines, whole frames of Tema)
must come out exactly as if everything were painted again on every press."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge.console_ui import __main__ as menu  # noqa: E402
from screenbridge.console_ui import gamemenu, theme as themes  # noqa: E402
from screenbridge.console_ui import render  # noqa: E402
from screenbridge.console_ui.render import Canvas, mix, px  # noqa: E402
import math  # noqa: E402

THEMES = [(name, ap) for name in list(themes._TINTS)[:3] for ap in ("dark", "light")]


def app():
    ctl = mock.Mock()
    ctl.status.return_value = menu.MenuApp._demo_status()
    a = menu.MenuApp(ctl, demo=True)
    a.screen = "games"
    return a


def ref_cards(c, cards, sel, boxes, P, fill=None):
    """Every card painted straight onto the screen, no copies."""
    for i, card in enumerate(cards):
        x, y, w, h = boxes[i]
        gamemenu._paint_card(c, card, i == sel, x, y, w, h, P, fill or {})


def painted(draw):
    """The frame `draw` makes with nothing kept from before."""
    c = Canvas(menu.W, menu.H)
    with mock.patch.object(gamemenu, "draw_cards", ref_cards), \
            mock.patch.object(gamemenu, "_chrome", lambda _c, _key, paint: paint()):
        draw(c)
    return bytes(c.buf)


def ref_jinv(a, c, P):
    """Convites recebidos as it was painted up to 0.2.39."""
    c.fill(P["BG"])
    c.text(20, 14, "Convites recebidos", 20, P["TEXT"], P["BG"])
    rows = a.invite_rows()
    if not rows:
        c.text(320, 200, "Nenhum convite agora.", 16, P["MUTED"], P["BG"], align="center")
    for i, (_key, text) in enumerate(rows[:7]):
        y = 56 + i * 52
        on = i == a.ji_sel % max(1, len(rows))
        bg = mix(P["PANEL"], gamemenu.PINK, 0.18) if on else P["PANEL"]
        c.round_rect(20, y, 600, 46, gamemenu.PINK if on else P["LINE"], 14)
        c.round_rect(22 if on else 21, y + (2 if on else 1), 596 if on else 598, 42 if on else 44, bg, 12)
        c.text(36, y + 12, text, 16, P["TEXT"], bg, max_w=560)
    gamemenu.footer(c, P, menu.draw_hint, "Cima/Baixo Escolher   A Entrar   Y Recusar   B Voltar" if rows
                    else "B Voltar")


def ref_jpick_rows(a, c):
    """The friends' lines of "Convidar amigos" as they were painted up to 0.2.39."""
    rows = a.online_friends()
    y = 120
    for i, (fid, nick, pres) in enumerate(rows[:7]):
        sel = i == a.j_psel % len(rows)
        bg = menu.PANEL if sel else menu.BG
        c.round_rect(16, y, menu.W - 32, 40, bg, 10)
        if sel:
            c.round_rect(16, y, 5, 40, menu.together.PINK, 2)
        box = menu.OK if fid in a.j_marks else menu.LINE
        c.round_rect(32, y + 10, 20, 20, box, 5)
        if fid in a.j_marks:
            menu.text_mid(c, 42, y + 20, "✓", 16, menu.DARK, box, align="center")
        c.text(64, y + 8, nick, 16, menu.TEXT, bg, max_w=360)
        label = {"online": "online", "away": "fora agora", "off": "desligado"}.get(pres, "…")
        c.text(menu.W - 32, y + 10, label, 14, menu.OK if pres == "online" else menu.MUTED, bg, align="right")
        y += 44


def ref_wallpaper(w, h, bg, accent):
    """The wallpaper computed point by point, as up to 0.2.39."""
    light = (bg[0] + bg[1] + bg[2]) / 3 > 180
    buf = bytearray(w * h * 4)
    step = 4
    for y in range(0, h, step):
        ty = y / max(1, h - 1)
        base = mix(bg, accent, (0.08 + 0.18 * (1 - ty)) if light else (0.05 + 0.06 * (1 - ty)))
        cap = 0.58 if light else 0.50
        row = bytearray()
        for x in range(0, w, step):
            tx = x / max(1, w - 1)
            k = math.exp(-((tx - 0.12) ** 2 + (ty - 0.08) ** 2) / 0.06) * (0.50 if light else 0.42)
            k += math.exp(-((tx - 0.92) ** 2 + (ty - 0.88) ** 2) / 0.08) * (0.38 if light else 0.32)
            if light:
                k += math.exp(-((tx - 0.78) ** 2 + (ty - 0.16) ** 2) / 0.07) * 0.22
            row += px(mix(base, accent, min(cap, k))) * step
        band = bytes(row[:w * 4])
        for dy in range(step):
            if y + dy < h:
                buf[(y + dy) * w * 4:(y + dy + 1) * w * 4] = band
    return bytes(buf)


def ref_logo_sample(u, v, a, b, bg):
    """The logo's colour at (u, v), as up to 0.2.39."""
    if not themes._in_rrect(u, v, 2, 2, 60, 60, 16):
        return bg
    t = ((u - 2) + (v - 2)) / 120
    col = [a[i] + (b[i] - a[i]) * t for i in range(3)]

    def over(c, alpha):
        for i in range(3):
            col[i] += (c - col[i]) * alpha
    if v < 35:                                   # glass shine
        over(255, 0.38 * (1 - (v - 2) / 33))
    if not themes._in_rrect(u, v, 3.2, 3.2, 57.6, 57.6, 14.8):  # rim
        over(255, 0.28)
    if themes._in_rrect(u, v, 9.5, 33.5, 21, 17, 5.1) and not themes._in_rrect(u, v, 12.5, 36.5, 15, 11, 2.1):
        over(255, 1)                              # console (outline)
    elif themes._in_rrect(u, v, 30.5, 14.5, 23.5, 18, 4.2):
        over(255, 1)                              # big screen
    else:
        for cx, cy, r, al in ((18.5, 29.2, 1.35, .7), (20.6, 23.6, 1.75, .85), (25.2, 19.6, 2.15, 1)):
            if (u - cx) ** 2 + (v - cy) ** 2 <= r * r:
                over(255, al)
    return col


def ref_logo(size, a, b, bg, ss=4):
    """The logo sampled point by point, as up to 0.2.39."""
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            acc = [0.0, 0.0, 0.0]
            for sy in range(ss):
                for sx in range(ss):
                    c = ref_logo_sample((x + (sx + 0.5) / ss) * 64 / size, (y + (sy + 0.5) / ss) * 64 / size,
                                            a, b, bg)
                    for i in range(3):
                        acc[i] += c[i]
            row.append(px(tuple(min(255, round(acc[i] / (ss * ss))) for i in range(3))))
        rows.append(b"".join(row))
    return tuple(rows)


class TestKeptPiecesLookTheSame(unittest.TestCase):
    def tearDown(self):
        menu.use_theme(None)

    def test_how_to_play_and_the_other_card_screens(self):
        a = app()
        c = Canvas(menu.W, menu.H)   # one canvas for every frame, as in the menu's loop
        cover = [bytes(range(176))] * 44
        for name, ap in THEMES:
            menu.use_theme({"theme": name, "appearance": ap})
            P = a._gm_pal()
            for g in menu.GAMES_DEMO[:2] + [g for g in menu.GAMES_DEMO if g["link"]]:
                for online in (0, 3):
                    for sel in (0, 1, 2, 3, 2, 1):
                        sel %= len(gamemenu.play_cards(g))
                        for cv in (None, cover):
                            def draw(cc, g=g, sel=sel, online=online, cv=cv, P=P):
                                gamemenu.draw_play(cc, g, sel, P, cv, online, menu.draw_hint)
                            draw(c)
                            self.assertEqual(bytes(c.buf), painted(draw), (name, ap, g["name"], online, sel, cv))
            for sel in (0, 1, 2, 1):
                def more(cc, sel=sel, P=P):
                    gamemenu.draw_more(cc, sel, P, 2, menu.draw_hint)
                more(c)
                self.assertEqual(bytes(c.buf), painted(more))
            for invites in (0, 1, 4):
                for sel in (0, 1, 0):
                    def join(cc, sel=sel, invites=invites, P=P):
                        gamemenu.draw_join(cc, sel, P, invites, menu.draw_hint)
                    join(c)
                    self.assertEqual(bytes(c.buf), painted(join), (invites, sel))

    def test_how_to_play_through_the_menu_and_prebake(self):
        a = app()
        c = Canvas(menu.W, menu.H)
        g = next(g for g in menu.GAMES_DEMO if g["players"] >= 4)
        a.open_play(g)
        a.draw(c)
        while a.prebake():   # the menu is still: the cards of the next presses get painted
            pass
        before = len(gamemenu._CARDS)
        for action in ("down", "down", "down", "up", "up"):
            a.act(action)
            self.assertEqual(a.screen, "gplay")
            a.draw(c)
            ref = painted(a._draw_gm)
            self.assertEqual(bytes(c.buf), ref, (action, a.gp_sel))
        self.assertEqual(len(gamemenu._CARDS), before)   # every press only copied

    def test_invites_received(self):
        a = app()
        c = Canvas(menu.W, menu.H)
        long = "Alguém com um apelido muito comprido quer jogar um jogo de nome mais comprido ainda"
        for name, ap in THEMES:
            menu.use_theme({"theme": name, "appearance": ap})
            P = a._gm_pal()
            for n in (0, 1, 3, 9):
                rows = [("call:%d" % i, long if i == 1 else "Ana quer jogar Contra %d" % i) for i in range(n)]
                with mock.patch.object(a, "invite_rows", return_value=rows):
                    for sel in range(max(1, n)):
                        a.ji_sel = sel
                        a._draw_jinv(c, P)
                        ref = Canvas(menu.W, menu.H)
                        ref_jinv(a, ref, P)
                        self.assertEqual(bytes(c.buf), bytes(ref.buf), (name, ap, n, sel))

    def test_choose_friends_to_call(self):
        a = app()
        a.screen, a.j_game, a.j_marks = "jpick", menu.GAMES_DEMO[0], {"f1", "f3"}
        c = Canvas(menu.W, menu.H)
        for name, ap in THEMES:
            menu.use_theme({"theme": name, "appearance": ap})
            for n in (0, 2, 9):
                pres = ("online", "away", "off", "?")
                rows = [("f%d" % i, "Amigo com um apelido comprido demais %d" % i if i == 2 else "Amigo%d" % i,
                         pres[i % 4]) for i in range(n)]
                with mock.patch.object(a, "online_friends", return_value=rows):
                    for sel in range(max(1, n)):
                        a.j_psel = sel
                        a.st["running"] = bool(sel % 2)
                        a.draw(c)
                        ref = Canvas(menu.W, menu.H)
                        a._rows_off = True   # everything but the lines...
                        try:
                            a._draw_full(ref)
                        finally:
                            a._rows_off = False
                        if rows:
                            ref_jpick_rows(a, ref)   # ...then the lines, painted straight
                        self.assertEqual(bytes(c.buf), bytes(ref.buf), (name, ap, n, sel))

    def test_theme_screen(self):
        a = app()
        a.screen = "main"
        a._open_pick("theme")
        saved = dict(a.pick_saved)
        c = Canvas(menu.W, menu.H)
        a.draw(c)
        for _ in range(3):   # a few frames painted ahead while the menu is still
            self.assertTrue(a.prebake())
        self.assertEqual((menu.BG, menu.ACCENT), (lambda p: (p["BG"], p["ACCENT"]))(
            themes.palette("light" if a.pick_side else "dark", list(menu.THEMES)[a.pick_i])))
        for action in ("down", "right", "down", "left", "up", "up", "up", "right", "down", "left"):
            a.act(action)
            a.draw(c)
            ref = Canvas(menu.W, menu.H)
            a._draw_full(ref)    # the same screen painted from scratch
            self.assertEqual(bytes(c.buf), bytes(ref.buf), (action, a.pick_i, a.pick_side))
        while a.prebake():
            pass
        self.assertEqual(len(a._pick_frames), 2 * len(menu.THEMES))
        a.act("back")            # nothing chosen: the theme in use comes back, the frames go
        self.assertEqual(a.screen, "main")
        self.assertFalse(hasattr(a, "_pick_frames"))
        self.assertEqual(menu.BG, themes.palette(saved["appearance"], saved["theme"])["BG"])

    def test_wallpaper_and_logo_of_every_theme(self):
        for (_ap, _name), (bg, panel, _line, accent, _on, (la, lb)) in themes._TINTS.items():
            self.assertEqual(render._wallpaper(160, 120, bg, accent), ref_wallpaper(160, 120, bg, accent))
            self.assertEqual(themes.logo_rows(32, la, lb, panel), ref_logo(32, la, lb, panel))


if __name__ == "__main__":
    unittest.main()
