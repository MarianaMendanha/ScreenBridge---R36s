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
from .. import library
from ..ctl import Controller
from ..pairing import Pairing
from ..settings_store import APPEARANCES, PRESETS, THEMES
from . import theme as themes
from .qr import QrCode
from .render import Canvas, font
from .thumbs import Loader

W, H = 640, 480
DEV_ROWS, DEV_ROWH = 11, 30  # "Aparelhos" screen
GAME_ROWS, GAME_ROWH, GAME_Y0 = 5, 66, 98  # "Jogos multiplayer" screen
COVER_W, COVER_H = 44, 58
GAME_FILTERS = (("Todos", lambda g: True),
                ("2 jogadores", lambda g: g["players"] == 2 and not g["link"]),
                ("3 ou mais", lambda g: g["players"] >= 3 and not g["link"]),
                ("2 consoles (link)", lambda g: g["link"]))
SYSTEM_LABELS = {"nes": "NES", "snes": "SNES", "n64": "Nintendo 64", "gb": "Game Boy", "gbc": "Game Boy Color",
                 "gba": "GBA", "megadrive": "Mega Drive", "genesis": "Genesis", "mastersystem": "Master System",
                 "psx": "PlayStation", "ports": "Ports", "arcade": "Arcade", "fbn": "Arcade", "mame": "Arcade",
                 "neogeo": "Neo Geo", "pcengine": "PC Engine", "gamegear": "Game Gear", "nds": "Nintendo DS",
                 "psp": "PSP", "sega32x": "32X", "segacd": "Sega CD", "atari2600": "Atari 2600"}
SOURCE_LABELS = {"voce": "você escolheu", "gamelist": "do scraper", "libretro": "base libretro",
                 "lista": "lista do ScreenBridge", "": "não sei quantos"}
GAMES_DEMO = [
    {"path": "/storage/roms/n64/Mario Kart 64 (USA).z64", "system": "n64", "name": "Mario Kart 64", "players": 4,
     "source": "libretro", "image": "", "hidden": False, "link": False},
    {"path": "/storage/roms/snes/Super Bomberman 2 (USA).sfc", "system": "snes", "name": "Super Bomberman 2",
     "players": 4, "source": "libretro", "image": "", "hidden": False, "link": False},
    {"path": "/storage/roms/psx/Crash Bash (USA).chd", "system": "psx", "name": "Crash Bash", "players": 4,
     "source": "lista", "image": "", "hidden": False, "link": False},
    {"path": "/storage/roms/nes/Contra (USA).nes", "system": "nes", "name": "Contra", "players": 2,
     "source": "libretro", "image": "", "hidden": False, "link": False},
    {"path": "/storage/roms/ports/Cuphead.sh", "system": "ports", "name": "Cuphead", "players": 2,
     "source": "voce", "image": "", "hidden": False, "link": False},
    {"path": "/storage/roms/gba/Pokemon - FireRed Version (USA).gba", "system": "gba", "name": "Pokémon FireRed",
     "players": 2, "source": "libretro", "image": "", "hidden": False, "link": True},
    {"path": "/storage/roms/snes/Super Mario World (USA).sfc", "system": "snes", "name": "Super Mario World",
     "players": 2, "source": "libretro", "image": "", "hidden": False, "link": False},
]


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

# -- button icons (footer hints, tab rail): look like the console's own buttons ------------
FACE = {"A": (214, 48, 58), "B": (236, 182, 30), "X": (52, 112, 224), "Y": (46, 160, 84)}
KEY_BG = (72, 72, 84)


_ICON_CACHE: dict = {}


