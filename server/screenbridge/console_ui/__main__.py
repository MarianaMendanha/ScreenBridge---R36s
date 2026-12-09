"""ScreenBridge menu on the console screen (opened from Ports / Tools).

    python3 -m screenbridge.console_ui                 # on the console
    python3 -m screenbridge.console_ui --window        # dev: SDL window, arrows/Enter/Esc
    python3 -m screenbridge.console_ui --screenshot out.png --screen main --demo   # docs
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time

from .. import __version__
from .. import cover
from ..ctl import Controller
from ..pairing import Pairing
from ..settings_store import APPEARANCES, PRESETS, THEMES
from . import theme as themes
from .qr import QrCode
from .render import Canvas, font

W, H = 640, 480
DEV_ROWS, DEV_ROWH = 11, 30  # "Aparelhos" screen


def when(t, now=None) -> str:
    """Wall-clock time of an event: "18:20" today, "08/12 18:20" before."""
    if not t:
        return "?"
    now = now or time.time()
    lt, ln = time.localtime(t), time.localtime(now)
    if now - t < 60:
        return "agora"
    if (lt.tm_year, lt.tm_yday) == (ln.tm_year, ln.tm_yday):
        return time.strftime("%H:%M", lt)
    return time.strftime("%d/%m %H:%M", lt)


def fmt_pause(s) -> str:
    s = int(s)
    return f"{s // 60} min" if s >= 60 else f"{s} s"
# Palette globals, replaced by use_theme() (see theme.py).
BG = PANEL = LINE = TEXT = MUTED = ACCENT = OK = BAD = DARK = PILL_ON = PILL_OFF = TOAST = (0, 0, 0)
LOGO = ((0, 0, 0), (0, 0, 0))


def use_theme(ui: dict | None) -> None:
    ui = ui or {}
    globals().update(themes.palette(ui.get("appearance", "dark"), ui.get("theme", "ametista")))


use_theme(None)

PRESET_ORDER = list(PRESETS)
SHORT = {"equilibrado": "Equilibrado", "fluido": "Fluido (60 fps)", "latencia": "Latência mínima", "economia": "Economia",
         "qualidade": "Qualidade máx.", "personalizado": "Personalizado"}
UPD_DEMO = {"state": "available", "msg": "", "stage": "", "frac": 0.0,
            "info": {"current": __version__, "newer": True, "size": 7300000,
                     "latest": ".".join(__version__.split(".")[:2] + [str(int(__version__.split(".")[2]) + 1)])
                     if __version__.count(".") == 2 and __version__.split(".")[2].isdigit() else "0.9.0"}}
CONN_LABELS = {"wifi": "Wi-Fi", "ethernet": "Cabo de rede", "usb": "Cabo USB", "hotspot": "Rede do console"}
BADGES = {"active": "EM USO", "chosen": "ESCOLHIDO", "ready": "PRONTO", "possible": "POSSÍVEL", "unavailable": "INDISPONÍVEL"}
CONN_DEMO = {"mode": "wifi", "message": "", "peers": [], "options": [
    {"id": "wifi", "label": "Wi-Fi", "state": "active", "detail": "Conectado · 192.168.1.50"},
    {"id": "hotspot", "label": "Rede do console", "state": "possible",
     "detail": "Para quando o roteador não deixa o iPad chegar no console. O console cria a própria rede "
               "Wi-Fi (e sai da de casa enquanto isso)."},
    {"id": "ethernet", "label": "Cabo de rede", "state": "possible",
     "detail": "Ligue um adaptador USB-Ethernet (Realtek RTL8152/8153 ou ASIX) na porta OTG."},
    {"id": "usb", "label": "Cabo USB", "state": "possible",
     "detail": "Experimental: o sistema permite, mas depende da placa e de um cabo de dados."}]}


def wrap(text: str, size: int, max_w: int, lines: int = 2) -> list:
    """Break text into at most `lines` lines that fit max_w pixels."""
    f, out, cur = font(size), [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if f.width(trial) <= max_w or not cur:
            cur = trial
        else:
            out.append(cur)
            cur = word
    if cur:
        out.append(cur)
    if len(out) > lines:
        out = out[:lines]
        out[-1] = f.fit(out[-1] + " …", max_w)
    return out


class MenuApp:
    def __init__(self, ctl: Controller, demo: bool = False):
        self.ctl = ctl
        self.demo = demo
        self.sel = 0
        self.screen = "main"
        self.toast = ("", 0.0, TEXT)
        self.st = self._demo_status() if demo else ctl.status()
        use_theme(self.st.get("ui"))
        self.busy = False
        self.refreshing = False
        self.theme_saver = False
        self.theme_pending = None
        self.diag_lines: list[str] = []
        self.dirty = True
        self.conn = CONN_DEMO if demo else None  # /api/connection while the "Conexão" screen is open
        self.conn_sel = 0
        self.conn_polling = False
        # "Atualização": state of the check / download / install (updater.py)
        self.upd = dict(UPD_DEMO) if demo else {"state": "checking", "info": None, "msg": "", "stage": "", "frac": 0.0}
        self.reopen = False  # set after an update: the main loop restarts the menu with the new code
        # "PIN de acesso": the same file the server reads (config/pairing.json)
        if demo:
            import tempfile
            self.pairing = Pairing(os.path.join(tempfile.mkdtemp(), "pairing.json"))
        else:
            from .. import config as config_mod
            self.pairing = Pairing(config_mod.PROJECT_ROOT / "config" / "pairing.json")
        self.pin_sel = 0
        self.dev_top = 0  # first line shown on the "Aparelhos" screen

    @staticmethod
    def _demo_status():
        return {"version": __version__, "running": True, "clients": 1, "capture": "drm",
                "urls": ["http://192.168.1.50:8090/"], "hostname": "r36s", "autostart": False,
                "profile": {"preset": "equilibrado", "stylus": "off"}, "platform": "Arch R", "capture_error": None,
                "ui": {"theme": "ametista", "appearance": "dark"}, "connection": {"mode": "wifi"},
                "alt_port": 80, "visitors": [{"ip": "192.168.1.23", "kind": "ws", "device": "iPad", "ago": 4}],
                "viewers": [{"device": "iPad", "ip": "192.168.1.23", "since": int(time.time()) - 754,
                             "watching": True, "pin": True, "app": False},
                            {"device": "Windows", "ip": "192.168.1.40", "since": int(time.time()) - 20,
                             "watching": False, "pin": False, "app": False}]}

    # -- items -------------------------------------------------------------------
    def items(self):
        st = self.st
        return [
            ("power", "Transmissão", "LIGADA" if st["running"] else "DESLIGADA"),
            ("preset", "Qualidade", SHORT.get(st["profile"]["preset"], st["profile"]["preset"])),
            ("conn", "Conexão", CONN_LABELS.get((st.get("connection") or {}).get("mode", "wifi"), "Wi-Fi")),
            ("auto", "Iniciar com o console", "Sim" if st["autostart"] else "Não"),
            ("pin", "PIN de acesso", self.pairing.pin if self.pairing.enabled else "Desligado"),
            ("devices", "Aparelhos", self.devices_value()),
            ("theme", "Tema", self.theme_label()),
            ("update", "Atualização", self.update_value()),
            ("qr", "QR code e endereço", ""),
            ("diag", "Diagnóstico", ""),
            ("quit", "Sair", ""),
        ]

    def update_value(self) -> str:
        u = self.upd
        return {"checking": "Verificando…", "none": "Em dia", "error": "Sem conexão",
                "running": "Instalando…", "done": "Reabrindo…"}.get(
            u["state"], f"v{(u['info'] or {}).get('latest', '?')} disponível")

    # -- "Atualização": check GitHub, download, install, reopen -------------------
    def check_update(self, quiet=True):
        if self.demo:
            return
        self.upd.update(state="checking", msg="")
        self.dirty = True

        def work():
            from .. import updater
            try:
                info = updater.check()
                self.upd.update(info=info, state="available" if info["newer"] else "none")
                if info["newer"] and quiet:
                    self.notify(f"Nova versão {info['latest']}: veja Atualização no menu", OK)
            except updater.UpdateError as e:
                self.upd.update(state="error", msg=str(e))
            self.dirty = True
        threading.Thread(target=work, daemon=True).start()

    def start_update(self):
        info = self.upd.get("info")
        if self.demo or not info or self.upd["state"] == "running":
            return
        self.upd.update(state="running", stage="Baixando", frac=0.0, msg="")
        self.dirty = True
        was_running = self.st.get("running")

        def progress(stage, frac):
            self.upd.update(stage=stage, frac=frac)
            self.dirty = True

        def work():
            from .. import updater
            try:
                version = updater.update(info, progress)
                if was_running:  # the server picks up the new code too
                    self.upd.update(stage="Reiniciando a transmissão", frac=1.0)
                    self.dirty = True
                    self.ctl.restart()
                self.upd.update(state="done", stage=f"Atualizado para {version}. Reabrindo…", frac=1.0)
                self.dirty = True
                time.sleep(1.5)
                self.reopen = True
            except updater.UpdateError as e:
                self.upd.update(state="error", msg=str(e))
                self.dirty = True
            except Exception as e:  # noqa: BLE001
                self.upd.update(state="error", msg=f"erro inesperado: {e}")
                self.dirty = True
        threading.Thread(target=work, daemon=True).start()

    # -- "Conexão": Wi-Fi (default), cable, USB cable --------------------------------
    def poll_conn(self, force=False):
        """Refresh the connection status in the background while the screen is open (~1/s)."""
        if self.demo or self.screen != "conn" or (self.conn_polling and not force):
            return
        self.conn_polling = True

        def work():
            try:
                st = self.ctl.connection()
                self.conn = st or {"mode": "", "options": [], "peers": [],
                                   "message": "Ligue a transmissão para ver e trocar a conexão."}
                self.dirty = True
            finally:
                time.sleep(1.0)
                self.conn_polling = False
        threading.Thread(target=work, daemon=True).start()

    def choose_conn(self):
        opts = (self.conn or {}).get("options") or []
        if not opts:
            return
        opt = opts[self.conn_sel % len(opts)]
        if opt["state"] == "unavailable":
            self.notify(opt["detail"], BAD)
            return
        if opt["state"] in ("active", "chosen"):
            return
        mode = opt["id"]

        def work():
            r = self.ctl.set_connection(mode)
            self.poll_conn(force=True)
            if mode == "hotspot" and r[0]:
                self.screen = "qr"  # step 1 (join the network) and step 2 (open the page), as QR codes
            return r
        self.run_bg(work, "Criando a rede do console…" if mode == "hotspot" else None)

    def theme_label(self) -> str:
        ui = self.st.get("ui") or {}
        return f"{THEMES.get(ui.get('theme'), '?')} · {APPEARANCES.get(ui.get('appearance'), '?')}"

    def notify(self, msg: str, color=None):
        self.toast = (msg, time.monotonic() + 3.0, color or TEXT)
        self.dirty = True

    def refresh(self):
        if self.refreshing:  # the server can take ~2 s to answer while streaming: never pile up
            return
        self.refreshing = True
        try:
            self.pairing.reload()  # turned on/off from a PC/iPad too
            if not self.demo:
                self.st = self.ctl.status()
                use_theme(self.st.get("ui"))
        finally:
            self.refreshing = False
        self.dirty = True

    def save_theme(self, ui: dict):
        """Save the theme without blocking the menu: quick presses collapse into one
        save, made 0.4 s after the last change (the screen already shows the new theme)."""
        self.theme_pending = (ui, time.monotonic())
        self.notify("Tema: " + self.theme_label(), OK)
        if self.theme_saver:
            return
        self.theme_saver = True

        def work():
            ui_now = None
            try:
                while True:
                    ui_now, t = self.theme_pending
                    wait = 0.4 - (time.monotonic() - t)
                    if wait > 0:
                        time.sleep(wait)
                        continue
                    self.ctl.apply(changes={"ui": ui_now})
                    if self.theme_pending[0] is ui_now:
                        break
            except Exception as e:  # noqa: BLE001
                self.notify(f"Erro ao salvar o tema: {e}", BAD)
            finally:
                self.theme_saver = False
                if self.theme_pending[0] is not ui_now:  # changed again right at the end
                    self.save_theme(self.theme_pending[0])
        threading.Thread(target=work, daemon=True).start()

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
                try:
                    self.refresh()  # the new state is on screen before "Aguarde…" goes away
                finally:
                    self.busy = False
        threading.Thread(target=work, daemon=True).start()

    # -- actions ------------------------------------------------------------------
    def act(self, action: str) -> bool:
        """Handle one input action; return False to quit."""
        if self.screen == "update":
            if self.upd["state"] in ("running", "done"):
                return True  # nothing interrupts an update
            if action == "ok":
                if self.upd["state"] == "available":
                    self.start_update()
                else:
                    self.check_update(quiet=False)
            elif action == "back":
                self.screen = "main"
            self.dirty = True
            return True
        if self.screen == "conn":
            n = len((self.conn or {}).get("options") or []) or 1
            if action == "up":
                self.conn_sel = (self.conn_sel - 1) % n
            elif action == "down":
                self.conn_sel = (self.conn_sel + 1) % n
            elif action == "ok":
                self.choose_conn()
            elif action == "back":
                self.screen = "main"
            self.dirty = True
            return True
        if self.screen == "pin":
            opts = self.pin_options()
            if action == "up":
                self.pin_sel = (self.pin_sel - 1) % len(opts)
            elif action == "down":
                self.pin_sel = (self.pin_sel + 1) % len(opts)
            elif action == "ok":
                key = opts[self.pin_sel % len(opts)][0]
                try:
                    if key == "toggle":
                        self.pairing.set_enabled(not self.pairing.enabled)
                        self.notify("PIN ligado" if self.pairing.enabled else "PIN desligado", OK)
                    elif key == "new":
                        self.pairing.change_pin()
                        self.notify("PIN novo: os aparelhos digitam de novo", OK)
                except OSError as e:
                    self.notify(f"Não deu para salvar: {e.strerror or e}", BAD)
                self.pin_sel = min(self.pin_sel, len(self.pin_options()) - 1)
            elif action == "back":
                self.screen = "main"
            self.dirty = True
            return True
        if self.screen == "devices":
            n = len(self.device_lines())
            if action == "up":
                self.dev_top = max(0, self.dev_top - 1)
            elif action == "down":
                self.dev_top = max(0, min(n - DEV_ROWS, self.dev_top + 1))
            elif action == "ok" and self.pairing.failures:
                try:
                    self.pairing.clear_failures()
                    self.notify("Tentativas apagadas", OK)
                except OSError as e:
                    self.notify(f"Não deu para salvar: {e.strerror or e}", BAD)
            elif action == "back":
                self.screen = "main"
            self.dirty = True
            return True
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
            elif key == "theme":
                ui = self.st.get("ui") or {}
                cur = (ui.get("appearance", "dark"), ui.get("theme", "ametista"))
                i = themes.ORDER.index(cur) if cur in themes.ORDER else 0
                appearance, name = themes.ORDER[(i + step) % len(themes.ORDER)]
                self.st["ui"] = {"theme": name, "appearance": appearance}
                use_theme(self.st["ui"])
                if not self.demo:
                    ui = {"theme": name, "appearance": appearance}
                    cover.update_async(ui)  # Ports cover: a file copy in the background, newest theme wins
                    self.save_theme(ui)
            elif key == "conn" and action == "ok":
                self.screen = "conn"
                self.conn_sel = 0
                self.poll_conn(force=True)
            elif key == "update" and action == "ok":
                self.screen = "update"
                if self.upd["state"] in ("error", "none"):
                    self.check_update(quiet=False)
            elif key == "auto" and action == "ok":
                self.run_bg(lambda: self.ctl.set_autostart(not self.st["autostart"]))
            elif key == "pin" and action == "ok":
                self.pairing.reload()
                self.screen = "pin"
                self.pin_sel = 0
            elif key == "devices" and action == "ok":
                self.pairing.reload()
                self.screen = "devices"
                self.dev_top = 0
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
        if st["running"]:
            v = st.get("visitors") or []
            lines.append("• Aparelhos que chegaram: " + (", ".join(
                f"{x.get('device') or ''} {x['ip']}".strip() for x in v[:3]) if v else "nenhum ainda"))
        self.diag_lines = lines
        self.dirty = True

    # -- drawing ---------------------------------------------------------------------
    def draw(self, c: Canvas):
        c.fill(BG)
        st = self.st
        c.rect(0, 0, W, 56, PANEL)
        c.rect(0, 56, W, 1, LINE)
        c.blit(16, 12, themes.logo_rows(32, LOGO[0], LOGO[1], PANEL))
        c.text(58, 12, "ScreenBridge", 30, TEXT, PANEL)
        on = st["running"]
        label = "● LIGADO" if on else "○ DESLIGADO"
        pw = 130
        pill = PILL_ON if on else PILL_OFF
        c.round_rect(W - pw - 16, 14, pw, 28, pill, 14)
        c.text(W - 16 - pw // 2, 18, label, 16, OK if on else MUTED, pill, align="center")
        if self.screen == "qr":
            self._draw_qr_screen(c)
        elif self.screen == "diag":
            self._draw_diag(c)
        elif self.screen == "conn":
            self._draw_conn(c)
        elif self.screen == "update":
            self._draw_update(c)
        elif self.screen == "pin":
            self._draw_pin(c)
        elif self.screen == "devices":
            self._draw_devices(c)
        else:
            self._draw_main(c)
        # footer
        c.rect(0, H - 36, W, 36, PANEL)
        hint = "↑↓ escolher   ←→ mudar   A selecionar   SELECT sair" if self.screen == "main" else "A ou SELECT: voltar"
        if self.screen in ("conn", "pin"):
            hint = "Cima/Baixo escolher   A usar   SELECT voltar"
        if self.screen == "devices":
            hint = ("Cima/Baixo rolar   A apagar tentativas   SELECT voltar" if self.pairing.failures
                    else "Cima/Baixo rolar   SELECT voltar")
        if self.screen == "update":
            hint = {"available": "A atualizar agora   SELECT voltar", "running": "Não desligue o console",
                    "done": "Não desligue o console"}.get(self.upd["state"], "A verificar de novo   SELECT voltar")
        c.text(W // 2, H - 29, hint.replace("↑↓", "Cima/Baixo").replace("←→", "Esq/Dir"), 16, MUTED, PANEL,
               align="center")
        msg, until, col = self.toast
        if self.busy:
            msg, until, col = "Aguarde…", time.monotonic() + 1, ACCENT
        if msg and time.monotonic() < until:
            c.round_rect(40, H - 84, W - 80, 38, TOAST, 10)
            c.text(W // 2, H - 75, msg, 16, col, TOAST, max_w=W - 100, align="center")

    def _draw_main(self, c: Canvas):
        y0, rowh, x0, wmenu = 62, 34, 16, 370
        for i, (key, label, value) in enumerate(self.items()):
            y = y0 + i * rowh
            selected = i == self.sel
            bg = ACCENT if selected else BG
            fg = DARK if selected else TEXT
            if selected:
                c.round_rect(x0, y, wmenu, rowh - 3, ACCENT, 8)
            c.text(x0 + 14, y + 4, label, 20, fg, bg, max_w=200)
            if value:
                vcol = DARK if selected else (OK if value in ("LIGADA", "Sim") else ACCENT if key != "power" else MUTED)
                if key == "update" and self.upd["state"] == "available" and not selected:
                    vcol = OK
                if key == "devices" and self.pairing.failures and not selected:
                    vcol = BAD
                c.text(x0 + wmenu - 14, y + 7, value, 16, vcol, bg, max_w=170, align="right")
        # right panel
        px0, pw = 402, 222
        c.round_rect(px0, 70, pw, 330, PANEL, 12)
        st = self.st
        hs = self.hotspot()
        if st["running"] and hs:
            c.qr(px0 + 8, 78, pw - 16, QrCode(hs["qr"]).modules)
            c.text(px0 + pw // 2, 292, "Entre na rede do console:", 16, TEXT, PANEL, align="center")
            c.text(px0 + pw // 2, 313, hs["ssid"], 16, ACCENT, PANEL, max_w=pw - 16, align="center")
            c.text(px0 + pw // 2, 340, "senha " + hs["psk"], 16, TEXT, PANEL, max_w=pw - 16, align="center")
            c.text(px0 + pw // 2, 368, "depois: QR code e endereço", 16, MUTED, PANEL, max_w=pw - 16, align="center")
        elif st["running"] and st["urls"]:
            url = st["urls"][0]
            c.qr(px0 + 8, 78, pw - 16, QrCode(url).modules)  # centred, as big as the panel allows
            c.text(px0 + pw // 2, 292, "Aponte a câmera do iPad", 16, TEXT, PANEL, align="center")
            c.text(px0 + pw // 2, 313, "ou abra no navegador:", 16, MUTED, PANEL, align="center")
            c.text(px0 + pw // 2, 340, url.replace("http://", ""), 16, ACCENT, PANEL, max_w=pw - 16, align="center")
            if self.pairing.enabled:
                c.text(px0 + pw // 2, 368, f"PIN {self.pairing.pin}", 20, ACCENT, PANEL, align="center")
            else:
                c.text(px0 + pw // 2, 368, f"{st['clients']} conectado(s)", 16, MUTED, PANEL, align="center")
        elif st["running"]:
            c.text(px0 + pw // 2, 200, "Sem rede Wi-Fi", 20, BAD, PANEL, align="center")
        else:
            for i, line in enumerate(["Ligue a transmissão", "para ver o endereço", "e o QR code."]):
                c.text(px0 + pw // 2, 180 + i * 26, line, 20 if i == 0 else 16, TEXT if i == 0 else MUTED, PANEL,
                       align="center")

    def _draw_qr_screen(self, c: Canvas):
        st = self.st
        hs = self.hotspot()
        if hs:
            self._draw_hotspot_qr(c, hs)
            return
        if not st["urls"]:
            c.text(W // 2, 200, "Sem rede — conecte o Wi-Fi", 20, BAD, BG, align="center")
            return
        url = st["urls"][0]
        c.qr(W // 2 - 152, 64, 304, QrCode(url).modules)
        alt = st.get("alt_port")
        shown = url + (f"   ou   http://{url.split('//', 1)[1].split(':', 1)[0]}/" if alt == 80 else "")
        c.text(W // 2, 374, shown, 20, ACCENT, BG, max_w=W - 24, align="center")
        if not st["running"]:
            line, col = "Ligue a transmissão no menu para abrir no iPad/PC", MUTED
        else:
            line, col = self.visitor_line()
        if self.pairing.enabled:
            line, col = f"PIN {self.pairing.pin}   ·   " + line, col
        c.text(W // 2, 404, line, 16, col, BG, max_w=W - 32, align="center")

    # -- "Aparelhos": who is connected, who paired, wrong PINs -------------------------------
    def devices_value(self) -> str:
        n_fail = len(self.pairing.failures)
        if n_fail:
            return f"{n_fail} PIN errado" if n_fail == 1 else f"{n_fail} PINs errados"
        n = len(self.st.get("viewers") or [])
        return f"{n} conectado" if n == 1 else f"{n} conectados" if n else "Nenhum"

    def device_lines(self) -> list:
        """(kind, left text, right text): kind "head" | "row" | "bad" | "muted"."""
        now = time.time()
        out = []
        viewers = self.st.get("viewers") or []
        out.append(("head", f"Conectados agora ({len(viewers)})", ""))
        for v in viewers:
            state = "vendo a tela" if v.get("watching") else "esperando o PIN" if not v.get("pin") else "conectado"
            out.append(("row", f"{v.get('device') or 'Navegador'} · {v.get('ip', '')}",
                        f"desde {when(v.get('since'), now)} · {state}"))
        if not viewers:
            out.append(("muted", "Ninguém vendo a tela agora", ""))
        p = self.pairing
        if p.enabled or p.devices:
            devs = p.device_list()
            out.append(("head", f"Entraram com o PIN ({len(devs)})", ""))
            for d in devs:
                out.append(("row", f"{d.get('name') or 'Aparelho'} · {d.get('ip', '')}".rstrip(" ·"),
                            f"última vez {when(d.get('last') or d.get('t'), now)}"))
            if not devs:
                out.append(("muted", "Nenhum ainda", ""))
        fails = p.failures
        out.append(("head", f"Tentativas com PIN errado ({len(fails)})", ""))
        for f in fails:
            right = when(f.get("t"), now) + (f" · pausa de {fmt_pause(f['pause'])}" if f.get("pause") else "")
            out.append(("bad", f"{f.get('name') or 'Aparelho'} · {f.get('ip', '')}".rstrip(" ·"), right))
        if not fails:
            out.append(("muted", "Nenhuma" if p.enabled else "Nenhuma (o PIN está desligado)", ""))
        return out

    def _draw_devices(self, c: Canvas):
        c.text(24, 66, "Aparelhos", 20, TEXT, BG)
        lines = self.device_lines()
        self.dev_top = max(0, min(self.dev_top, len(lines) - DEV_ROWS))
        y = 96
        for kind, left, right in lines[self.dev_top:self.dev_top + DEV_ROWS]:
            if kind == "head":
                c.rect(16, y + 26, W - 32, 1, LINE)
                c.text(16, y + 4, left, 16, ACCENT, BG)
            else:
                col = BAD if kind == "bad" else MUTED if kind == "muted" else TEXT
                c.text(28, y + 4, left, 16, col, BG, max_w=290)
                if right:
                    c.text(W - 16, y + 4, right, 16, MUTED, BG, max_w=W - 340, align="right")
            y += DEV_ROWH
        if self.dev_top > 0:
            c.text(W - 16, 66, "▲ mais", 16, MUTED, BG, align="right")
        if self.dev_top + DEV_ROWS < len(lines):
            c.text(W - 16, H - 60, "▼ mais", 16, MUTED, BG, align="right")

    # -- "PIN de acesso" ------------------------------------------------------------------
    def pin_options(self):
        if not self.pairing.enabled:
            return [("toggle", "Ligar o PIN", "Cada PC/iPad digita uma vez o número que aparece aqui")]
        return [("toggle", "Desligar o PIN", "Qualquer aparelho na rede volta a abrir sem PIN"),
                ("new", "Trocar o PIN", "Todos os aparelhos precisam digitar o PIN novo")]

    def _draw_pin(self, c: Canvas):
        p = self.pairing
        c.text(24, 66, "PIN para ver o console", 20, TEXT, BG)
        c.round_rect(16, 96, W - 32, 110, PANEL, 12)
        if p.enabled:
            c.text(W // 2, 108, "  ".join(p.pin), 30, ACCENT, PANEL, align="center")
            c.text(W // 2, 150, "Digite este número no PC/iPad quando ele pedir.", 16, TEXT, PANEL, align="center")
            c.text(W // 2, 174, f"{p.devices} aparelho(s) já entraram com ele", 16, MUTED, PANEL, align="center")
        else:
            c.text(W // 2, 120, "Desligado", 30, MUTED, PANEL, align="center")
            c.text(W // 2, 166, "Qualquer aparelho na mesma rede pode abrir a tela.", 16, MUTED, PANEL, align="center")
        y, rowh = 222, 64
        opts = self.pin_options()
        for i, (_, label, detail) in enumerate(opts):
            sel = i == self.pin_sel % len(opts)
            bg = PANEL if sel else BG
            c.round_rect(16, y, W - 32, rowh - 4, bg, 10)
            if sel:
                c.round_rect(16, y, 5, rowh - 4, ACCENT, 2)
            c.text(32, y + 6, label, 20, TEXT, bg)
            c.text(32, y + 33, detail, 16, MUTED, bg, max_w=W - 72)
            y += rowh

    def hotspot(self) -> dict:
        """Name/password of the console's own network while it is on, else {}."""
        return (self.st.get("connection") or {}).get("hotspot") or {}

    def _draw_hotspot_qr(self, c: Canvas, hs: dict):
        """Two steps side by side: join the console's network, then open the page."""
        url = next((u for u in self.st.get("urls") or [] if f"//{hs['ip']}:" in u), f"http://{hs['ip']}:8090/")
        for x, title, text in ((24, "1. Entre na rede do console", hs["qr"]), (W // 2 + 8, "2. Abra o ScreenBridge", url)):
            cx = x + (W // 2 - 32) // 2
            c.text(cx, 64, title, 16, TEXT, BG, align="center")
            c.qr(cx - 120, 88, 240, QrCode(text).modules)
        c.text(W // 4 + 4, 336, hs["ssid"], 20, ACCENT, BG, max_w=W // 2 - 24, align="center")
        c.text(W // 4 + 4, 362, "senha: " + hs["psk"], 20, TEXT, BG, max_w=W // 2 - 24, align="center")
        c.text(3 * W // 4 - 4, 336, url.replace("http://", ""), 20, ACCENT, BG, max_w=W // 2 - 24, align="center")
        c.text(3 * W // 4 - 4, 362, "no Safari ou Chrome", 16, MUTED, BG, align="center")
        n = len(hs.get("clients") or [])
        line = (f"{n} aparelho(s) na rede do console" if n else
                "Aponte a câmera do iPad/celular para o primeiro QR e toque em Entrar")
        c.text(W // 2, 404, line, 16, OK if n else MUTED, BG, max_w=W - 32, align="center")

    def visitor_line(self):
        """Who reached the console: tells a blocked network from a browser problem."""
        v = (self.st.get("visitors") or [])
        if not v:
            return "Nenhum aparelho chegou ainda. Se o iPad não abre: menu › Conexão › Rede do console", MUTED
        last = v[0]
        ago = last.get("ago", 0)
        when = "agora" if ago < 5 else f"há {ago} s" if ago < 120 else f"há {ago // 60} min"
        what = {"ws": "conectou", "http": "abriu a página", "https": "tentou https (normal: o Safari tenta antes)"}
        dev = (last.get("device") + " ") if last.get("device") else ""
        return f"Último aparelho: {dev}{last['ip']} {what.get(last.get('kind'), '')} · {when}", OK

    def _draw_conn(self, c: Canvas):
        st = self.conn
        c.text(24, 66, "Conexão com o PC/iPad", 20, TEXT, BG)
        if st is None:
            c.text(W // 2, 200, "Verificando…", 16, MUTED, BG, align="center")
            return
        opts = st.get("options") or []
        if not opts:
            c.text(W // 2, 200, st.get("message", ""), 16, BAD, BG, max_w=W - 40, align="center")
            return
        y, rowh = 94, 74
        for i, o in enumerate(opts):
            sel = i == self.conn_sel % len(opts)
            bg = PANEL if sel else BG
            c.round_rect(16, y, W - 32, rowh - 4, bg, 10)
            if sel:
                c.round_rect(16, y, 5, rowh - 4, ACCENT, 2)
            c.text(32, y + 5, o["label"], 20, TEXT, bg)
            col = {"active": OK, "chosen": ACCENT, "ready": ACCENT, "possible": TEXT, "unavailable": BAD}.get(o["state"], MUTED)
            c.text(W - 32, y + 7, BADGES.get(o["state"], o["state"]), 16, col, bg, align="right")
            for j, line in enumerate(wrap(o["detail"], 16, W - 72)):
                c.text(32, y + 31 + j * 18, line, 16, MUTED, bg)
            y += rowh
        if st.get("message") and not self.toast[0]:
            c.text(W // 2, H - 64, st["message"], 16, ACCENT, BG, max_w=W - 40, align="center")

    def _draw_update(self, c: Canvas):
        u, info = self.upd, self.upd.get("info") or {}
        c.text(24, 66, "Atualização", 20, TEXT, BG)
        c.round_rect(16, 100, W - 32, 88, PANEL, 12)
        c.text(36, 114, "Instalada", 16, MUTED, PANEL)
        c.text(36, 138, __version__, 30, TEXT, PANEL)
        c.text(W // 2 + 16, 114, "Mais nova no GitHub", 16, MUTED, PANEL)
        latest = info.get("latest") or ("…" if u["state"] == "checking" else "?")
        c.text(W // 2 + 16, 138, latest, 30, OK if u["state"] == "available" else TEXT, PANEL)
        y = 214
        state = u["state"]
        if state == "checking":
            c.text(W // 2, y + 20, "Verificando no GitHub…", 16, MUTED, BG, align="center")
        elif state == "none":
            c.text(W // 2, y + 20, "Você já tem a versão mais nova.", 20, OK, BG, align="center")
        elif state == "available":
            mb = (info.get("size") or 0) / 1e6
            c.text(W // 2, y + 6, f"Versão {latest} disponível ({mb:.1f} MB).", 20, TEXT, BG, align="center")
            lines = ["Aperte A para baixar e instalar agora. Suas configurações ficam;",
                     "no fim o ScreenBridge reabre sozinho já na versão nova."]
            for i, line in enumerate(lines):
                c.text(W // 2, y + 44 + i * 22, line, 16, MUTED, BG, max_w=W - 40, align="center")
        elif state in ("running", "done"):
            stage = u["stage"] + ("…" if state == "running" and not u["stage"].endswith("…") else "")
            c.text(W // 2, y + 6, stage, 20, TEXT if state == "running" else OK, BG, max_w=W - 40, align="center")
            bx, bw = 48, W - 96
            c.round_rect(bx, y + 48, bw, 18, PANEL, 9)
            fw = max(18, int(bw * min(1.0, u["frac"]))) if u["frac"] > 0 else 0
            if fw:
                c.round_rect(bx, y + 48, fw, 18, ACCENT, 9)
            if u["stage"] == "Baixando":
                c.text(W // 2, y + 80, f"{int(u['frac'] * 100)}%", 16, MUTED, BG, align="center")
        else:
            for i, line in enumerate(wrap("Não foi possível: " + (u["msg"] or "erro"), 16, W - 64, 4)):
                c.text(W // 2, y + 6 + i * 22, line, 16, BAD, BG, align="center")

    def _draw_diag(self, c: Canvas):
        c.text(24, 72, "Diagnóstico", 20, TEXT, BG)
        for i, line in enumerate(self.diag_lines[:11]):
            col = OK if line.startswith("✓") else BAD if line.startswith("✗") else TEXT
            c.text(24, 108 + i * 26, line, 16, col, BG, max_w=W - 48)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="screenbridge.console_ui")
    ap.add_argument("--window", action="store_true", help="windowed (development)")
    ap.add_argument("--screenshot", help="render one screen to PNG and exit (docs)")
    ap.add_argument("--screen", default="main", choices=["main", "qr", "diag", "conn", "update", "pin", "devices"])
    ap.add_argument("--select", type=int, default=0)
    ap.add_argument("--demo", action="store_true", help="fake status (docs)")
    ap.add_argument("--start", action="store_true", help="start streaming when the menu opens (plug and play)")
    ap.add_argument("--theme", help="with --demo: theme[:light|dark], e.g. safira:light")
    ap.add_argument("--hotspot", action="store_true", help="with --demo: the console's own network is on")
    ap.add_argument("--pin", action="store_true", help="with --demo: the PIN is on")
    args = ap.parse_args(argv)
    app = MenuApp(Controller(), demo=args.demo)
    if args.demo and args.pin:
        app.pairing.set_enabled(True)
        app.pairing.add_device("iPad", "192.168.1.23")
        app.pairing.add_device("Windows", "192.168.1.31")
        app.pairing.pair("0000" if app.pairing.pin != "0000" else "1111", "Android", "192.168.1.77")
    if args.demo and args.hotspot:
        from ..net.hotspot import IP, wifi_qr
        app.st["connection"] = {"mode": "hotspot", "hotspot": {"ssid": "ScreenBridge-3F2A", "psk": "kq7mzr4d", "ip": IP,
                                                                "qr": wifi_qr("ScreenBridge-3F2A", "kq7mzr4d"),
                                                                "clients": []}}
        app.st["urls"] = [f"http://{IP}:8090/"]
    if args.demo and args.theme:
        name, _, appearance = args.theme.partition(":")
        app.st["ui"] = {"theme": name, "appearance": appearance or "dark"}
        use_theme(app.st["ui"])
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
    cover.update_async(app.st.get("ui"))  # Ports cover in the current theme (only rewritten if it changed)
    app.check_update()  # one small request to GitHub; the menu says if there is a new version
    if args.start and not app.st["running"]:
        app.run_bg(app.ctl.start)
    last_status = time.monotonic()
    running = True
    try:
        while running:
            actions = disp.poll() + pads.poll(0.03)
            app.poll_conn()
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
            if app.reopen:
                running = False
    finally:
        pads.close()
        disp.close()
    if app.reopen:  # after an update: start the menu again with the new code (same process, same launcher)
        from .. import config as config_mod
        server_dir = str(config_mod.PROJECT_ROOT / "server")
        os.environ["PYTHONPATH"] = server_dir
        os.chdir(server_dir)
        os.execv(sys.executable, [sys.executable, "-m", "screenbridge.console_ui"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
