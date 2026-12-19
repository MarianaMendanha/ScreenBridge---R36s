"""Opening animation: the window shows at once and the logo "assembles" while the menu loads.

`python3 -m screenbridge.console_ui` used to show a black screen for ~4 s (imports, status,
the first full draw). Now __main__ calls boot() before its heavy imports: the window opens,
the logo animates on the main thread (SDL wants that) and the menu module is imported and
its first frame drawn in a worker thread. When that is done the animation stops at once
(it never delays the menu) and the menu takes over the same window.

Timeline (s): 0-0.35 the rounded square grows 80->100% and fades in; 0.3-0.6 the small
console's outline draws; 0.55-0.85 the three dots appear one by one; 0.8-1.0 the big screen
fills; 1.0-1.3 one soft diagonal shine; then a gentle pulse until the menu is ready.
Each frame only repaints the logo's box over a saved background (a few ms on the R36S).
"""

from __future__ import annotations

import importlib
import math
import threading
import time

from . import theme as themes
from .render import Canvas, mix

W, H = 640, 480
SIZE = 140                       # logo side in px
X0, Y0 = (W - SIZE) // 2, (H - SIZE) // 2 - 24
FPS = 20        # while the logo assembles
PULSE_FPS = 6   # afterwards: a slow pulse, so the menu loading next to it keeps the CPU


def _ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def _phase(t: float, a: float, b: float) -> float:
    return _ease((t - a) / (b - a))


def _rrect_rows(c: Canvas, x: float, y: float, w: float, h: float, r: float, color_at, clip_x=None) -> None:
    """A rounded rectangle painted row by row; color_at(row_fraction) gives each row's colour.
    clip_x: only up to this x (to "draw" a shape from left to right)."""
    x0, y0 = int(round(x)), int(round(y))
    wi, hi = max(1, int(round(w))), max(1, int(round(h)))
    r = min(r, wi / 2, hi / 2)
    for j in range(hi):
        dy = max(0.0, r - (j + 0.5), (j + 0.5) - (hi - r))
        inset = int(round(r - math.sqrt(max(0.0, r * r - dy * dy)))) if dy > 0 else 0
        xa, xb = x0 + inset, x0 + wi - inset
        if clip_x is not None:
            xb = min(xb, int(clip_x))
        if xb > xa:
            c.rect(xa, y0 + j, xb - xa, 1, color_at(j / max(1, hi - 1)))