def icon_rows(name: str, bg):
    """The button picture blended over bg, as BGRA rows for Canvas.blit (cached)."""
    key = (name, tuple(bg))
    if key not in _ICON_CACHE:
        import base64
        import zlib
        from .button_data import HEIGHT, ICONS
        w, data = ICONS[name]
        raw = zlib.decompress(base64.b64decode(data))
        br, bgc, bb = bg
        rows = []
        for y in range(HEIGHT):
            row = bytearray(w * 4)
            for x in range(w):
                o = (y * w + x) * 4
                r, g, b, a = raw[o], raw[o + 1], raw[o + 2], raw[o + 3]
                row[x * 4:x * 4 + 4] = bytes(((b * a + bb * (255 - a)) // 255, (g * a + bgc * (255 - a)) // 255,
                                              (r * a + br * (255 - a)) // 255, 255))
            rows.append(bytes(row))
        _ICON_CACHE[key] = (w, rows)
    return _ICON_CACHE[key]


def draw_button(c, cx: int, cy: int, name: str, bg) -> int:
    """One button centred at cx, cy (pictures of the console's buttons); returns its width.
    up-down / left-right: a d-pad with those arms lit."""
    from .button_data import HEIGHT, ICONS
    if name in ICONS:
        w, rows = icon_rows(name, bg)
        c.blit(cx - w // 2, cy - HEIGHT // 2, rows)
        return w
    if name in ("updown", "leftright", "dpad"):
        s, t = 22, 8
        c.rect(cx - t // 2, cy - s // 2, t, s, KEY_BG)
        c.rect(cx - s // 2, cy - t // 2, s, t, KEY_BG)
        hi = (240, 240, 246)
        if name == "updown":
            c.rect(cx - t // 2 + 1, cy - s // 2, t - 2, 6, hi)
            c.rect(cx - t // 2 + 1, cy + s // 2 - 6, t - 2, 6, hi)
        elif name == "leftright":
            c.rect(cx - s // 2, cy - t // 2 + 1, 6, t - 2, hi)
            c.rect(cx + s // 2 - 6, cy - t // 2 + 1, 6, t - 2, hi)
        return s
    w = font(16).width(name) + (18 if len(name) > 2 else 14)
    h = 22
    c.round_rect(cx - w // 2, cy - h // 2, w, h, KEY_BG, h // 2 if len(name) > 2 else 6)
    c.text(cx, cy - 11, name, 16, (255, 255, 255), KEY_BG, align="center")
    return w


HINT_WORDS = {"Cima/Baixo": "updown", "↑↓": "updown", "Esq/Dir": "leftright", "←→": "leftright",
              "A": "A", "B": "B", "SELECT": "SELECT", "START": "START", "L1/R1": "L1/R1"}


def hint_parts(hint: str) -> list:
    """'Cima/Baixo escolher   A usar   SELECT voltar' -> [(["updown"], "escolher"), (["A"], "usar"), ...].
    Pieces with no button stay plain text."""
    parts = []
    for piece in [p.strip() for p in hint.split("   ") if p.strip()]:
        head, _, rest = piece.partition(" ")
        if head.rstrip(":") in HINT_WORDS and rest:
            if rest.startswith("ou "):   # "A ou SELECT: voltar"
                other, _, label = rest[3:].partition(" ")
                parts.append(([HINT_WORDS[head], HINT_WORDS.get(other.rstrip(":"), other)], label))
            else:
                parts.append(([HINT_WORDS[head.rstrip(":")]], rest))
        else:
            parts.append(([], piece))
    return parts


def draw_hint(c, hint: str, y: int, bg, fg) -> None:
    """The footer: button icons followed by what they do, centred."""
    from .render import font
    f = font(16)
    gap, pad = 18, 6

    from .button_data import ICONS

    def bw(b):
        if b == "L1/R1":
            return bw("L1") + 4 + bw("R1")
        if b in ICONS:
            return ICONS[b][0]
        return 22
    items = []
    for buttons, label in hint_parts(hint):
        w = sum(bw(b) for b in buttons) + 4 * max(0, len(buttons) - 1) + (pad if buttons else 0) + f.width(label)
        items.append((buttons, label, w))
    total = sum(w for *_, w in items) + gap * max(0, len(items) - 1)
    x = (W - total) // 2
    for buttons, label, w in items:
        for b in buttons:
            if b == "L1/R1":
                x += draw_button(c, x + bw("L1") // 2, y, "L1", bg) + 4
                x += draw_button(c, x + bw("R1") // 2, y, "R1", bg) + 4
                continue
            draw_button(c, x + bw(b) // 2, y, b, bg)
            x += bw(b) + 4
        if buttons:
            x += pad - 4
        x += c.text(x, y - 11, label, 16, fg, bg) + gap


PRESET_ORDER = list(PRESETS)
SHORT = {"equilibrado": "Equilibrado", "fluido": "Fluido (60 fps)", "latencia": "Latência mínima", "economia": "Economia",
         "qualidade": "Qualidade máx.", "personalizado": "Personalizado"}
UPD_DEMO = {"state": "available", "msg": "", "stage": "", "frac": 0.0,
            "info": {"current": __version__, "newer": True, "size": 7300000,
                     "latest": ".".join(__version__.split(".")[:2] + [str(int(__version__.split(".")[2]) + 1)])
                     if __version__.count(".") == 2 and __version__.split(".")[2].isdigit() else "0.9.0"}}
# Main menu tabs (side rail, L1/R1): a few items each instead of one long list.
TABS = (("Início", ("power", "games", "qr", "quit")),
        ("Conexão", ("conn", "pin", "devices", "auto")),
        ("Imagem", ("preset", "theme")),
        ("Sistema", ("update", "diag")))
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


ROOM_PAGE = "Sala online"


def arrow(c: Canvas, x: int, y: int, rgb, up: bool, size: int = 6) -> None:
    """A small solid triangle (the menu font has no arrow glyphs)."""
    for i in range(size):
        half = i if up else size - 1 - i
        c.rect(x - half, y + i, 2 * half + 1, 1, rgb)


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
        self.tab = 0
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
        self.qr_page = 0  # "QR code e endereço": 0 = home network, 1 = Tailscale (from anywhere), room
        self.funnel_st = {"available": True, "on": False, "url": "https://r36s.tail1a2b3.ts.net/"} if demo else None
        self.dev_top = 0  # first line shown on the "Aparelhos" screen
        # "Jogos multiplayer": the cards' games (library.py), the list's cursor and its options
        self.games = list(GAMES_DEMO) if demo else (library.load_cache()[1] or None)
        self.games_scanning = False
        self.g_sel = self.g_top = self.g_filter = 0
        self.g_all = False  # also games with one player or an unknown count
        self.g_menu = None  # index in the options of the selected game, None = closed
        self.launch = None  # the game to start when the menu closes
        self.thumbs = Loader(COVER_W, COVER_H, on_ready=self._redraw)

    @staticmethod
    def _demo_status():
        return {"version": __version__, "running": True, "clients": 1, "capture": "drm",
                "urls": ["http://192.168.1.50:8090/"], "hostname": "r36s", "autostart": False,
                "tailscale_urls": ["http://100.101.102.103:8090/"],
                "profile": {"preset": "equilibrado", "stylus": "off"}, "platform": "Arch R", "capture_error": None,
                "ui": {"theme": "ametista", "appearance": "dark"}, "connection": {"mode": "wifi"},
                "alt_port": 80, "visitors": [{"ip": "192.168.1.23", "kind": "ws", "device": "iPad", "ago": 4}],
                "viewers": [{"device": "iPad", "ip": "192.168.1.23", "since": int(time.time()) - 754,
                             "watching": True, "pin": True, "app": False},
                            {"device": "Windows", "ip": "192.168.1.40", "since": int(time.time()) - 20,
                             "watching": False, "pin": False, "app": False}]}

    def _redraw(self):
        self.dirty = True

    # -- items -------------------------------------------------------------------
    def items(self):
        """The current tab's rows (key, label, value)."""
        keys = TABS[self.tab % len(TABS)][1]
        rows = {it[0]: it for it in self.all_items()}
        return [rows[k] for k in keys if k in rows]

    def select_key(self, key: str):
        for i, (_name, keys) in enumerate(TABS):
            if key in keys:
                self.tab = i
                self.sel = [k for k, *_ in self.items()].index(key)
                return

    def all_items(self):
        st = self.st
        return [
            ("power", "Transmissão", "LIGADA" if st["running"] else "DESLIGADA"),
            ("games", "Jogos multiplayer", self.games_value()),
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
        if self.screen == "games":
            return self.act_games(action)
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
        if self.screen == "qr" and action == "ok" and len(self.qr_pages()) > 1 \
                and self.qr_pages()[self.qr_page % len(self.qr_pages())][0] == ROOM_PAGE:
            self.toggle_funnel()
            return True
        if self.screen == "qr" and action in ("left", "right", "up", "down") and len(self.qr_pages()) > 1:
            self.qr_page = (self.qr_page + (1 if action in ("right", "down") else -1)) % len(self.qr_pages())
            self.dirty = True
            return True
        if self.screen != "main":
            if action in ("ok", "back"):
                self.screen = "main"
                self.dirty = True
            return True
        if action in ("tab_prev", "tab_next"):
            self.tab = (self.tab + (1 if action == "tab_next" else -1)) % len(TABS)
            self.sel = 0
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
            elif key == "games" and action == "ok":
                self.open_games()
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
                self.check_funnel()
            elif key == "diag" and action == "ok":
                self.screen = "diag"
                self.diag_lines = ["Verificando…"]
                threading.Thread(target=self._diagnose, daemon=True).start()
        self.dirty = True
        return True

    # -- "Jogos multiplayer": the cards' games for 2+ players, with covers; A opens one -----
    def games_value(self) -> str:
        if self.games is None:
            return "Procurando…" if self.games_scanning else ""
        n = len(library.multiplayer(self.games))
        return f"{n} jogo" if n == 1 else f"{n} jogos"

    def open_games(self):
        self.screen = "games"
        self.g_menu = None
        self.scan_games()

    def scan_games(self, force=False):
        """Read the cards again in the background (the cached list stays on screen meanwhile)."""
        if self.demo or self.games_scanning:
            return
        self.games_scanning = True
        self.dirty = True

        def work():
            try:
                games, rescanned = library.refresh(force=force)
                self.games = games
                if force:
                    self.notify(f"{len(library.multiplayer(games))} jogos multiplayer encontrados", OK)
            except Exception as e:  # noqa: BLE001
                self.notify(f"Não deu para ler os jogos: {e}", BAD)
                if self.games is None:
                    self.games = []
            finally:
                self.games_scanning = False
                self.dirty = True
        threading.Thread(target=work, daemon=True).start()

    def game_view(self) -> list:
        games = library.multiplayer(self.games or [], self.g_all)
        name, keep = GAME_FILTERS[self.g_filter % len(GAME_FILTERS)]
        return [g for g in games if keep(g)]

    def game_options(self, g) -> list:
        """(key, label, value) of the options panel; g None = the list is empty."""
        opts = []
        if g:
            opts.append(("play", "Jogar agora" if (self.demo or library.can_launch()) else "Jogar (só no ArchR)", ""))
            auto = g["source"] != "voce"
            opts.append(("players", "Jogadores", f"{g['players'] or '?'}" + (" (automático)" if auto else " (você)")))
            opts.append(("hide", "Voltar para a lista" if g["hidden"] else "Tirar da lista", ""))
        opts.append(("all", "Mostrar todos os jogos", "Sim" if self.g_all else "Não"))
        opts.append(("rescan", "Procurar jogos de novo", ""))
        return opts

    def act_games(self, action: str) -> bool:
        view = self.game_view()
        n = len(view)
        self.g_sel = min(self.g_sel, max(0, n - 1))
        g = view[self.g_sel] if n else None
        self.dirty = True
        if self.g_menu is not None:
            opts = self.game_options(g)
            self.g_menu %= len(opts)
            key = opts[self.g_menu][0]
            if action == "up":
                self.g_menu = (self.g_menu - 1) % len(opts)
            elif action == "down":
                self.g_menu = (self.g_menu + 1) % len(opts)
            elif action == "back":
                self.g_menu = None
            elif key == "players" and action in ("ok", "left", "right"):
                # automatic -> 1 -> 2 -> 3 -> 4 -> automatic
                steps = [0, 1, 2, 3, 4]
                cur = g["players"] if g["source"] == "voce" else 0
                i = steps.index(cur) if cur in steps else 0
                self.set_game(g, players=steps[(i + (-1 if action == "left" else 1)) % len(steps)])
            elif action == "ok" and key == "play":
                if self.demo or not library.can_launch():
                    self.notify("Abrir jogos daqui só funciona no ArchR", BAD)
                else:
                    self.launch = g
                    return False
            elif action == "ok" and key == "hide":
                self.set_game(g, hidden=not g["hidden"])
                self.g_menu = None
            elif action in ("ok", "left", "right") and key == "all":
                self.g_all = not self.g_all
                self.g_sel = self.g_top = 0
                self.g_menu = None
            elif action == "ok" and key == "rescan":
                self.g_menu = None
                self.scan_games(force=True)
            return True
        if action == "up" and n:
            self.g_sel = (self.g_sel - 1) % n
        elif action == "down" and n:
            self.g_sel = (self.g_sel + 1) % n
        elif action in ("left", "right"):
            self.g_filter = (self.g_filter + (-1 if action == "left" else 1)) % len(GAME_FILTERS)
            self.g_sel = self.g_top = 0
        elif action == "ok":
            self.g_menu = 0
        elif action == "back":
            self.screen = "main"
        return True

    def set_game(self, g, players=None, hidden=None):
        """The user's own choice for one game, kept in config/games.json."""
        if not self.demo:
            try:
                library.save_override(g["path"], players=players, hidden=hidden)
            except OSError as e:
                self.notify(f"Não deu para salvar: {e.strerror or e}", BAD)
                return
        if hidden is not None:
            g["hidden"] = hidden
            self.notify("Fora da lista" if hidden else "De volta na lista", OK)
        if players is not None:
            if players:
                g["players"], g["source"] = players, "voce"
                self.notify(f"{g['name']}: {players} jogador(es)", OK)
            else:
                self.notify("Jogadores: automático", OK)
                self.scan_games(force=False)  # the automatic count comes back with the scan

    def _draw_games(self, c: Canvas):
        name = GAME_FILTERS[self.g_filter % len(GAME_FILTERS)][0]
        c.text(16, 64, "Jogos multiplayer" + ("  ·  todos" if self.g_all else ""), 20, TEXT, BG)
        c.text(W - 16, 68, f"< {name} >", 16, ACCENT, BG, align="right")
        view = self.game_view()
        if self.games is None:
            c.text(W // 2, 200, "Procurando jogos nos cartões…", 16, MUTED, BG, align="center")
            return
        if not view:
            lines = ["Nenhum jogo para mais de um jogador aqui.",
                     "A: opções (mostrar todos os jogos, procurar de novo)"]
            if self.g_filter:
                lines[0] = "Nenhum jogo neste filtro. Esq/Dir troca o filtro."
            for i, line in enumerate(lines):
                c.text(W // 2, 190 + i * 26, line, 16, MUTED if i else TEXT, BG, max_w=W - 40, align="center")
        n = len(view)
        self.g_sel = min(self.g_sel, max(0, n - 1))
        if self.g_sel < self.g_top:
            self.g_top = self.g_sel
        elif self.g_sel >= self.g_top + GAME_ROWS:
            self.g_top = self.g_sel - GAME_ROWS + 1
        y = GAME_Y0
        for i in range(self.g_top, min(n, self.g_top + GAME_ROWS)):
            g = view[i]
            sel = i == self.g_sel
            bg = PANEL if sel else BG
            c.round_rect(16, y, W - 32, GAME_ROWH - 4, bg, 10)
            if sel:
                c.round_rect(16, y, 5, GAME_ROWH - 4, ACCENT, 2)
            cy = y + (GAME_ROWH - 4 - COVER_H) // 2
            t = self.thumbs.get(g.get("image") or "", bg)
            if t:
                c.blit(30, cy, t.rows)
            else:
                c.round_rect(30, cy, COVER_W, COVER_H, LINE, 6)
                c.text(30 + COVER_W // 2, cy + COVER_H // 2 - 10, (g["name"][:1] or "?").upper(), 20, MUTED, LINE,
                       align="center")
            x = 30 + COVER_W + 14
            badge = f"{g['players']}P" if g["players"] else "?"
            bw = 84 if g["link"] else 46
            c.text(x, y + 8, g["name"], 20, TEXT if not g["hidden"] else MUTED, bg, max_w=W - x - bw - 44)
            sub = SYSTEM_LABELS.get(g["system"], g["system"].upper()) + "  ·  " + SOURCE_LABELS.get(g["source"], "")
            if g["hidden"]:
                sub += "  ·  fora da lista"
            c.text(x, y + 35, sub, 16, MUTED, bg, max_w=W - x - bw - 44)
            pill = ACCENT if g["players"] >= 2 else LINE
            c.round_rect(W - 32 - bw, y + 18, bw, 26, pill, 13)
            c.text(W - 32 - bw // 2, y + 21, badge + (" link" if g["link"] else ""), 16,
                   DARK if g["players"] >= 2 else MUTED, pill, align="center")
            y += GAME_ROWH
        if self.g_top > 0:
            arrow(c, W // 2, GAME_Y0 - 8, MUTED, up=True)
        if self.g_top + GAME_ROWS < n:
            arrow(c, W - 22, H - 52, MUTED, up=False)
        if not self.toast[0] and n:
            tip = ("Procurando jogos novos…" if self.games_scanning else
                   "P2 a P4: na página do ScreenBridge, Controles > Jogadores")
            c.text(W // 2, H - 58, tip, 16, MUTED, BG, max_w=W - 40, align="center")
        if self.g_menu is not None:
            self._draw_game_menu(c, view[self.g_sel] if n else None)

    def _draw_game_menu(self, c: Canvas, g):
        opts = self.game_options(g)
        self.g_menu %= len(opts)
        bw, rowh = 420, 40
        bh = 56 + rowh * len(opts)
        bx, by = (W - bw) // 2, max(64, (H - bh) // 2 - 10)
        c.round_rect(bx - 2, by - 2, bw + 4, bh + 4, LINE, 14)
        c.round_rect(bx, by, bw, bh, PANEL, 12)
        title = g["name"] if g else "Opções"
        c.text(bx + bw // 2, by + 12, title, 20, TEXT, PANEL, max_w=bw - 32, align="center")
        y = by + 48
        for i, (key, label, value) in enumerate(opts):
            sel = i == self.g_menu
            bg = ACCENT if sel else PANEL
            if sel:
                c.round_rect(bx + 12, y, bw - 24, rowh - 4, ACCENT, 8)
            c.text(bx + 26, y + 6, label, 20 if key == "play" else 16, DARK if sel else TEXT, bg, max_w=bw - 180)
            if value:
                c.text(bx + bw - 26, y + 8, ("< " + value + " >") if sel and key in ("players", "all") else value,
                       16, DARK if sel else ACCENT, bg, align="right")
            y += rowh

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
        c.wallpaper(BG, ACCENT)
        st = self.st
        hi = tuple(min(255, ch + int((255 - ch) * 0.34)) for ch in PANEL)
        sh = tuple(max(0, int(ch * 0.35)) for ch in BG)
        c.rect(0, 0, W, 56, PANEL)
        c.rect(0, 0, W, 2, hi)
        c.rect(0, 56, W, 3, sh)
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
        elif self.screen == "games":
            self._draw_games(c)
        else:
            self._draw_main(c)
        # footer
        c.rect(0, H - 39, W, 3, sh)
        c.rect(0, H - 36, W, 36, PANEL)
        c.rect(0, H - 36, W, 2, hi)
        hint = "A ou SELECT voltar"
        if self.screen == "main":
            change = any(k in ("preset", "theme") for k, *_ in self.items())
            hint = "Cima/Baixo escolher   " + ("Esq/Dir mudar   " if change else "") + "A abrir   L1/R1 abas   SELECT sair"
        if self.screen in ("conn", "pin"):
            hint = "Cima/Baixo escolher   A usar   SELECT voltar"
        if self.screen == "qr" and len(self.qr_pages()) > 1:
            on_room = self.qr_pages()[self.qr_page % len(self.qr_pages())][0] == ROOM_PAGE
            ready = (self.funnel_st or {}).get("state", "ready") == "ready"
            hint = ("Cima/Baixo escolher   A " + ("ligar/desligar" if ready else "conectar") + "   SELECT voltar"
                    if on_room else "Cima/Baixo escolher   SELECT voltar")
        if self.screen == "devices":
            hint = ("Cima/Baixo rolar   A apagar tentativas   SELECT voltar" if self.pairing.failures
                    else "Cima/Baixo rolar   SELECT voltar")
        if self.screen == "games":
            hint = ("Cima/Baixo escolher   Esq/Dir mudar   A usar   SELECT fechar" if self.g_menu is not None
                    else "Cima/Baixo escolher   Esq/Dir filtro   A jogar/opções   SELECT voltar")
        if self.screen == "update":
            hint = {"available": "A atualizar agora   SELECT voltar", "running": "Não desligue o console",
                    "done": "Não desligue o console"}.get(self.upd["state"], "A verificar de novo   SELECT voltar")
        draw_hint(c, hint, H - 18, PANEL, MUTED)
        msg, until, col = self.toast
        if self.busy:
            msg, until, col = "Aguarde…", time.monotonic() + 1, ACCENT
        if msg and time.monotonic() < until:
            c.round_rect(40, H - 84, W - 80, 38, TOAST, 10)
            c.text(W // 2, H - 75, msg, 16, col, TOAST, max_w=W - 100, align="center")

    def _draw_tabs(self, c: Canvas):
        """Side rail: the main menu's tabs, L1 above and R1 below to switch."""
        x0, w, top, bottom = 12, 116, 66, 432
        c.round_rect(x0, top, w, bottom - top, PANEL, 14)
        cx = x0 + w // 2
        draw_button(c, cx, top + 20, "L1", PANEL)
        for i, (name, _keys) in enumerate(TABS):
            y = top + 44 + i * 52
            on = i == self.tab % len(TABS)
            if on:
                c.round_rect(x0 + 8, y, w - 16, 44, ACCENT, 12)
            c.text(cx, y + 8, name, 20, DARK if on else MUTED, ACCENT if on else PANEL, max_w=w - 20, align="center")
        draw_button(c, cx, bottom - 22, "R1", PANEL)

    def _draw_main(self, c: Canvas):
        self._draw_tabs(c)
        home = TABS[self.tab % len(TABS)][0] == "Início"
        x0, y0 = 140, 66
        wmenu = 252 if home else W - 12 - x0
        rowh = 52
        for i, (key, label, value) in enumerate(self.items()):
            y = y0 + i * (rowh + 6)
            selected = i == self.sel
            bg = ACCENT if selected else PANEL
            fg = DARK if selected else TEXT
            c.round_rect(x0, y, wmenu, rowh, bg, 12)
            vw = 0
            if value:
                vcol = DARK if selected else (OK if value in ("LIGADA", "Sim") else ACCENT if key != "power" else MUTED)
                if key == "update" and self.upd["state"] == "available" and not selected:
                    vcol = OK
                if key == "devices" and self.pairing.failures and not selected:
                    vcol = BAD
                if home:   # narrow column next to the QR: the value goes under the name
                    c.text(x0 + 14, y + 28, value, 16, vcol, bg, max_w=wmenu - 28)
                else:
                    vw = c.text(x0 + wmenu - 14, y + 16, value, 16, vcol, bg, max_w=wmenu // 2 - 10, align="right")
            ly = y + (3 if home and value else 12)
            c.text(x0 + 14, ly, label, 20, fg, bg, max_w=wmenu - 28 - (vw + 10 if vw else 0))
        if not home:
            return
        # right panel
        px0, pw = 402, 222
        c.round_rect(px0, 66, pw, 366, PANEL, 14)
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

    def qr_pages(self) -> list:
        """[(label, urls)]: the home network, Tailscale when the console has it, and the
        online room's public address (Tailscale Funnel) with its on/off switch."""
        pages = [("Rede de casa", self.st.get("urls") or [])]
        if self.st.get("tailscale_urls"):
            pages.append(("Tailscale", self.st["tailscale_urls"]))
        fs = self.funnel_st
        if fs and fs.get("available"):
            pages.append((ROOM_PAGE, [fs["url"]] if fs.get("on") and fs.get("url") else []))
        return pages

    def funnel(self):
        from .. import config as config_mod
        from ..room import Funnel
        cfg = config_mod.load()
        port = cfg.getint("room", "guest_port") if cfg.get("room", "guest_port") else 0
        return Funnel(port, cfg.get("room", "tailscale"), cfg.get("room", "public_url")) if port else None

    def check_funnel(self):
        """Is the room open to the internet? (a few tailscale commands: off the UI loop)"""
        if self.demo:
            return

        def work():
            f = self.funnel()
            self.funnel_st = f.status() if f else None
            self.dirty = True
        threading.Thread(target=work, daemon=True).start()

    def toggle_funnel(self):
        fs = self.funnel_st or {}
        on = not fs.get("on")
        if fs.get("state") in ("missing", "off", "login"):
            self.connect_tailscale()
            return

        def work():
            if self.demo:
                self.funnel_st = dict(fs, on=on)
                return True, "Sala aberta na internet" if on else "Sala fechada"
            f = self.funnel()
            st = f.set(on) if f else {"error": "Sala desligada na configuração"}
            self.funnel_st = st
            if st.get("on") == on:
                return True, "Sala aberta na internet" if on else "Sala fechada: ninguém de fora entra"
            if st.get("approve"):
                return False, "Libere o Funnel na sua conta Tailscale (link na página, menu Sala)"
            return False, (st.get("error") or "O Tailscale não aceitou").splitlines()[0][:80]
        self.run_bg(work)

    def connect_tailscale(self):
        """A on the room page while Tailscale is not ready: install / start / sign in."""
        def work():
            if self.demo:
                self.funnel_st = dict(self.funnel_st or {}, state="login", error="",
                                      login="https://login.tailscale.com/a/1a2b3c4d5e6f")
                return True, "Leia o QR com o celular para entrar no Tailscale"
            f = self.funnel()
            if not f:
                return False, "Sala desligada na configuração"

            def say(t):
                self.funnel_st = dict(self.funnel_st or {}, busy=t)
                self.dirty = True
            st = f.connect(say)
            self.funnel_st = st
            if st.get("state") == "ready":
                return True, "Tailscale conectado. A liga a sala"
            if st.get("login"):
                return True, "Leia o QR com o celular para entrar no Tailscale"
            return False, (st.get("error") or "O Tailscale não respondeu")[:80]
        self.run_bg(work)

    def _draw_qr_screen(self, c: Canvas):
        st = self.st
        hs = self.hotspot()
        if hs:
            self._draw_hotspot_qr(c, hs)
            return
        pages = self.qr_pages()
        page = self.qr_page % len(pages)
        label, urls = pages[page]
        if not st["running"]:
            line, col = "Ligue a transmissão no menu para abrir no iPad/PC", MUTED
        else:
            line, col = self.visitor_line()
        if self.pairing.enabled:
            line, col = f"PIN {self.pairing.pin}   ·   " + line, col
        if len(pages) > 1:
            self._draw_qr_split(c, pages, page, line, col)
            return
        if not urls:
            c.text(W // 2, 200, "Sem rede — conecte o Wi-Fi", 20, BAD, BG, align="center")
            return
        url = urls[0]
        c.qr(W // 2 - 152, 64, 304, QrCode(url).modules)
        alt = st.get("alt_port")
        shown = url + (f"   ou   http://{url.split('//', 1)[1].split(':', 1)[0]}/" if alt == 80 else "")
        c.text(W // 2, 374, shown, 20, ACCENT, BG, max_w=W - 24, align="center")
        c.text(W // 2, 404, line, 16, col, BG, max_w=W - 32, align="center")

    def _draw_room_card(self, c: Canvas, qx: int, qw: int, top: int, h: int):
        """The online room's switch: big on/off pill, the public address, what A does."""
        fs = self.funnel_st or {}
        on = bool(fs.get("on"))
        cx = qx + qw // 2
        if fs.get("state") in ("missing", "off", "login"):
            self._draw_ts_card(c, fs, cx, qw, top, h)
            return
        c.text(cx, top + 34, "Sala na internet", 20, TEXT, PANEL, align="center")
        pw, ph = 200, 54
        px0, py0 = cx - pw // 2, top + 76
        c.round_rect(px0, py0, pw, ph, PILL_ON if on else PILL_OFF, ph // 2)
        knob = px0 + pw - ph + 5 if on else px0 + 5
        c.round_rect(knob, py0 + 5, ph - 10, ph - 10, OK if on else MUTED, (ph - 10) // 2)
        label_x = px0 + (pw - ph) // 2 + (0 if on else ph)
        c.text(label_x + 6, py0 + 14, "LIGADA" if on else "DESLIGADA", 20, OK if on else MUTED,
               PILL_ON if on else PILL_OFF, align="center")
        lines = (["Aberta em", (fs.get("url") or "").replace("https://", "").rstrip("/")] if on
                 else ["Fechada: ninguém de fora", "consegue entrar."])
        for i, t in enumerate(lines):
            c.text(cx, py0 + ph + 30 + i * 26, t, 20 if (on and i == 1) else 16, ACCENT if (on and i == 1) else MUTED,
                   PANEL, max_w=qw - 24, align="center")
        if fs.get("error"):
            for i, t in enumerate(wrap(fs["error"].splitlines()[0], 16, qw - 32, 2)):
                c.text(cx, top + h - 92 + i * 22, t, 16, BAD, PANEL, align="center")
        c.text(cx, top + h - 40, "A: " + ("desligar" if on else "ligar") + "   ·   convite na página, menu Sala", 16,
               MUTED, PANEL, max_w=qw - 24, align="center")

    def _draw_ts_card(self, c: Canvas, fs: dict, cx: int, qw: int, top: int, h: int):
        """Tailscale not ready yet: what is missing and what A does; the sign-in QR once there is one."""
        state, login = fs.get("state"), fs.get("login")
        now = time.monotonic()
        if state == "login" and not self.busy and now - getattr(self, "_ts_poll", 0) > 3:
            self._ts_poll = now   # notice the sign-in done on the phone
            self.check_funnel()
        if login:
            c.text(cx, top + 16, "Entre na sua conta Tailscale", 20, TEXT, PANEL, align="center")
            size = 200
            x0, y0 = cx - size // 2, top + 62
            c.round_rect(x0 - 10, y0 - 10, size + 20, size + 20, (255, 255, 255), 14)
            c.qr(x0, y0, size, QrCode(login).modules)
            for i, t in enumerate(wrap("Aponte a câmera do celular e faça login. A sala fica pronta sozinha.",
                                       16, qw - 40, 2)):
                c.text(cx, y0 + size + 22 + i * 22, t, 16, MUTED, PANEL, align="center")
            return
        title = {"missing": "Tailscale não instalado", "off": "Tailscale desligado"}.get(state, "Tailscale sem login")
        c.text(cx, top + 40, title, 20, TEXT, PANEL, align="center")
        what = {"missing": "O ScreenBridge baixa e instala o Tailscale (uns 30 MB) e depois mostra o QR de login.",
                "off": "O ScreenBridge liga o Tailscale e mostra o QR para você entrar na sua conta.",
                }.get(state, "O ScreenBridge mostra um QR para você entrar na sua conta Tailscale.")
        y = top + 92
        for t in wrap(what, 16, qw - 40, 4):
            c.text(cx, y, t, 16, MUTED, PANEL, align="center")
            y += 24
        busy = fs.get("busy") if self.busy else ""
        if busy:
            c.text(cx, y + 24, busy, 20, ACCENT, PANEL, align="center")
        else:
            label = "A: instalar e conectar" if state == "missing" else "A: conectar"
            bw = 260
            c.round_rect(cx - bw // 2, y + 10, bw, 46, ACCENT, 23)
            c.text(cx, y + 22, label, 20, DARK, ACCENT, align="center")
        if fs.get("error") and not busy and state != "missing":
            for i, t in enumerate(wrap(fs["error"], 16, qw - 32, 2)):
                c.text(cx, top + h - 64 + i * 22, t, 16, BAD, PANEL, align="center")

    def _draw_qr_split(self, c: Canvas, pages: list, page: int, line: str, col):
        """Two addresses: a side menu card (which one) and a QR card, same top and bottom."""
        top, bottom = 68, 432
        h = bottom - top
        # -- side menu -------------------------------------------------------------------
        lx, lw = 16, 208
        c.round_rect(lx, top, lw, h, PANEL, 14)
        c.text(lx + 16, top + 12, "ENDEREÇO", 16, MUTED, PANEL)
        notes = {ROOM_PAGE: "Amigos entram pelo convite, com o PIN da sala. Desligada, ninguém de fora entra.",
                 "Rede de casa": "No mesmo Wi-Fi ou cabo do console. Funciona em qualquer aparelho.",
                 "Tailscale": "De qualquer lugar, nos seus aparelhos com o app Tailscale. Amigos entram pelo "
                              "convite do menu Sala."}
        ry = top + 40
        for i, (name, urls) in enumerate(pages):
            on = i == page
            if on:
                c.round_rect(lx + 8, ry, lw - 16, 40, ACCENT, 12)
            bg = ACCENT if on else PANEL
            c.round_rect(lx + 20, ry + 15, 10, 10, (DARK if on else OK) if urls else MUTED, 5)  # has an address / is open?
            c.text(lx + 40, ry + 8, name, 20, DARK if on else TEXT, bg, max_w=lw - 52)
            ry += 44
        c.rect(lx + 16, ry + 6, lw - 32, 1, LINE)
        for i, t in enumerate(wrap(notes.get(pages[page][0], ""), 16, lw - 32, 5)):
            c.text(lx + 16, ry + 20 + i * 22, t, 16, MUTED, PANEL)
        # -- QR card ---------------------------------------------------------------------
        qx, qw = lx + lw + 12, W - 16 - (lx + lw + 12)
        c.round_rect(qx, top, qw, h, PANEL, 14)
        cx = qx + qw // 2
        name, urls = pages[page]
        if name == ROOM_PAGE:
            self._draw_room_card(c, qx, qw, top, h)
            return
        if not urls:
            c.text(cx, top + h // 2 - 12, "Sem endereço agora", 20, BAD, PANEL, align="center")
            sub = "Ligue o Tailscale no console" if name == "Tailscale" else "Conecte o Wi-Fi"
            c.text(cx, top + h // 2 + 16, sub, 16, MUTED, PANEL, align="center")
            return
        if name == "Tailscale":
            line, col = "Aponte a câmera de um aparelho seu", MUTED
        # QR + address + status as one block, centred in the card; long text wraps instead of being cut
        addr = wrap(urls[0].replace("http://", "").rstrip("/"), 20, qw - 32, 2)
        status = wrap(line, 16, qw - 40, 2)
        if len(status) > 1 and "·" in line:  # break at the dot, not in the middle of a phrase
            status = [p.strip() for p in line.rsplit("·", 1)]
        size = 220 if len(addr) + len(status) > 2 else 236
        block = size + 12 + 14 + len(addr) * 26 + 6 + len(status) * 22
        qy = top + (h - block) // 2 + 6
        c.round_rect(cx - size // 2 - 8, qy - 8, size + 16, size + 16, (255, 255, 255), 14)
        c.qr(cx - size // 2, qy, size, QrCode(urls[0]).modules)
        y = qy + size + 6 + 14
        for t in addr:
            c.text(cx, y, t, 20, ACCENT, PANEL, max_w=qw - 24, align="center")
            y += 26
        y += 6
        for t in status:
            c.text(cx, y, t, 16, col, PANEL, max_w=qw - 28, align="center")
            y += 22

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


def start_game(game: dict, sdl_pads) -> None:
    """Run the game the way ArchR's launcher does (runemu.sh, the pads in SDL order, so the
    controllers ScreenBridge adds come in as P2-P4), then come back to this list.

    This menu runs as a Ports entry, inside runemu.sh's own session: runemu.sh is made to be
    called this way by other launchers (see its "Other launchers" notes). The menu's Python
    is replaced by a small shell while the game runs, so it holds no memory meanwhile."""
    from .. import config as config_mod
    server_dir = str(config_mod.PROJECT_ROOT / "server")
    args = library.launch_args(game, sdl_pads)
    print("ScreenBridge: abrindo", " ".join(args), flush=True)
    script = ('"$@"; cd "$SB_SERVER_DIR" && PYTHONPATH="$SB_SERVER_DIR" '
              'exec "$SB_PYTHON" -m screenbridge.console_ui --open games')
    os.environ["SB_SERVER_DIR"] = server_dir
    os.environ["SB_PYTHON"] = sys.executable
    os.execv("/bin/sh", ["sh", "-c", script, "sh"] + args)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="screenbridge.console_ui")
    ap.add_argument("--window", action="store_true", help="windowed (development)")
    ap.add_argument("--screenshot", help="render one screen to PNG and exit (docs)")
    ap.add_argument("--screen", default="main", choices=["main", "qr", "diag", "conn", "update", "pin", "devices", "games"])
    ap.add_argument("--open", choices=["games"], help="open on this screen (back from a game started here)")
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
        app.tab = int(os.environ.get("SB_SHOT_TAB", "0"))
        if args.screen == "games":
            app.g_sel = args.select
            app.g_menu = 0 if os.environ.get("SB_SHOT_MENU") else None
        if args.screen == "qr" and os.environ.get("SB_SHOT_TS"):   # docs: the room page, Tailscale not ready
            ts = os.environ["SB_SHOT_TS"]
            app.funnel_st = {"available": True, "state": ts, "on": False, "url": "", "error": "",
                             "login": "https://login.tailscale.com/a/7f3k2m9q" if ts == "login" else ""}
            app.qr_page = len(app.qr_pages()) - 1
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
    if args.open == "games":
        app.open_games()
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
        sdl_pads = disp.joysticks() if app.launch else []
        disp.close()
    if app.launch:
        start_game(app.launch, sdl_pads)  # does not return
    if app.reopen:  # after an update: start the menu again with the new code (same process, same launcher)
        from .. import config as config_mod
        server_dir = str(config_mod.PROJECT_ROOT / "server")
        os.environ["PYTHONPATH"] = server_dir
        os.chdir(server_dir)
        os.execv(sys.executable, [sys.executable, "-m", "screenbridge.console_ui"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
