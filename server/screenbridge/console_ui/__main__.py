"""ScreenBridge menu on the console screen (opened from Ports / Tools).

    python3 -m screenbridge.console_ui                 # on the console
    python3 -m screenbridge.console_ui --window        # dev: SDL window, arrows/Enter/Esc
    python3 -m screenbridge.console_ui --screenshot out.png --screen main --demo   # docs
"""

from __future__ import annotations

import argparse
import sys
import threading
import time

from .. import __version__
from ..ctl import Controller
from ..settings_store import PRESETS, STYLUS
from .qr import QrCode
from .render import Canvas

W, H = 640, 480
BG, PANEL, LINE = (13, 15, 20), (24, 28, 38), (42, 50, 66)
TEXT, MUTED, ACCENT, OK, BAD, DARK = (230, 233, 239), (139, 148, 167), (56, 189, 248), (52, 211, 153), \
    (248, 113, 113), (4, 18, 28)

PRESET_ORDER = list(PRESETS)
STYLUS_ORDER = list(STYLUS)
SHORT = {"equilibrado": "Equilibrado", "latencia": "Latência mínima", "economia": "Economia",
         "qualidade": "Qualidade máx.", "personalizado": "Personalizado",
         "off": "Desligado", "r3": "Analógico direito + R3", "l3": "Analógico esquerdo + L3"}