class Splash:
    def __init__(self, ui: dict):
        p = themes.palette(ui.get("appearance", "dark"), ui.get("theme", "ametista"))
        self.bg, self.panel, self.text, self.muted = p["BG"], p["PANEL"], p["TEXT"], p["MUTED"]
        self.a, self.b = p["LOGO"]
        self.base = Canvas(W, H)
        self.base.fill(p["BG"])  # plain: the menu's gradient wallpaper costs ~1 s to paint here
        self.base.text(W // 2, Y0 + SIZE + 34, "Abrindo…", 16, self.muted, self._bg_at(Y0 + SIZE + 40), align="center")
        self.canvas = Canvas(W, H)
        self.box = (X0 - 12, Y0 - 12, SIZE + 24, SIZE + 24)

    def _bg_at(self, y: int):
        o = y * self.base.pitch + (W // 2) * 4
        b, g, r = self.base.buf[o], self.base.buf[o + 1], self.base.buf[o + 2]
        return (r, g, b)

    def frame(self, t: float, first: bool = False) -> Canvas:
        c = self.canvas
        bx, by, bw, bh = self.box
        if first:
            c.buf[:] = self.base.buf
        else:  # only the logo's box changes
            for yy in range(by, by + bh):
                o = yy * c.pitch + bx * 4
                c.buf[o:o + bw * 4] = self.base.buf[o:o + bw * 4]
        s = SIZE / 64.0
        bg = self._bg_at(Y0 + SIZE // 2)
        # 1. the square: grows and fades in; afterwards a slow pulse
        grow = _phase(t, 0.0, 0.35)
        scale = 0.8 + 0.2 * grow
        if t > 1.4:
            scale += 0.018 * math.sin((t - 1.4) * 4.2)
        alpha = grow
        side = 60 * s * scale
        sx, sy = X0 + 32 * s - side / 2, Y0 + 32 * s - side / 2
        a, b = mix(bg, self.a, alpha), mix(bg, self.b, alpha)
        _rrect_rows(c, sx, sy, side, side, 16 * s * scale, lambda f: mix(a, b, f))
        k = side / 60.0  # logo units -> px inside the square

        def u(x, y):
            return sx + (x - 2) * k, sy + (y - 2) * k
        white = mix(mix(a, b, 0.5), (255, 255, 255), alpha)
        # 2. the small console's outline, drawn from left to right
        p2 = _phase(t, 0.3, 0.6)
        if p2 > 0:
            ox, oy = u(9.5, 33.5)
            clip = ox + 21 * k * p2
            _rrect_rows(c, ox, oy, 21 * k, 17 * k, 5.1 * k, lambda f: white, clip_x=clip)
            ix, iy = u(12.5, 36.5)
            _rrect_rows(c, ix, iy, 15 * k, 11 * k, 2.1 * k,
                        lambda f: mix(a, b, (iy - sy + f * 11 * k) / side), clip_x=clip)
        # 3. the three dots, one by one: the signal from the small screen to the big one
        for i, (cx, cy, r) in enumerate(((18.5, 29.2, 1.35), (20.6, 23.6, 1.75), (25.2, 19.6, 2.15))):
            pd = _phase(t, 0.55 + i * 0.1, 0.7 + i * 0.1)
            if pd > 0:
                px_, py_ = u(cx, cy)
                rr = r * k * (0.6 + 0.4 * pd)
                _rrect_rows(c, px_ - rr, py_ - rr, 2 * rr, 2 * rr, rr, lambda f, d=pd: mix(mix(a, b, 0.4), (255, 255, 255), d))
        # 4. the big screen fills last
        p4 = _phase(t, 0.8, 1.0)
        if p4 > 0:
            gx, gy = u(30.5, 14.5)
            _rrect_rows(c, gx, gy, 23.5 * k, 18 * k, 4.2 * k, lambda f: white, clip_x=gx + 23.5 * k * p4)
        # 5. one soft diagonal shine across the square
        p5 = (t - 1.0) / 0.3
        if 0 < p5 < 1:
            band = sx - side * 0.4 + p5 * side * 1.8
            for j in range(0, int(side), 2):
                xa = int(band - j * 0.6)
                xa0, xb0 = max(int(sx) + 6, xa), min(int(sx + side) - 6, xa + 10)
                if xb0 > xa0:
                    o = (int(sy) + j) * c.pitch
                    for xx in range(xa0, xb0):
                        q = o + xx * 4
                        for ch in range(3):
                            c.buf[q + ch] = min(255, c.buf[q + ch] + 40)
        return c


def opening_music_on() -> bool:
    """X Ajustes > Som > Música de abertura (config/menu.json, "opening_music"): on by default."""
    try:
        import json
        from .. import config as config_mod
        p = config_mod.PROJECT_ROOT / "config" / "menu.json"
        return bool(json.loads(p.read_text(encoding="utf-8")).get("opening_music", True))
    except (OSError, ValueError, AttributeError, ImportError):
        return True


def boot(argv) -> int:
    """Window first, logo animation while the menu loads, then the menu in the same window."""
    t0 = time.perf_counter()
    try:
        from .. import config as config_mod
        cfg = config_mod.load()
        ui = {"theme": cfg.get("ui", "theme"), "appearance": cfg.get("ui", "appearance")}
    except Exception:  # noqa: BLE001
        ui = {}
    from .display import SDLDisplay
    windowed = "--window" in argv
    try:
        disp = SDLDisplay(W, H, windowed=windowed)
    except Exception as e:  # noqa: BLE001
        print(f"Não foi possível abrir a tela: {e}\nUse a linha de comando: python3 -m screenbridge.ctl --help")
        return 1
    sp = Splash(ui)
    t_window = time.perf_counter()
    done = {}

    def load():
        try:
            mod = importlib.import_module("screenbridge.console_ui.__main__")
            args, app = mod.build(argv)
            canvas = Canvas(W, H)
            app.draw(canvas)
            done.update(mod=mod, args=args, app=app, canvas=canvas)
        except BaseException as e:  # noqa: BLE001
            done["error"] = e
        done["t"] = time.perf_counter()
    th = threading.Thread(target=load, daemon=True)
    th.start()
    disp.show(sp.frame(0.0, first=True))
    disp.poll()
    if opening_music_on():
        try:
            from . import ui_sound
            ui_sound.opening()   # the jingle follows the animation: its clock starts right after
        except Exception:  # noqa: BLE001 - a sound is never worth a failed start
            pass
    start = time.perf_counter()
    frames = 1
    while th.is_alive():
        t = time.perf_counter() - start
        disp.show(sp.frame(t, first=frames == 0))
        disp.poll()
        frames += 1
        fps = FPS if t < 1.35 else PULSE_FPS
        time.sleep(max(0.004, 1.0 / fps - (time.perf_counter() - start - t)))
    if "error" in done:
        disp.close()
        raise done["error"]
    t_ready = done["t"]
    print(f"splash: janela {1000 * (t_window - t0):.0f} ms depois do boot, menu pronto em "
          f"{1000 * (t_ready - t0):.0f} ms, {frames} quadros de animação", flush=True)
    return done["mod"].main(argv, disp=disp, prepared=(done["args"], done["app"], done["canvas"]))
