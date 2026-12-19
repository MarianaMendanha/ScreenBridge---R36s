#!/usr/bin/env python3
"""How long one up/down takes on the console menu's card screens (read-only, stdlib only).

Times what the menu does for one press: act("down") + draw() of the whole frame, the same calls
as the main loop. With --sdl the frame is also shown in a window (SDL2), as on the console.

    cd server && python3 ../tools/menu_nav_bench.py              # Mac or console, no window
    cd server && python3 ../tools/menu_nav_bench.py --sdl        # Mac, in a window

Screens: gplay (A on a game for several players: "como jogar"), lmore (the lobby's "Chamar mais
gente", Y), join (Início › Entrar numa partida), jinv (Convites recebidos), jpick (Chamar amigos:
marcar quem convidar), theme (Configurações › Tema: cima/baixo troca o tema, esq/dir claro/escuro;
here every press is down/up/right/left in turn).
Nothing is written and nothing is sent; the menu's sounds are muted."""
import argparse
import os
import sys
import time

sys.path.insert(0, os.getcwd())


def stats(ts):
    ts = sorted(ts)
    return {"median": round(ts[len(ts) // 2], 1), "p90": round(ts[int(0.9 * (len(ts) - 1))], 1),
            "max": round(ts[-1], 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--presses", type=int, default=24)
    ap.add_argument("--sdl", action="store_true", help="show each frame in a window")
    ap.add_argument("--screens", default="gplay,lmore,join,jinv,jpick")
    ap.add_argument("--idle", action="store_true",
                    help="after opening, let the menu use its still time (prebake) before the presses")
    a = ap.parse_args()
    from screenbridge.console_ui import __main__ as m, ui_sound
    from screenbridge.console_ui.render import Canvas
    ui_sound.play = lambda *_a, **_k: None
    _args, app = m.build(["--demo"])
    canvas = Canvas(m.W, m.H)
    disp = None
    if a.sdl:
        from screenbridge.console_ui.display import SDLDisplay
        disp = SDLDisplay(m.W, m.H, windowed=True)
    rows = [("call:a", "Ana quer jogar Mario Kart 64"), ("call:b", "Beto quer jogar Contra"),
            ("call:c", "Caio quer jogar Crash Bash")]
    app.invite_rows = lambda: rows
    friends = [("f1", "Ana", "online"), ("f2", "Beto", "online"), ("f3", "Caio", "away"), ("f4", "Duda", "off")]
    app.online_friends = lambda: friends
    game = next(g for g in m.GAMES_DEMO if g["players"] >= 4)

    def frame():
        app.dirty = False
        app.draw(canvas)
        if disp is not None:
            disp.poll()
            disp.show(canvas)

    print("python", sys.version.split()[0])
    for screen in a.screens.split(","):
        app.screen = "games"
        if screen == "gplay":
            app.open_play(game)
        elif screen == "theme":
            app.screen = "main"
            app._open_pick("theme")
        elif screen == "jpick":
            app.screen, app.j_game, app.j_marks, app.j_psel = "jpick", game, {"f2"}, 0
        else:
            app.screen = screen
        t = time.perf_counter()
        frame()
        first_open = (time.perf_counter() - t) * 1000.0
        if a.idle:
            while app.prebake():
                pass
        ts = []
        for i in range(a.presses):
            t = time.perf_counter()
            if screen == "theme":
                app.act(("down", "right", "down", "left", "up", "right", "up", "left")[i % 8])
            else:
                app.act("down" if i % 8 < 4 else "up")
            frame()
            ts.append((time.perf_counter() - t) * 1000.0)
        assert app.screen == ("pick" if screen == "theme" else screen), (screen, app.screen)
        print(f"{screen:6s} abrir {first_open:7.1f} ms | 1o toque {ts[0]:7.1f} ms | depois {stats(ts[1:])}")
        if screen == "theme":
            app.act("back")   # the theme in use stays as it was
    if disp is not None:
        disp.close()


if __name__ == "__main__":
    main()