class MenuApp:
    def __init__(self, ctl: Controller, demo: bool = False):
        self.ctl = ctl
        self.demo = demo
        self.sel = 0
        self.screen = "main"
        self.toast = ("", 0.0, TEXT)
        self.st = self._demo_status() if demo else ctl.status()
        self.busy = False
        self.diag_lines: list[str] = []
        self.dirty = True

    @staticmethod
    def _demo_status():
        return {"version": __version__, "running": True, "clients": 1, "capture": "drm",
                "urls": ["http://192.168.1.50:8090/"], "hostname": "r36s", "autostart": False,
                "profile": {"preset": "equilibrado", "stylus": "r3"}, "platform": "Arch R", "capture_error": None}

    # -- items -------------------------------------------------------------------
    def items(self):
        st = self.st
        return [
            ("power", "Transmissão", "LIGADA" if st["running"] else "DESLIGADA"),
            ("preset", "Qualidade", SHORT.get(st["profile"]["preset"], st["profile"]["preset"])),
            ("stylus", "Stylus (DS)", SHORT.get(st["profile"]["stylus"], st["profile"]["stylus"])),
            ("auto", "Iniciar com o console", "Sim" if st["autostart"] else "Não"),
            ("qr", "QR code e endereço", ""),
            ("diag", "Diagnóstico", ""),
            ("quit", "Sair", ""),
        ]

    def notify(self, msg: str, color=TEXT):
        self.toast = (msg, time.monotonic() + 3.0, color)
        self.dirty = True

    def refresh(self):
        if not self.demo:
            self.st = self.ctl.status()
        self.dirty = True

    def run_bg(self, fn, done_msg=None):
        """Run slow actions off the UI loop so the screen keeps responding."""
        if self.busy:
            return
        self.busy = True
        self.dirty = True

        def work():
            try:
                ok, msg = fn()
                self.notify(done_msg or msg, OK if ok else BAD)
            except Exception as e:  # noqa: BLE001
                self.notify(f"Erro: {e}", BAD)
            finally:
                self.busy = False
                self.refresh()
        threading.Thread(target=work, daemon=True).start()

    # -- actions ------------------------------------------------------------------
    def act(self, action: str) -> bool:
        """Handle one input action; return False to quit."""
        if self.screen != "main":
            if action in ("ok", "back"):
                self.screen = "main"
                self.dirty = True
            return True
        items = self.items()
        if action == "up":
            self.sel = (self.sel - 1) % len(items)
        elif action == "down":
            self.sel = (self.sel + 1) % len(items)
        elif action == "back":
            return False
        elif action in ("ok", "left", "right"):
            key = items[self.sel][0]
            step = -1 if action == "left" else 1
            if key == "quit" and action == "ok":
                return False
            if key == "power" and action == "ok":
                self.run_bg(self.ctl.stop if self.st["running"] else self.ctl.start)
            elif key == "preset":
                cur = self.st["profile"]["preset"]
                i = PRESET_ORDER.index(cur) if cur in PRESET_ORDER else -1
                name = PRESET_ORDER[(i + step) % len(PRESET_ORDER)]
                self.st["profile"]["preset"] = name
                self.run_bg(lambda: self.ctl.apply(preset=name), PRESETS[name]["label"])
            elif key == "stylus":
                cur = self.st["profile"]["stylus"]
                i = STYLUS_ORDER.index(cur) if cur in STYLUS_ORDER else -1
                name = STYLUS_ORDER[(i + step) % len(STYLUS_ORDER)]
                self.st["profile"]["stylus"] = name
                self.run_bg(lambda: self.ctl.apply(stylus=name), "Stylus: " + SHORT[name] +
                            (" — abra o jogo depois de ligar" if name != "off" else ""))
            elif key == "auto" and action == "ok":
                self.run_bg(lambda: self.ctl.set_autostart(not self.st["autostart"]))
            elif key == "qr" and action == "ok":
                self.screen = "qr"
            elif key == "diag" and action == "ok":
                self.screen = "diag"
                self.diag_lines = ["Verificando…"]
                threading.Thread(target=self._diagnose, daemon=True).start()
        self.dirty = True
        return True

    def _diagnose(self):
        lines = []
        try:
            from ..streaming.encoder import create_encoder
            e = create_encoder()
            lines.append(f"✓ Codificador JPEG: {e.name}")
        except Exception as ex:  # noqa: BLE001
            lines.append(f"✗ Codificador JPEG: {ex}")
        from ..input.uinput import uinput_available
        ok, why = uinput_available()
        lines.append(("✓ " if ok else "✗ ") + "Toque/mouse virtuais: " + ("ok" if ok else why))
        st = self.st
        if st["running"]:
            lines.append(f"✓ Servidor ligado — captura: {st.get('capture') or 'aguardando espectador'}")
            if st.get("capture_error"):
                lines.append("✗ " + st["capture_error"])
        else:
            lines.append("• Servidor desligado")
        lines.append(f"• Sistema: {st['platform']} · ScreenBridge {st['version']}")
        lines += [f"• {u}" for u in st["urls"]] or ["✗ Sem rede: conecte o Wi-Fi"]
        self.diag_lines = lines
        self.dirty = True

    # -- drawing ---------------------------------------------------------------------
    def draw(self, c: Canvas):
        c.fill(BG)
        st = self.st
        c.rect(0, 0, W, 56, PANEL)
        c.rect(0, 56, W, 1, LINE)
        c.round_rect(20, 18, 26, 20, ACCENT, 4)
        c.rect(25, 23, 16, 10, PANEL)
        c.text(56, 12, "ScreenBridge", 30, TEXT, PANEL)
        on = st["running"]
        label = "● LIGADO" if on else "○ DESLIGADO"
        pw = 130
        c.round_rect(W - pw - 16, 14, pw, 28, (20, 60, 45) if on else (45, 48, 58), 14)
        c.text(W - 16 - pw // 2, 18, label, 16, OK if on else MUTED, (20, 60, 45) if on else (45, 48, 58), align="center")
        if self.screen == "qr":
            self._draw_qr_screen(c)
        elif self.screen == "diag":
            self._draw_diag(c)
        else:
            self._draw_main(c)
        # footer
        c.rect(0, H - 36, W, 36, PANEL)
        hint = "↑↓ escolher   ←→ mudar   A selecionar   SELECT sair" if self.screen == "main" else "A ou SELECT: voltar"
        c.text(W // 2, H - 29, hint.replace("↑↓", "Cima/Baixo").replace("←→", "Esq/Dir"), 16, MUTED, PANEL,
               align="center")
        msg, until, col = self.toast
        if self.busy:
            msg, until, col = "Aguarde…", time.monotonic() + 1, ACCENT
        if msg and time.monotonic() < until:
            c.round_rect(40, H - 84, W - 80, 38, (30, 36, 50), 10)
            c.text(W // 2, H - 75, msg, 16, col, (30, 36, 50), max_w=W - 100, align="center")

    def _draw_main(self, c: Canvas):
        y0, rowh, x0, wmenu = 72, 44, 16, 370
        for i, (key, label, value) in enumerate(self.items()):
            y = y0 + i * rowh
            selected = i == self.sel
            bg = ACCENT if selected else BG
            fg = DARK if selected else TEXT
            if selected:
                c.round_rect(x0, y, wmenu, rowh - 6, ACCENT, 8)
            c.text(x0 + 14, y + 8, label, 20, fg, bg, max_w=200)
            if value:
                vcol = DARK if selected else (OK if value in ("LIGADA", "Sim") else ACCENT if key != "power" else MUTED)
                arrows = key in ("preset", "stylus")
                v = (("◂ " if False else "") + value) if not arrows else value
                c.text(x0 + wmenu - 14, y + 10, v, 16, vcol, bg, max_w=170, align="right")
        # right panel
        px0, pw = 402, 222
        c.round_rect(px0, 72, pw, 300, PANEL, 12)
        st = self.st
        if st["running"] and st["urls"]:
            url = st["urls"][0]
            c.qr(px0 + 21, 84, 180, QrCode(url).modules)
            c.text(px0 + pw // 2, 280, "Aponte a câmera do iPad", 16, TEXT, PANEL, align="center")
            c.text(px0 + pw // 2, 302, "ou abra no navegador:", 16, MUTED, PANEL, align="center")
            c.text(px0 + pw // 2, 328, url.replace("http://", ""), 16, ACCENT, PANEL, max_w=pw - 16, align="center")
            c.text(px0 + pw // 2, 350, f"{st['clients']} conectado(s)", 16, MUTED, PANEL, align="center")
        elif st["running"]:
            c.text(px0 + pw // 2, 200, "Sem rede Wi-Fi", 20, BAD, PANEL, align="center")
        else:
            for i, line in enumerate(["Ligue a transmissão", "para ver o endereço", "e o QR code."]):
                c.text(px0 + pw // 2, 180 + i * 26, line, 20 if i == 0 else 16, TEXT if i == 0 else MUTED, PANEL,
                       align="center")

    def _draw_qr_screen(self, c: Canvas):
        st = self.st
        if not st["urls"]:
            c.text(W // 2, 200, "Sem rede — conecte o Wi-Fi", 20, BAD, BG, align="center")
            return
        url = st["urls"][0]
        c.qr(W // 2 - 150, 66, 300, QrCode(url).modules)
        c.text(W // 2, 376, url, 20, ACCENT, BG, align="center")
        extra = "" if st["running"] else "  (ligue a transmissão no menu)"
        c.text(W // 2, 404, "iPad: câmera › QR · PC: app ScreenBridge" + extra, 16, MUTED, BG, max_w=W - 40,
               align="center")

    def _draw_diag(self, c: Canvas):
        c.text(24, 72, "Diagnóstico", 20, TEXT, BG)
        for i, line in enumerate(self.diag_lines[:11]):
            col = OK if line.startswith("✓") else BAD if line.startswith("✗") else TEXT
            c.text(24, 108 + i * 26, line, 16, col, BG, max_w=W - 48)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="screenbridge.console_ui")
    ap.add_argument("--window", action="store_true", help="windowed (development)")
    ap.add_argument("--screenshot", help="render one screen to PNG and exit (docs)")
    ap.add_argument("--screen", default="main", choices=["main", "qr", "diag"])
    ap.add_argument("--select", type=int, default=0)
    ap.add_argument("--demo", action="store_true", help="fake status (docs)")
    ap.add_argument("--start", action="store_true", help="start streaming when the menu opens (plug and play)")
    args = ap.parse_args(argv)
    app = MenuApp(Controller(), demo=args.demo)
    canvas = Canvas(W, H)
    if args.screenshot:
        app.screen, app.sel = args.screen, args.select
        if args.screen == "diag":
            app.diag_lines = ["✓ Codificador JPEG: turbojpeg", "✓ Toque/mouse virtuais: ok",
                              "✓ Servidor ligado — captura: drm", f"• Sistema: Arch R · ScreenBridge {__version__}",
                              "• http://192.168.1.50:8090/"]
        app.draw(canvas)
        canvas.to_png(args.screenshot)
        return 0
    from .display import SDLDisplay
    from .gamepad import Gamepads
    try:
        disp = SDLDisplay(W, H, windowed=args.window)
    except Exception as e:  # noqa: BLE001
        print(f"Não foi possível abrir a tela: {e}\nUse a linha de comando: python3 -m screenbridge.ctl --help")
        return 1
    pads = Gamepads()
    if args.start and not app.st["running"]:
        app.run_bg(app.ctl.start)
    last_status = time.monotonic()
    running = True
    try:
        while running:
            actions = disp.poll() + pads.poll(0.03)
            for a in actions:
                if a == "quit" or not app.act(a):
                    running = False
                    break
            if time.monotonic() - last_status > 2 and not app.busy:
                last_status = time.monotonic()
                threading.Thread(target=app.refresh, daemon=True).start()
            if app.dirty or (app.toast[0] and time.monotonic() < app.toast[1] + 0.1):
                app.dirty = False
                app.draw(canvas)
                disp.show(canvas)
    finally:
        pads.close()
        disp.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
