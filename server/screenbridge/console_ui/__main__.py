"""ScreenBridge menu on the console screen (opened from Ports / Tools).

    python3 -m screenbridge.console_ui                 # on the console
    python3 -m screenbridge.console_ui --window        # dev: SDL window, arrows/Enter/Esc
    python3 -m screenbridge.console_ui --screenshot out.png --screen main --demo   # docs
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import threading
import time

if __name__ == "__main__" and not {"--screenshot", "--demo", "-h", "--help"} & set(sys.argv[1:]):
    # The window and an opening animation first; this module (and its heavy imports) loads
    # meanwhile in a thread, then main() runs in the same window. See splash.py.
    from .splash import boot
    sys.exit(boot(sys.argv[1:]))

from .. import __version__
from .. import cover
from .. import library
from ..ctl import Controller
from ..pairing import Pairing
from ..settings_store import APPEARANCES, PRESETS, THEMES
from . import theme as themes
from .qr import QrCode
from .render import Canvas, font, mix
from .thumbs import Loader
from . import lobby as lobby_mod
from . import faces as faces_mod
from . import together
from . import gamemenu
from . import melhorias as mel_mod
from .. import prepare3ds, prepare_more
from .. import netplay

W, H = 640, 480
DEV_ROWS, DEV_ROWH = 11, 30  # "Aparelhos" screen
GAME_ROWS, GAME_ROWH, GAME_Y0 = 6, 58, 92  # "Jogos multiplayer" screen
GAME_FOOT = 24  # its footer: lower than the others, so one more game fits
COVER_W, COVER_H = 40, 50
GAME_FILTERS = (("Todos", lambda g: True),
                ("2 jogadores", lambda g: g["players"] == 2 and not g["link"]),
                ("3 ou mais", lambda g: g["players"] >= 3 and not g["link"]),
                ("Outro console", lambda g: g["link"]))
# Letter editor (search here, the nickname in Amigos): Left/Right pick, A adds, Y deletes, "pronto" ends.
ED_CHARS = tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789") + (" ", "pronto")


def plain(s: str) -> str:
    """Lower case without accents, for searching names."""
    import unicodedata
    return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()


def initial(name: str) -> str:
    ch = plain(name)[:1].upper()
    return ch if ch.isalpha() else "#"


SYSTEM_LABELS = {"nes": "NES", "snes": "SNES", "sfc": "SNES", "n64": "Nintendo 64", "gb": "Game Boy", "gbc": "Game Boy Color",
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


def icon_rows(name: str, bg, h: int = 24):
    """The button picture blended over bg, as BGRA rows for Canvas.blit (cached).
    h: 24 (the usual footer) or 18 (the compact one)."""
    key = (name, tuple(bg), h)
    if key not in _ICON_CACHE:
        import base64
        import zlib
        from .button_data import BY_HEIGHT
        HEIGHT = h
        w, data = BY_HEIGHT[h][name]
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


def _cov(c, x: int, y: int, rgb, a: float) -> None:
    if a > 0:
        c._blend_px(int(round(x)), int(round(y)), rgb, 255 if a >= 1 else int(a * 255))


def _disc(c, cx: float, cy: float, r: float, rgb) -> None:
    """Filled circle. The edge is a one-pixel ramp, so it does not stair-step."""
    pad = int(r + 2)
    for yy in range(int(cy) - pad, int(cy) + pad + 1):
        for xx in range(int(cx) - pad, int(cx) + pad + 1):
            d = math.hypot(xx + 0.5 - cx, yy + 0.5 - cy)
            _cov(c, xx, yy, rgb, min(1.0, r + 0.75 - d))


def _tri(c, x: float, y: int, w: float, h: int, rgb) -> None:
    """Filled triangle, apex on top. Each row's edges are fractional, not steps."""
    for row in range(h):
        half = (w / 2) * ((row + 0.5) / h)
        cx = x + w / 2
        left, right = cx - half, cx + half
        for px in range(int(math.floor(left)), int(math.ceil(right))):
            overlap = min(px + 1, right) - max(float(px), left)
            _cov(c, px, y + row, rgb, overlap)


def _tab_icon(c, x: int, y: int, kind: str, rgb, bg) -> None:
    """16×16 icon for the side rail. Diagonals and circles are anti-aliased."""
    x, y = int(round(x)), int(round(y))
    if kind == "home":
        _tri(c, x, y + 1, 16, 8, rgb)
        c.rect(x + 3, y + 8, 10, 7, rgb)
        c.rect(x + 6, y + 11, 4, 4, bg)
    elif kind == "link":
        _disc(c, x + 4.5, y + 8, 2.6, rgb)
        c.round_rect(x + 4, y + 6, 8, 4, rgb, 2)
        _disc(c, x + 11.5, y + 8, 2.6, rgb)
    elif kind == "people":
        _disc(c, x + 11.5, y + 4.5, 2.4, rgb)            # the friend behind
        c.round_rect(x + 8, y + 8, 8, 6, rgb, 3)
        _disc(c, x + 5.5, y + 5.5, 3.6, bg)               # a gap, then the one in front
        _disc(c, x + 5.5, y + 5.5, 2.6, rgb)
        c.round_rect(x, y + 9, 12, 7, bg, 3)
        c.round_rect(x + 1, y + 10, 10, 6, rgb, 3)
    elif kind == "image":
        c.round_rect(x + 1, y + 2, 14, 12, rgb, 3)
        c.round_rect(x + 3, y + 4, 10, 8, bg, 2)
        _disc(c, x + 6, y + 7, 1.5, rgb)
        _tri(c, x + 5, y + 9, 8, 4, rgb)
    else:
        for i, kx in enumerate((4, 11, 7)):
            yy = y + 2 + i * 5
            c.round_rect(x + 1, yy, 14, 2, rgb, 1)
            _disc(c, x + kx, yy + 1, 2.2, rgb)


def draw_button(c, cx: int, cy: int, name: str, bg, h: int = 24) -> int:
    """One button centred at cx, cy (pictures of the console's buttons); returns its width.
    up-down / left-right: a d-pad with those arms lit. h: 24, or 18 for the compact footer."""
    from .button_data import BY_HEIGHT
    if name in BY_HEIGHT[h]:
        w, rows = icon_rows(name, bg, h)
        c.blit(cx - w // 2, cy - h // 2, rows)
        return w
    if name in ("updown", "leftright", "dpad"):
        s, t = (22, 8) if h >= 24 else (16, 6)
        c.rect(cx - t // 2, cy - s // 2, t, s, KEY_BG)
        c.rect(cx - s // 2, cy - t // 2, s, t, KEY_BG)
        hi = (240, 240, 246)
        if name == "updown":
            a = 6 if h >= 24 else 4
            c.rect(cx - t // 2 + 1, cy - s // 2, t - 2, a, hi)
            c.rect(cx - t // 2 + 1, cy + s // 2 - a, t - 2, a, hi)
        elif name == "leftright":
            a = 6 if h >= 24 else 4
            c.rect(cx - s // 2, cy - t // 2 + 1, a, t - 2, hi)
            c.rect(cx + s // 2 - a, cy - t // 2 + 1, a, t - 2, hi)
        return s
    fs = 16 if h >= 24 else 14
    w = font(fs).width(name) + (18 if len(name) > 2 else 14)
    ph = h - 2
    c.round_rect(cx - w // 2, cy - ph // 2, w, ph, KEY_BG, ph // 2 if len(name) > 2 else 6)
    text_mid(c, cx, cy, name, fs, (255, 255, 255), KEY_BG, align="center")
    return w


HINT_WORDS = {"Cima/Baixo": "updown", "↑↓": "updown", "Esq/Dir": "leftright", "←→": "leftright",
              "A": "A", "B": "B", "X": "X", "Y": "Y", "SELECT": "SELECT", "START": "START", "L1/R1": "L1/R1"}


def hint_parts(hint: str) -> list:
    """'Cima/Baixo escolher   A usar   B voltar' -> [(["updown"], "escolher"), (["A"], "usar"), ...].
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


def draw_hint(c, hint: str, y: int, bg, fg, gap: int = 18, small: bool = False) -> None:
    """The footer: button icons followed by what they do, centred.
    small: 18 px buttons and 14 px text (the compact footer of Jogos multiplayer)."""
    from .render import font
    fs, bh = (14, 18) if small else (16, 24)
    f = font(fs)
    pad = 4 if small else 6

    from .button_data import BY_HEIGHT
    ICONS = BY_HEIGHT[bh]

    def bw(b):
        if b == "L1/R1":
            return bw("L1") + 4 + bw("R1")
        if b in ICONS:
            return ICONS[b][0]
        return 22 if bh >= 24 else 16
    items = []
    for buttons, label in hint_parts(hint):
        w = sum(bw(b) for b in buttons) + 4 * max(0, len(buttons) - 1) + (pad if buttons else 0) + f.width(label)
        items.append((buttons, label, w))
    total = sum(w for *_, w in items) + gap * max(0, len(items) - 1)
    while total > W - 12 and gap > 6:  # a long hint: closer together before it runs off the screen
        gap -= 2
        total = sum(w for *_, w in items) + gap * max(0, len(items) - 1)
    x = (W - total) // 2
    for buttons, label, w in items:
        for b in buttons:
            if b == "L1/R1":
                x += draw_button(c, x + bw("L1") // 2, y, "L1", bg, bh) + 4
                x += draw_button(c, x + bw("R1") // 2, y, "R1", bg, bh) + 4
                continue
            draw_button(c, x + bw(b) // 2, y, b, bg, bh)
            x += bw(b) + 4
        if buttons:
            x += pad - 4
        x += text_mid(c, x, y, label, fs, fg, bg) + gap


PRESET_ORDER = list(PRESETS)
SHORT = {"equilibrado": "Equilibrado", "fluido": "Fluido (60 fps)", "latencia": "Latência mínima", "economia": "Economia",
         "qualidade": "Qualidade máx.", "personalizado": "Personalizado"}
# Name and one line of what it changes, shown together in the quality dialog.
PRESET_HELP = {
    "equilibrado": ("Equilibrado", "30 fps, imagem boa. O padrão para a maioria dos jogos."),
    "fluido": ("Fluido", "60 fps. Para jogos de ação; gasta mais o console e o Wi-Fi."),
    "latencia": ("Latência mínima", "30 fps com menos atraso. Para uma rede boa ou cabo."),
    "economia": ("Economia", "20 fps, imagem pela metade. Jogos pesados e bateria."),
    "qualidade": ("Qualidade máxima", "30 fps, cor mais fiel. A imagem fica maior na rede."),
    "personalizado": ("Personalizado", "Os números foram editados na configuração."),
}
UPD_DEMO = {"state": "available", "msg": "", "stage": "", "frac": 0.0,
            "info": {"current": __version__, "newer": True, "size": 7300000,
                     "latest": ".".join(__version__.split(".")[:2] + [str(int(__version__.split(".")[2]) + 1)])
                     if __version__.count(".") == 2 and __version__.split(".")[2].isdigit() else "0.9.0"}}
# Main menu tabs (side rail, L1/R1): a few items each instead of one long list.
TABS = (("Início", ("power", "msgs", "join", "games", "qr")),
        ("Conexão", ("conn", "pin", "devices", "auto")),
        ("Imagem", ("preset", "theme")),
        ("Sistema", ("update", "melhorias", "diag", "quit")),
        ("Amigos", ()))   # rows from friends.json: see friend_items()
TAB_ICONS = ("home", "link", "image", "sliders", "people")
FRIEND_ROWS = 6  # what fits in the sheet
GAME_MENU_MAX_H = 360   # the START box (Ajustes): 60 px free above and below on the 480 px screen
CHAT_TYPE_MAX = 60   # letters typed with the on-screen letters (Mensagens > Escrever)
CHAT_QUICK = ("Já vou!", "Bora jogar!", "Um minuto", "Tô jogando agora", "Valeu!", "Boa!")


def ago(ts) -> str:
    """"agora", "há 5 min", "há 3 h", "ontem", "há 4 dias", or the date."""
    if not ts:
        return ""
    d = max(0, time.time() - float(ts))
    if d < 120:
        return "agora"
    if d < 3600:
        return f"há {int(d // 60)} min"
    if d < 86400:
        return f"há {int(d // 3600)} h"
    if d < 2 * 86400:
        return "ontem"
    if d < 7 * 86400:
        return f"há {int(d // 86400)} dias"
    return "em " + day(ts)


def day(ts) -> str:
    return time.strftime("%d/%m/%Y", time.localtime(float(ts or 0)))


def day_time(ts) -> str:
    return ago(ts) + time.strftime(" (%d/%m, %H:%M)", time.localtime(float(ts)))
BANNER_S = 12.0   # an invitation's banner stays this long (the call itself lasts longer)
ANIM = 0.32  # tab slide and selection pill, seconds
MEL_ANIM = 0.22  # Melhorias pages: quicker (her ask), the cards are baked ahead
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


def status_lines(text: str, width: int, size: int = 16, lines: int = 2) -> list:
    """The QR status. A break on '·' is used only when each side fits on one
    line. Otherwise the words flow onto the next line instead of being cut."""
    f = font(size)
    bits = [p.strip() for p in text.split("·") if p.strip()]
    if 1 < len(bits) <= lines and all(f.width(b) <= width for b in bits):
        return bits
    return wrap(text, size, width, lines)


_INK_MID: dict = {}


def ink_mid(size: int, text: str) -> float:
    """Vertical center of the drawn glyphs, measured from the top of the font box."""
    key = (size, text)
    hit = _INK_MID.get(key)
    if hit is not None:
        return hit
    f = font(size)
    top, bot, seen = f.height, 0, False
    for ch in text:
        w, _adv, alpha = f.glyphs.get(ch, f.fallback)
        for yy in range(f.height):
            row = alpha[yy * w:(yy + 1) * w]
            if any(a >= 16 for a in row):
                if yy < top:
                    top = yy
                if yy > bot:
                    bot = yy
                seen = True
    mid = ((top + bot) / 2) if seen else f.height / 2
    _INK_MID[key] = mid
    return mid


def text_mid(c, x, cy, text, size, fg, bg, max_w=None, align="left") -> int:
    """Draw `text` so its ink sits on the horizontal line `cy`."""
    return c.text(x, int(round(cy - ink_mid(size, text))), text, size, fg, bg, max_w=max_w, align=align)


def stamp_mid(c, x, cy, text, size, fg, bg, max_w=None, align="left") -> int:
    """text_mid for a flat background: cached letters (stamps), much faster on the console."""
    if max_w:
        text = font(size).fit(text, max_w)
    return c.stamp(int(x), int(round(cy - ink_mid(size, text))), text, size, fg, bg, align=align)


_SWATCHES: dict = {}


def _light_swatch(name: str, bw: int, bh: int) -> list:
    """The gradient of a light theme's swatch, on that theme's BG, as rows (painted once:
    pixel by pixel it took most of a press on the Tema screen)."""
    key = (name, bw, bh)
    rows = _SWATCHES.get(key)
    if rows is None:
        p = themes.palette("light", name)
        a = mix(p["ACCENT"], (255, 255, 255), 0.35)
        b = mix(p["LOGO"][1], (0, 0, 0), 0.20)
        r = 6
        t = Canvas(bw, bh)
        t.fill(p["BG"])
        for j in range(bh):
            for i in range(bw):
                dx = r - min(i, bw - 1 - i) - 0.5
                dy = r - min(j, bh - 1 - j) - 0.5
                if dx > 0 and dy > 0 and dx * dx + dy * dy > r * r:
                    continue  # rounded corner
                t.rect(i, j, 1, 1, mix(a, b, (i / (bw - 1) + j / (bh - 1)) / 2))
        rows = [bytes(t.buf[y * t.pitch:(y + 1) * t.pitch]) for y in range(bh)]
        _SWATCHES[key] = rows
    return rows


def spawn_hub_relay(session: str, key: str, port: int):
    """The friend's buttons through the hub, in a process of its own: the menu exec()s
    into the game, and a thread here would end with it (P2 would freeze at the lobby)."""
    import subprocess
    server_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env = dict(os.environ, PYTHONPATH=server_dir)
    try:
        err = open("/tmp/screenbridge-relay.log", "ab")
    except OSError:
        err = subprocess.DEVNULL
    return subprocess.Popen([sys.executable, "-m", "screenbridge.hubrelay", session, key, str(int(port))],
                            cwd=server_dir, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=err, start_new_session=True, close_fds=True)


def reach_any(addrs, port: int = 0, timeout: float = 1.5) -> str:
    """The first of a friend's addresses whose ScreenBridge answers from here ("" if none):
    the cable or Wi-Fi when both consoles are on it, Tailscale otherwise."""
    import socket
    from ..friends import PORT as FRIENDS_PORT
    for a in [str(x) for x in (addrs or [])][:4]:
        try:
            socket.create_connection((a, port or FRIENDS_PORT), timeout=timeout).close()
            return a
        except OSError:
            continue
    return ""


DECLINED: set = set()   # hub invites this console said no to (until the hub has it)


def decline_invite(cl, invite: str, tries: int = 6, sleep=time.sleep) -> bool:
    """Say no to a hub invite. The no has to reach the hub, or the friend's lobby keeps the
    seat as "convidado" until the invite expires: a dropped connection is tried again."""
    from ..cloud import CloudError
    DECLINED.add(invite)
    wait = 2.0
    for _ in range(tries):
        try:
            cl.invite_answer(invite, False)
            return True
        except CloudError as e:
            if e.status in (403, 404, 410):   # already over: nothing to say no to
                return False
        except Exception:  # noqa: BLE001 - offline for a moment
            pass
        sleep(wait)
        wait = min(wait * 2, 30.0)
    return False

class MenuApp:
    def __init__(self, ctl: Controller, demo: bool = False):
        self.ctl = ctl
        self.demo = demo
        self.mel = None
        self.sel = 0
        self.tab = 0
        self.tab_from = 0.0
        self.tab_t0 = 0.0
        self.sel_from = 0.0
        self.sel_t0 = 0.0
        self.slide = None  # page slide: from tab, to tab, start time, direction, outgoing row
        self._sheets: dict = {}
        self._static_sheets: dict = {}
        self._chromes = {}  # chrome signature -> Canvas (baked ahead while idle, see prebake)
        self.screen = "main"
        self.pick = None          # "preset" or "theme" while that dialog is open
        self.pick_i = 0
        self.pick_side = 0        # theme dialog: 0 escuro, 1 claro
        self.pick_saved = None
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
        self.dev_sel = 0  # line the cursor sits on (a connected device, or "apagar tentativas")
        # "Jogos multiplayer": the cards' games (library.py), the list's cursor and its options
        self.games = list(GAMES_DEMO) if demo else (library.load_cache()[1] or None)
        self.games_scanning = False
        self.g_sel = self.g_top = self.g_filter = 0
        self.g_all = False  # also games with one player or an unknown count
        self.g_menu = None  # index in the options of the selected game, None = closed
        self.g_sys = None     # only this system's games (X opens the chooser), None = all
        self.g_sys_pick = None  # index in the system chooser while it is open
        self.g_query = ""     # name search (Y), live
        self.g_edit = None    # index in ED_CHARS while the search line is being typed
        self.init_friends()
        self.g_jump = ("", 0.0)  # letter shown big after L1/R1, until
        self.launch = None  # the game to start when the menu closes
        self.g_wait = None  # the lobby (lobby.Lobby) of a game for several players, while it is open
        self.lobby_busy = False
        self.lobby_go = False  # the owner's page asked to start (taken by the main loop)
        self.j_sel = 0         # "Jogar junto": the chosen card
        self.gp_game, self.gp_sel = None, 0   # A on a game: how to play it (gamemenu.PLAY)
        self.lm_sel = 0        # the lobby's "Chamar mais gente" (gamemenu.MORE)
        self.share = None      # link + PIN or a code, big: {"kind", "url", "pin", "error"}
        self.jn_sel = self.ji_sel = 0   # "Entrar numa partida", its list of invites
        self.near = {"busy": False, "rows": [], "sent": set()}   # "Adicionar amigo": consoles nearby
        self.nr_sel = 0
        self.f_near_sock = None
        self.fl_kind, self.fl_sel = "friends", 0   # the list behind a row of the Amigos tab
        self.fa_sel, self.fa_query, self.fa_edit = 0, "", None   # "Lista de amigos": choice, search
        self.fp_fid = None         # the friend whose profile is open
        self.pic_sel = 0           # "Minha foto": the chosen ready-made picture
        self.faces = faces_mod.Faces(fetch=self._fetch_face, on_ready=self._faces_ready)
        self.gp_thumbs = Loader(44, 44, on_ready=self._redraw)
        self.j_mode = None     # how the next game is shared: None / friends / link / code
        self.j_game = None     # friends: the game whose invitations are being marked
        self.j_marks = set()   # friends: who gets an invitation
        self.j_psel = 0
        self.launch_extra = []  # runemu.sh arguments for the next game (netplay)
        self.np_wait = None     # guest: {fid, nick, host, game} while waiting for the host to start
        self.np_go = False      # guest: the host's game is up, open ours (taken by the main loop)
        self.banner = None      # an invitation sliding in at the top of any screen: A entra, B agora não
        self.o_sel = 0          # "Você e seus avisos": the row chosen
        self.screen_asked_ingame = False
        self._ig_supported = None
        self.thumbs = Loader(COVER_W, COVER_H, on_ready=self._redraw)

    @staticmethod
    def _demo_status():
        return {"version": __version__, "running": True, "clients": 1, "capture": "drm",
                "urls": ["http://192.168.1.50:8090/"], "hostname": "r36s", "autostart": False,
                "tailscale_urls": ["http://100.101.102.103:8090/"],
                "profile": {"preset": "equilibrado", "stylus": "off"}, "platform": "Arch R", "capture_error": None,
                "ui": {"theme": "ametista", "appearance": "dark"}, "connection": {"mode": "wifi"},
                "alt_port": 80, "visitors": [{"ip": "192.168.1.23", "kind": "ws", "device": "iPad", "ago": 4}],
                "viewers": [{"id": "c1", "device": "iPad", "ip": "192.168.1.23", "since": int(time.time()) - 754,
                             "watching": True, "pin": True, "app": False},
                            {"id": "c2", "device": "Windows", "ip": "192.168.1.40", "since": int(time.time()) - 20,
                             "watching": False, "pin": False, "app": False}]}

    def _redraw(self):
        self.dirty = True

    # -- items -------------------------------------------------------------------
    def items(self):
        """The current tab's rows (key, label, value)."""
        if TABS[self.tab % len(TABS)][0] == "Amigos":
            return self.friend_items()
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
            ("msgs", "Mensagens", self.msgs_value()),
            ("join", "Entrar numa partida", self.invites_value()),
            ("games", "Jogos multiplayer", self.games_value()),
            ("preset", "Qualidade", SHORT.get(st["profile"]["preset"], st["profile"]["preset"])),
            ("conn", "Conexão", CONN_LABELS.get((st.get("connection") or {}).get("mode", "wifi"), "Wi-Fi")),
            ("auto", "Iniciar com o console", "Sim" if st["autostart"] else "Não"),
            ("pin", "PIN de acesso", self.pairing.pin if self.pairing.enabled else "Desligado"),
            ("devices", "Aparelhos", self.devices_value()),
            ("theme", "Tema", self.theme_label()),
            ("update", "Atualização", self.update_value()),
            ("qr", "QR code e endereço", ""),
            ("melhorias", "Melhorias", self.mel_value()),
            ("diag", "Diagnóstico", ""),
            ("quit", "Sair", ""),
        ]

    # -- Amigos (friends.py): list with presence, add by code, nickname, calls ------------
    def init_friends(self):
        self.fr = None
        self.f_pres = {}           # friend id -> "online" / "off" / "away"
        self.f_text, self.f_edit, self.f_mode = "", 0, None   # editor: "nick" or "code"
        self.f_known = set()       # requests and calls already announced
        self.f_joined = set()      # friends' connections already announced ("entrou como P2")
        self.f_next_poll = 0.0
        self.f_next_presence = 0.0
        self.f_sig = None
        self.f_rm = ("", 0.0)      # Y twice removes a friend
        self.padmode = None        # FriendPad while this console is a friend's player 2
        self.f_link = None         # (game, friend index) while choosing who to call for a cable link
        self.f_mine = {}           # friend id -> this console's game matched to their cable-link call
        self.f_info = None         # a cable-link call whose game is not the same copy here (screen "flinkinfo")
        self.f_info_page = 0       # 0: what differs, 1: playing on the friend's picture
        self.f_match = {}          # call id -> "same" / "different" / "missing" (the friend's ROM here)
        self.f_server = None
        self.f_cloud = None        # cloud.Cloud when a friends hub is configured
        self.f_cloud_code = ""     # this console's code at the hub
        self.f_cloud_id = ""       # and its id there
        self.f_prev = None         # (friends, incoming) at the last poll: who accepted my request
        self.f_started = time.monotonic()
        self.f_tg = (False, False)  # (the hub has a Telegram bot, invitations go to my Telegram)
        self.tg_url = ""           # the link shown on the "tglink" screen
        self.f_cloud_next = 0.0
        self.f_cloud_busy = False
        self.q_code = ""           # quick-match code this console is showing (host)

    def friends_store(self):
        if self.fr is None:
            from ..friends import Friends
            from .. import config as config_mod
            if self.demo:
                import tempfile
                from pathlib import Path
                path = Path(tempfile.mkdtemp()) / "friends.json"
            else:
                path = config_mod.PROJECT_ROOT / "config" / "friends.json"
            try:
                self.fr = Friends(path)
            except OSError:
                return None
            if self.demo:
                with self.fr.edit() as d:
                    d["me"]["nick"], d["me"]["code"] = "Mariana", "K7PX4M"
                    now = int(time.time())
                    d["me"]["avatar"] = "preset:flor"
                    d["friends"] = {
                        "a1b2c3d4e5f60718": {"nick": "Lucas", "host": "100.64.0.2", "since": now - 86400 * 40,
                                             "avatar": "preset:foguete", "seen_at": now,
                                             "playing": {"name": "Street Fighter II", "system": "snes"}},
                        "0f1e2d3c4b5a6978": {"nick": "Bia", "host": "100.64.0.3", "since": now - 86400 * 95,
                                             "avatar": "preset:gato", "seen_at": now - 3600 * 5},
                        "5e5e5e5e5e5e5e5e": {"nick": "Teo", "host": "100.64.0.5", "since": now - 86400 * 12,
                                             "avatar": "", "seen_at": now - 120},
                        "7a7a7a7a7a7a7a7a": {"nick": "Duda", "host": "100.64.0.6", "since": now - 86400 * 3,
                                             "avatar": "preset:estrela", "seen_at": now - 86400 * 3}}
                    d["history"] = {"0f1e2d3c4b5a6978": [
                        {"game": "Contra III", "system": "snes", "t": now - 86400 * 30},
                        {"game": "Sonic 2", "system": "megadrive", "t": now - 86400 * 9},
                        {"game": "Mario Kart", "system": "snes", "t": now - 86400 * 2}]}
                    d["incoming"] = {"1122334455667788": {"nick": "Rafa", "host": "100.64.0.4", "t": time.time()}}
                self.f_pres = {"a1b2c3d4e5f60718": "online", "0f1e2d3c4b5a6978": "away",
                               "5e5e5e5e5e5e5e5e": "online", "7a7a7a7a7a7a7a7a": "away"}
        return self.fr

    def friend_items(self) -> list:
        from ..friends import PRESENCE_TEXT
        fr = self.friends_store()
        if not fr:
            return [("f_none", "Amigos indisponíveis", "")]
        d, me = fr.data, fr.me
        # news first, one row per kind: the one itself when alone, "N ..." opening a list when more
        rows = []
        calls, reqs = self.call_rows(), self.request_rows()
        if len(calls) == 1:
            rows.append(calls[0])
        elif calls:
            rows.append(("f_calls", f"{len(calls)} convites para jogar", "A ver"))
        if len(reqs) == 1:
            rows.append(reqs[0])
        elif reqs:
            rows.append(("f_reqs", f"{len(reqs)} pedidos de amizade", "A ver"))
        # then one row for every friend: the list (online first, pictures, games) opens from it
        n = len(d.get("friends", {}))
        on = self.online_friends_n()
        rows.append(("f_all", "Lista de amigos",
                     (f"{on} online" if on else "ninguém online") if n else "nenhum ainda"))
        # the quick-match code lives in Jogos ("Alguém do seu lado") and Início ("Digitar código")
        return rows + [("f_add", "Adicionar amigo", ""), ("f_me", f"Você: {me.get('nick', '')}", self.my_code() or "…")]

    def new_friend_code(self) -> None:
        """Another friend code; the old one stops working (requests already sent stay)."""
        if self.cloud():
            self.run_bg(lambda: (True, f"Código novo: {self._cloud_new_code()}. O anterior não vale mais."))
        else:
            self.notify(f"Código novo: {self.friends_store().regenerate_code()}. O anterior não vale mais.", OK)

    def my_code(self) -> str:
        """The friend code to give: the hub's when it is on, otherwise this console's own."""
        fr = self.friends_store()
        return self.f_cloud_code if self.cloud() else (fr.me.get("code", "") if fr else "")

    def call_rows(self) -> list:
        """[(key, label, value)]: friends calling to play."""
        from ..friends import LINK_TEXT
        fr = self.friends_store()
        rows = []
        for fid, cl in (fr.data.get("calls", {}) if fr else {}).items():
            if cl.get("link"):
                game = (cl.get("game") or {}).get("name") or "um jogo"
                rows.append(("call:" + fid, f"{cl.get('nick', 'Amigo')}: {game} pela rede",
                             LINK_TEXT.get(self.f_match.get(fid), "conferindo…")))
            else:
                game = (cl.get("game") or {}).get("name")
                who = cl.get("nick", "Amigo") + (f" (amigo de {cl['via']})" if cl.get("via") else "")
                rows.append(("call:" + fid, f"{who} quer jogar" + (f" {game}" if game else ""), "A entrar"))
        return rows

    def request_rows(self) -> list:
        """[(key, label, value)]: friend requests waiting for my A."""
        fr = self.friends_store()
        inc = fr.data.get("incoming", {}) if fr else {}
        return [("inc:" + fid, f"{rq.get('nick', 'Amigo')} quer ser seu amigo", "A aceitar")
                for fid, rq in sorted(inc.items(), key=lambda kv: kv[1].get("t", 0))]

    def friend_rows(self) -> list:
        """[(key, nick, status)]: every friend, online first, then by nickname."""
        from ..friends import PRESENCE_TEXT
        fr = self.friends_store()
        items = (fr.data.get("friends", {}) if fr else {}).items()
        items = sorted(items, key=lambda kv: (self.f_pres.get(kv[0]) != "online", kv[1].get("nick", "").lower()))
        return [("friend:" + fid, f.get("nick", "Amigo"), self._friend_status(fid, f, PRESENCE_TEXT))
                for fid, f in items]

    # -- a list behind a row of the tab: calls, requests or every friend ----------------------
    FLIST_TITLES = {"calls": "Convites para jogar", "reqs": "Pedidos de amizade", "friends": "Seus amigos"}
    FLIST_EMPTY = {"calls": "Nenhum convite agora.", "reqs": "Nenhum pedido agora.", "friends": "Nenhum amigo ainda."}

    def flist_rows(self) -> list:
        return {"calls": self.call_rows, "reqs": self.request_rows, "friends": self.friend_rows}[self.fl_kind]()

    def open_flist(self, kind: str) -> None:
        self.screen, self.fl_kind, self.fl_sel = "flist", kind, 0

    def _act_flist(self, action: str) -> bool:
        rows = self.flist_rows()
        n = len(rows)
        if action == "back":
            self.screen = "main"
        elif action in ("up", "down") and n:
            self.fl_sel = (self.fl_sel + (1 if action == "down" else -1)) % n
        elif action in ("ok", "y") and n:
            key = rows[self.fl_sel % n][0]
            self.screen = "main"
            self._act_friends(key, action)
            if self.screen == "main":   # still here: back to the list while it has something
                self.screen = "flist" if (len(self.flist_rows()) or self.fl_kind == "friends") else "main"
        return True

    def _draw_flist(self, c: Canvas, P: dict) -> None:
        c.fill(P["BG"])
        rows = self.flist_rows()
        c.text(20, 14, self.FLIST_TITLES[self.fl_kind], 20, P["TEXT"], P["BG"])
        if rows:
            c.text(620, 18, str(len(rows)), 16, P["MUTED"], P["BG"], align="right")
        else:
            c.text(320, 200, self.FLIST_EMPTY[self.fl_kind], 16, P["MUTED"], P["BG"], align="center")
        sel = self.fl_sel % max(1, len(rows))
        top = max(0, min(sel - 3, len(rows) - 7))
        for i in range(top, min(len(rows), top + 7)):
            key, label, value = rows[i]
            y = 56 + (i - top) * 52
            on = i == sel
            bg = mix(P["PANEL"], gamemenu.PINK, 0.18) if on else P["PANEL"]
            c.round_rect(20, y, 600, 46, gamemenu.PINK if on else P["LINE"], 14)
            c.round_rect(22 if on else 21, y + (2 if on else 1), 596 if on else 598, 42 if on else 44, bg, 12)
            btn, _, rest = value.partition(" ")
            if btn in ("A", "B", "X", "Y") and rest:
                vw = c.text(604, y + 14, rest, 14, P["ACCENT"], bg, align="right")
                draw_button(c, 604 - vw - 6 - 12, y + 23, btn, bg, 24)
            else:
                col = OK if value == "online" else P["MUTED"]
                c.text(604, y + 14, value, 14, col, bg, align="right", max_w=230)
            c.text(36, y + 12, label, 16, P["TEXT"], bg, max_w=330)
        hint = {"calls": "Cima/Baixo Escolher   A Entrar   Y Recusar   B Voltar",
                "reqs": "Cima/Baixo Escolher   A Aceitar   Y Recusar   B Voltar",
                "friends": "Cima/Baixo Escolher   A Chamar para jogar   Y Tirar   B Voltar"}[self.fl_kind]
        gamemenu.footer(c, P, draw_hint, hint if rows else "B Voltar")

    # -- "Lista de amigos": online first, pictures, what they play; Y searches -------------------
    def _faces_ready(self) -> None:
        self.dirty = True

    def _fetch_face(self, fid: str, h: str):
        """A friend's own picture: from its console (same network or Tailscale) or the hub."""
        import base64
        fr = self.friends_store()
        f = (fr.data["friends"].get(fid) if fr else None) or {}
        if f.get("host"):
            st, r = friends_post(f["host"], "/friends/avatar", {"id": fr.me["id"]})
            if st == 200 and r.get("png"):
                return base64.b64decode(r["png"])
        cl = self.cloud()
        if f.get("cloud") and cl:
            return cl.avatar_get(fid, h)
        return None

    def fall_list(self) -> list:
        """[(fid, friend)] online first (playing first among them), then by nickname; filtered."""
        fr = self.friends_store()
        items = list((fr.data.get("friends", {}) if fr else {}).items())
        q = self.fa_query.strip().lower()
        if q:
            items = [kv for kv in items if q in kv[1].get("nick", "").lower()]

        def order(kv):
            fid, f = kv
            on = self.f_pres.get(fid) == "online"
            return (not on, not (on and f.get("playing")), f.get("nick", "").lower())
        return sorted(items, key=order)

    def open_fall(self) -> None:
        self.screen, self.fa_sel, self.fa_query, self.fa_edit = "fall", 0, "", None
        self.f_next_poll = 0.0   # fresh presence now

    def _act_fall(self, action: str) -> bool:
        if self.fa_edit is not None:   # the search line
            n = len(ED_CHARS)
            if action in ("left", "right"):
                self.fa_edit = (self.fa_edit + (1 if action == "right" else -1)) % n
            elif action == "ok":
                ch = ED_CHARS[self.fa_edit]
                if ch == "pronto":
                    self.fa_edit = None
                elif len(self.fa_query) < 16:
                    self.fa_query += ch.lower()
                    self.fa_sel = 0
            elif action == "y":
                self.fa_query, self.fa_sel = self.fa_query[:-1], 0
            elif action == "back":
                self.fa_query, self.fa_edit, self.fa_sel = "", None, 0
            elif action in ("up", "down"):
                self.fa_edit = None
                return self._act_fall(action)
            return True
        rows = self.fall_list()
        n = len(rows)
        if action == "back":
            if self.fa_query:
                self.fa_query, self.fa_sel = "", 0
            else:
                self.screen = "main"
        elif action in ("up", "down") and n:
            self.fa_sel = (self.fa_sel + (1 if action == "down" else -1)) % n
        elif action == "y":
            self.fa_edit = 0
        elif action == "ok" and n:
            self.fp_fid = rows[self.fa_sel % n][0]
            self.screen = "fprof"
        elif action == "ok":
            self.open_near()
        return True

    def friend_line(self, fid: str, f: dict) -> tuple:
        """(text, colour kind) under a friend's name: playing / online / last seen."""
        pres = self.f_pres.get(fid)
        p = f.get("playing")
        if pres == "online" and p and p.get("name"):
            sys_ = self.system_short(p.get("system", ""))
            return "jogando " + p["name"] + (f" ({sys_})" if sys_ else ""), "play"
        if pres == "online":
            return "online agora", "on"
        seen = f.get("seen_at")
        if pres == "off":
            return "ScreenBridge desligado" + (f" · visto {ago(seen)}" if seen else ""), "off"
        return (f"visto {ago(seen)}" if seen else "offline"), "off"

    def _draw_fall(self, c: Canvas, P: dict) -> None:
        c.fill(P["BG"])
        rows = self.fall_list()
        fr = self.friends_store()
        total = len(fr.data.get("friends", {})) if fr else 0
        on = self.online_friends_n()
        c.text(20, 14, "Seus amigos", 20, P["TEXT"], P["BG"])
        c.text(620, 18, f"{on} online · {total} {'amigo' if total == 1 else 'amigos'}", 16, P["MUTED"], P["BG"],
               align="right")
        # the search bar
        c.round_rect(20, 50, 600, 34, P["LINE"], 17)
        c.round_rect(21, 51, 598, 32, P["PANEL"], 16)
        if self.fa_query or self.fa_edit is not None:
            c.text(40, 58, "Buscar: " + (self.fa_query or "") + ("_" if self.fa_edit is not None else ""), 16,
                   P["ACCENT"], P["PANEL"], max_w=440)
        else:
            c.text(40, 58, "Buscar amigo", 16, P["MUTED"], P["PANEL"])
        draw_button(c, 588, 67, "Y", P["PANEL"], 24)
        if not rows:
            msg = (f"Nenhum amigo com \"{self.fa_query}\"." if self.fa_query else
                   "Nenhum amigo ainda. A abre Adicionar amigo.")
            c.text(320, 220, msg, 16, P["MUTED"], P["BG"], align="center", max_w=560)
        sel = self.fa_sel % max(1, len(rows))
        shown = 5
        top = max(0, min(sel - 2, len(rows) - shown))
        for i in range(top, min(len(rows), top + shown)):
            fid, f = rows[i]
            y = 96 + (i - top) * 64
            on_ = i == sel
            bg = mix(P["PANEL"], gamemenu.PINK, 0.18) if on_ else P["PANEL"]
            c.round_rect(20, y, 600, 58, gamemenu.PINK if on_ else P["LINE"], 14)
            c.round_rect(22 if on_ else 21, y + (2 if on_ else 1), 596 if on_ else 598, 54 if on_ else 56, bg, 12)
            self.faces.draw(c, 54, y + 29, f.get("avatar", ""), f.get("nick", "?"), 42, bg, text_mid, fid=fid)
            online = self.f_pres.get(fid) == "online"
            if online:   # a green dot on the picture
                c.round_rect(68, y + 38, 14, 14, bg, 7)
                c.round_rect(70, y + 40, 10, 10, OK, 5)
            c.text(88, y + 8, f.get("nick", "Amigo"), 16, P["TEXT"], bg, max_w=500)
            line, kind = self.friend_line(fid, f)
            col = {"play": P["ACCENT"], "on": OK}.get(kind, P["MUTED"])
            c.text(88, y + 32, line, 14, col, bg, max_w=500)
        if len(rows) > shown:
            c.text(620, 418, f"{sel + 1}/{len(rows)}", 14, P["MUTED"], P["BG"], align="right")
        if self.fa_edit is not None:
            self._draw_letters(c, 380, self.fa_edit)
            gamemenu.footer(c, P, draw_hint, "Esq/Dir Letra   A Pôr   Y Apagar   B Limpar")
        else:
            gamemenu.footer(c, P, draw_hint, "Cima/Baixo Escolher   A Ver perfil   Y Buscar   B Voltar" if rows
                            else "A Adicionar amigo   Y Buscar   B Voltar")

    # -- a friend's profile -------------------------------------------------------------------
    def _act_fprof(self, action: str) -> bool:
        fr = self.friends_store()
        fid = self.fp_fid
        if not fr or fid not in fr.data.get("friends", {}):
            self.screen = "fall"
            return True
        if action == "back":
            self.screen = "fall"
        elif action in ("ok", "y"):
            self.screen = "main"
            self._act_friends("friend:" + fid, action)
            if self.screen == "main":
                gone = fid not in self.friends_store().data.get("friends", {})
                self.screen = "fall" if gone else "fprof"
        return True

    def _draw_fprof(self, c: Canvas, P: dict) -> None:
        c.fill(P["BG"])
        fr = self.friends_store()
        fid = self.fp_fid
        f = (fr.data.get("friends", {}).get(fid) if fr else None) or {}
        self.faces.draw(c, 112, 140, f.get("avatar", ""), f.get("nick", "?"), 150, P["BG"], text_mid,
                        ring=OK if self.f_pres.get(fid) == "online" else None, fid=fid)
        x = 214
        c.text(x, 70, f.get("nick", "Amigo"), 30, P["TEXT"], P["BG"], max_w=400)
        line, kind = self.friend_line(fid, f)
        if kind == "off":   # the when goes on the line below
            line = "ScreenBridge desligado" if self.f_pres.get(fid) == "off" else "offline"
        col = {"play": P["ACCENT"], "on": OK}.get(kind, P["MUTED"])
        c.text(x, 114, line[0].upper() + line[1:], 16, col, P["BG"], max_w=400)
        seen = f.get("seen_at")
        if kind != "off" or not seen:
            c.text(x, 144, "Última conexão: " + ("agora" if kind != "off" else "ainda não vista"), 16,
                   P["MUTED"], P["BG"], max_w=400)
        else:
            c.text(x, 144, "Última conexão: " + day_time(seen), 16, P["MUTED"], P["BG"], max_w=400)
        since = f.get("since")
        c.text(x, 174, ("Amigos desde " + day(since)) if since else "Amigos", 16, P["MUTED"], P["BG"], max_w=400)
        # games together
        hist = list(reversed((fr.data.get("history", {}) if fr else {}).get(fid, [])))
        c.text(20, 238, "Jogaram juntos", 20, P["TEXT"], P["BG"])
        if hist:
            c.text(620, 242, f"{len(hist)} {'vez' if len(hist) == 1 else 'vezes'}", 16, P["MUTED"], P["BG"],
                   align="right")
            for i, h in enumerate(hist[:4]):
                y = 272 + i * 40
                c.round_rect(20, y, 600, 34, P["PANEL"], 10)
                sys_ = self.system_short(h.get("system", ""))
                c.text(36, y + 8, h.get("game", "Jogo") + (f" · {sys_}" if sys_ else ""), 16, P["TEXT"],
                       P["PANEL"], max_w=420)
                c.text(604, y + 9, day(h.get("t", 0)), 14, P["MUTED"], P["PANEL"], align="right")
        else:
            c.text(20, 276, "Ainda não jogaram juntos. A chama para jogar.", 16, P["MUTED"], P["BG"])
        gamemenu.footer(c, P, draw_hint, "A Chamar para jogar   Y Tirar da lista   B Voltar")

    # -- "Meu perfil": my picture big, as friends see me, and my last games with friends -------
    def recent_together(self, n: int = 4) -> list:
        """[(game, system, [nicks], t)] newest first: the same game started together (within a
        minute) with several friends is one line ("com Lucas e Teo")."""
        fr = self.friends_store()
        if not fr:
            return []
        friends = fr.data.get("friends", {})
        items = []
        for fid, hist in (fr.data.get("history", {}) or {}).items():
            nick = (friends.get(fid) or {}).get("nick")
            if not nick:
                continue
            for h in hist:
                items.append((int(h.get("t", 0)), h.get("game", "Jogo"), h.get("system", ""), nick))
        out = []
        for t, game, system, nick in sorted(items, reverse=True):
            last = out[-1] if out else None
            if last and last[0] == game and last[1] == system and abs(last[3] - t) <= 60:
                if nick not in last[2]:
                    last[2].append(nick)
                continue
            if len(out) == n:
                break
            out.append([game, system, [nick], t])
        return [tuple(x) for x in out]

    def _act_fme(self, action: str) -> bool:
        if action == "back":
            self.screen = "main"
        elif action == "ok":
            self.screen, self.o_sel = "fopts", 0
        return True

    def _draw_fme(self, c: Canvas, P: dict) -> None:
        c.fill(P["BG"])
        fr = self.friends_store()
        me = fr.me if fr else {}
        rows = self.recent_together(4)
        # the block (picture + list) centred in the space above the footer, which stays put
        av, head_gap, title_h, row_h = 170, 22, 34, 40
        block = av + head_gap + title_h + 4 * row_h - 6       # room for 4 games, so it never jumps
        top = max(12, (432 - block) // 2)
        cy = top + av // 2
        n = len(fr.data.get("friends", {})) if fr else 0
        on = self.online_friends_n()
        lines = [(me.get("nick", ""), 30, P["TEXT"], 42), ("Online agora", 16, OK, 30),
                 ("Código de amigo: " + (self.my_code() or "…"), 16, P["MUTED"], 30),
                 (f"{n} {'amigo' if n == 1 else 'amigos'} · {on} online agora", 16, P["MUTED"], 30),
                 ("É assim que seus amigos te veem.", 14, P["ACCENT"], 22)]
        # picture and info as one group, centred across the screen
        gap = 30
        tw = min(600 - av - gap, max(font(fs).width(t) for t, fs, _c, _h in lines))
        x0 = (W - (av + gap + tw)) // 2
        self.faces.draw(c, x0 + av // 2, cy, str(me.get("avatar") or ""), me.get("nick", "?"), av, P["BG"], text_mid, ring=OK)
        y = cy - sum(h for *_x, h in lines) // 2 - 4
        for t, fs, col, h in lines:
            c.text(x0 + av + gap, y, t, fs, col, P["BG"], max_w=tw)
            y += h
        y = top + av + head_gap
        c.text(20, y, "Últimos jogos com amigos", 20, P["TEXT"], P["BG"])
        y += title_h
        if not rows:
            c.text(20, y + 6, "Ainda nenhum. Os jogos com amigos aparecem aqui.", 16, P["MUTED"], P["BG"])
        for i, (game, system, nicks, t) in enumerate(rows):
            yy = y + i * row_h
            c.round_rect(20, yy, 600, 34, P["PANEL"], 10)
            sys_ = self.system_short(system)
            w = c.text(36, yy + 8, game + (f" · {sys_}" if sys_ else ""), 16, P["TEXT"], P["PANEL"], max_w=300)
            who = "com " + (" e ".join(nicks) if len(nicks) <= 2 else ", ".join(nicks[:-1]) + " e " + nicks[-1])
            c.text(36 + w + 12, yy + 9, who, 14, P["ACCENT"], P["PANEL"], max_w=max(40, 470 - w - 12 - 36))
            c.text(604, yy + 9, day(t), 14, P["MUTED"], P["PANEL"], align="right")
        gamemenu.footer(c, P, draw_hint, "A Ajustes (foto, apelido, avisos)   B Voltar")

    # -- "Minha foto": a ready-made one, or my own from the phone/PC page or Telegram ---------
    def pic_cells(self) -> list:
        """Minha foto: my last own photos, the ready-made ones, then none (the initial)."""
        fr = self.friends_store()
        mine = fr.my_photos() if fr is not None and not self.demo else []
        return mine + ["preset:" + nm for nm in faces_mod.presets()] + [""]

    def open_fpic(self) -> None:
        cells = self.pic_cells()
        cur = str(self.friends_store().me.get("avatar") or "")
        self.pic_sel = cells.index(cur) if cur in cells else 0
        self.screen = "fpic"

    def _act_fpic(self, action: str) -> bool:
        cells = self.pic_cells()
        n = len(cells)
        cols = 6
        if action == "back":
            self.screen = "fopts"
        elif action == "left":
            self.pic_sel = (self.pic_sel - 1) % n
        elif action == "right":
            self.pic_sel = (self.pic_sel + 1) % n
        elif action in ("up", "down"):
            self.pic_sel = (self.pic_sel + (cols if action == "down" else -cols)) % n
        elif action == "ok":
            ref = cells[self.pic_sel % n]
            if ref.startswith("img:"):
                if not self.friends_store().use_photo(ref):
                    self.notify("Essa foto não está mais aqui", BAD)
                    return True
                self.f_cloud_next = 0.0
                self.faces.cache.clear()
            else:
                self.set_my_avatar(ref)
            self.notify("Foto escolhida" if ref else "Sem foto: aparece a sua inicial", OK)
            self.screen = "fopts"
        elif action == "x":
            ref = cells[self.pic_sel % n]
            if not ref.startswith("img:"):
                self.notify("As fotos prontas não podem ser apagadas", BAD)
                return True
            was_on = self.friends_store().drop_photo(ref)
            self.f_cloud_next = 0.0
            self.faces.cache.clear()
            self.pic_sel = min(self.pic_sel, len(self.pic_cells()) - 1)
            self.notify("Foto apagada" + (": agora aparece a sua inicial" if was_on else ""), OK)
        return True

    def set_my_avatar(self, ref: str) -> None:
        fr = self.friends_store()
        with fr.edit() as d:
            d["me"]["avatar"], d["me"]["avatar_dirty"] = ref, True   # the hub hears it next sync
        self.f_cloud_next = 0.0

    def _sync_avatar(self, cl, hub_me: dict) -> None:
        """My picture, one place of truth: a change made here goes up; one made elsewhere (the
        Telegram bot) comes down. The hub's time decides, never this console's clock."""
        fr = self.friends_store()
        me = fr.me
        ref = str(me.get("avatar") or "")
        if me.get("avatar_dirty"):
            png = fr.own_picture() if ref.startswith("img:") else None
            r = cl.set_avatar(ref, png)
            with fr.edit() as d:
                d["me"]["avatar_dirty"], d["me"]["avatar_hub_t"] = False, int(r.get("t") or 0)
            return
        hub_ref, hub_t = str(hub_me.get("avatar") or ""), int(hub_me.get("avatar_t") or 0)
        if hub_t <= int(me.get("avatar_hub_t") or 0) or hub_ref == ref:
            if hub_t > int(me.get("avatar_hub_t") or 0):
                with fr.edit() as d:
                    d["me"]["avatar_hub_t"] = hub_t
            return
        if hub_ref.startswith("img:"):
            data = cl.avatar_get(hub_me.get("id", ""), hub_ref[4:])
            if not data or faces_mod.save_own(data) != hub_ref:
                return
        with fr.edit() as d:
            d["me"]["avatar"], d["me"]["avatar_hub_t"] = faces_mod.clean_ref(hub_ref) or hub_ref, hub_t
        self.faces.cache.clear()
        self.notify("Sua foto de perfil mudou", OK)

    def _draw_fpic(self, c: Canvas, P: dict) -> None:
        c.fill(P["BG"])
        c.text(20, 14, "Minha foto", 20, P["TEXT"], P["BG"])
        fr = self.friends_store()
        nick = fr.me.get("nick", "?")
        cells = self.pic_cells()
        cur = str(fr.me.get("avatar") or "")
        for i, ref in enumerate(cells):
            col, row = i % 6, i // 6
            cx, cy = 70 + col * 100, 86 + row * 80
            on = i == self.pic_sel % len(cells)
            if on:
                c.round_rect(cx - 38, cy - 38, 76, 76, gamemenu.PINK, 20)
                c.round_rect(cx - 35, cy - 35, 70, 70, P["BG"], 18)
            self.faces.draw(c, cx, cy, ref, nick, 60, P["BG"], text_mid)
            if ref and ref == cur:   # the one in use: a small pink dot
                c.round_rect(cx + 18, cy - 34, 14, 14, gamemenu.PINK, 7)
        mine = sum(1 for r in cells if r.startswith("img:"))
        y = 86 + ((len(cells) - 1) // 6) * 80 + 46
        if y + 94 <= 420:
            c.round_rect(20, y, 600, 94, P["PANEL"], 14)
            c.text(36, y + 10, f"Suas fotos: {mine} de 5" if mine else "Foto sua", 16, P["TEXT"], P["PANEL"])
            lines = ["Mande pela página do ScreenBridge (Console > Minha foto) ou pelo bot do Telegram.",
                     "Ficam as últimas 5; a mais antiga sai quando chega outra."]
            for k, t in enumerate(lines):
                c.text(36, y + 38 + k * 24, t, 14, P["MUTED"], P["PANEL"], max_w=570)
        sel = cells[self.pic_sel % len(cells)]
        gamemenu.footer(c, P, draw_hint, "Direcionais Escolher   A Usar esta   "
                        + ("X Apagar   " if sel.startswith("img:") else "") + "B Voltar")

    # -- friends through the hub (cloud.py): when [friends] hub_url is set ----------------------
    @staticmethod
    def system_short(system: str) -> str:
        return {"megadrive": "Mega Drive", "snes": "SNES", "nes": "NES", "n64": "N64", "psx": "PS1", "gba": "GBA",
                "gb": "GB", "gbc": "GBC", "nds": "DS", "psp": "PSP", "dreamcast": "Dreamcast", "arcade": "Arcade",
                "mame": "Arcade", "fbneo": "Arcade", "mastersystem": "Master System", "pcengine": "PC Engine",
                "segacd": "Sega CD", "saturn": "Saturn"}.get(system, system.upper()[:10])

    def _friend_status(self, fid: str, f: dict, texts: dict) -> str:
        p = f.get("playing")
        if p and self.f_pres.get(fid) == "online" and p.get("name"):
            sys_ = self.system_short(p.get("system", ""))
            name = p["name"] if len(p["name"]) <= 18 else p["name"][:17].rstrip() + "…"  # the system stays visible
            return f"jogando {name}" + (f" ({sys_})" if sys_ else "")
        return texts.get(self.f_pres.get(fid), "…")

    def fopts_rows(self) -> list:
        fr = self.friends_store()
        pic = str(fr.me.get("avatar") or "")
        rows = [("f_pic", "Minha foto", "própria" if pic.startswith("img:") else "escolhida" if pic else "inicial",
                 "Escolha uma pronta aqui, ou mande a sua pelo celular, PC ou Telegram."),
                ("f_nick", "Meu apelido", fr.me.get("nick", ""), "Como você aparece para os amigos."),
                ("f_code", "Meu código de amigo", self.my_code() or "…",
                 "Quem tem este código pode te pedir amizade. A gera outro."),
                ("f_show", "Mostrar o que estou jogando", "Sim" if fr.me.get("show_game") else "Não",
                 "Seus amigos veem o nome e o console do jogo aberto.")]
        ig = self.ingame_state()
        if ig.get("on") or ig.get("supported"):
            rows.append(("f_ingame", "Convites dentro do jogo", "Sim" if ig.get("on") else "Não",
                         "Uma linha no jogo do RetroArch quando um amigo chama."))
        if self.f_tg[0]:
            rows.append(("f_tg", "Avisos no Telegram", "Ligados" if self.f_tg[1] else "Desligados",
                         "Convites e pedidos de amizade no seu Telegram."))
        return rows

    def ingame_state(self) -> dict:
        from .. import ingame
        if self.demo:
            return {}
        if self._ig_supported is None:
            self._ig_supported = ingame.supported()
        return dict(ingame.load(), supported=self._ig_supported)

    def _toggle_ingame(self, on: bool) -> None:
        from .. import ingame
        if self.demo:
            return
        self.run_bg(lambda: ingame.enable() if on else ingame.disable())

    def _draw_fopts(self, c: Canvas) -> None:
        c.text(24, 62, "Você e seus avisos", 20, TEXT, BG)
        y = 98
        rows = self.fopts_rows()
        step = min(66, 340 // max(1, len(rows)))
        rh = step - 6
        for i, (k, label, val, note) in enumerate(rows):
            sel = i == self.o_sel
            bg = PANEL if sel else BG
            c.round_rect(16, y, W - 32, rh, bg, 10)
            if sel:
                c.round_rect(16, y, 5, rh, ACCENT, 2)
            c.text(34, y + 6, label, 16, TEXT, bg, max_w=W - 200)
            c.text(34, y + rh - 22, note, 14, MUTED, bg, max_w=W - 100)
            if k == "f_pic":   # the picture itself
                me = self.friends_store().me
                self.faces.draw(c, W - 56, y + rh // 2, str(me.get("avatar") or ""), me.get("nick", "?"),
                                rh - 10, bg, text_mid)
            else:
                c.text(W - 34, y + 6, val, 16, ACCENT, bg, align="right")
            y += step

    def set_show_game(self, on: bool) -> None:
        fr = self.friends_store()
        with fr.edit() as d:
            d["me"]["show_game"] = bool(on)
        self.f_sig = None
        self.dirty = True

    def cloud(self):
        if self.demo:
            return None
        if self.f_cloud is None:
            from .. import config as config_mod
            from ..cloud import Cloud
            fr = self.friends_store()
            try:
                config_mod.migrate_hub()   # an install from before 0.2.41: the default hub
            except Exception as e:  # noqa: BLE001 - the menu works without it
                print(f"friends hub setup: {e}", file=sys.stderr)
            url = config_mod.hub_url(config_mod.load())
            # Not registered there yet (a new console, or one that only had Tailscale): the first
            # cloud_sync registers it with its nickname and, when the hub has it free, its own code.
            self.f_cloud = Cloud(url, config_mod.PROJECT_ROOT / "config" / "cloud.json",
                                 nick=(fr.me.get("nick") if fr else "") or "Console",
                                 code=(fr.me.get("code") if fr else "") or "") if url else False
        return self.f_cloud or None

    def cloud_sync(self) -> None:
        """Every 15 s (5 s on the Amigos tab): presence, friends, requests and calls from the hub,
        kept in friends.json next to the Tailscale ones (marked "cloud")."""
        cl = self.cloud()
        now = time.monotonic()
        if not cl or self.f_cloud_busy or now < self.f_cloud_next:
            return
        self.f_cloud_busy, self.f_cloud_next = True, now + (5.0 if self.on_friends_tab() else 15.0)

        def work():
            try:
                st = cl.heartbeat("")
                self.f_cloud_code = (st.get("me") or {}).get("code", "")
                self.f_cloud_id = (st.get("me") or {}).get("id", "")
                try:
                    self._sync_avatar(cl, st.get("me") or {})
                except Exception as e:  # noqa: BLE001 - next time
                    print(f"friends hub avatar: {e}", file=sys.stderr)
                tg = (bool(st.get("tg_bot")), bool(st.get("tg")))
                if tg[1] and not self.f_tg[1] and self.screen == "tglink":
                    self.screen = "main"
                    self.notify("Pronto: convites e pedidos vão chegar no seu Telegram", OK)
                self.f_tg = tg
                fr = self.friends_store()
                with fr.edit() as d:
                    ids = {f["id"] for f in st.get("friends", [])}
                    for fid in [k for k, v in d["friends"].items() if v.get("cloud") and k not in ids]:
                        del d["friends"][fid]
                    for f in st.get("friends", []):
                        old = d["friends"].get(f["id"]) or {"host": "", "since": int(time.time())}
                        d["friends"][f["id"]] = dict(old, nick=f["nick"], cloud=True,
                                                     playing=f.get("game") if isinstance(f.get("game"), dict) else None)
                        nf = d["friends"][f["id"]]
                        if "avatar" in f:
                            nf["avatar"] = faces_mod.clean_ref(f.get("avatar"))
                        if f.get("seen"):
                            nf["seen_at"] = max(int(f["seen"]), int(nf.get("seen_at") or 0))
                        if f.get("since") and (not nf.get("since") or f["since"] < nf["since"]):
                            nf["since"] = int(f["since"])
                        self.f_pres[f["id"]] = "online" if f.get("online") else "away"
                    was = d["incoming"]
                    d["incoming"] = {k: v for k, v in was.items() if not v.get("cloud")}
                    for r in st.get("incoming", []):
                        t = (was.get(r["id"]) or {}).get("t") or time.time()   # first seen, kept
                        d["incoming"][r["id"]] = {"nick": r["nick"], "host": "", "t": t, "cloud": True}
                    d["calls"] = {k: v for k, v in d["calls"].items() if not v.get("cloud")}
                    for c in st.get("calls", []):
                        if c["invite"] in DECLINED:
                            continue   # said no; the hub hears it in a moment
                        d["calls"][c["from"]] = {"nick": c["nick"], "t": c.get("t") or time.time(), "cloud": True,
                                                 "invite": c["invite"], "link": bool(c.get("link")),
                                                 "game": c.get("game") or {}, "key": "", "port": 0,
                                                 "via": str(c.get("via") or "")[:24]}
                self.f_sig = None
                self.f_next_poll = 0.0
                if fr.me.get("show_game") is None and self.screen == "main" and self.on_friends_tab():
                    self.screen = "showask"  # asked once, the first time friends work through the hub
                    self.dirty = True
            except Exception as e:  # noqa: BLE001 - offline: try again later
                print(f"friends hub: {e}", file=sys.stderr)
            finally:
                self.f_cloud_busy = False
        threading.Thread(target=work, daemon=True).start()

    def _cloud_call(self, fid: str, f: dict):
        """A on a hub friend: invite, and when they accept, their buttons come through the hub
        into this console's own server as player 2."""
        cl = self.cloud()
        fr = self.friends_store()
        if not self.st.get("running"):
            ok, msg = self.ctl.start()
            if not ok:
                return False, msg
        inv = cl.invite(fid)["invite"]
        key = fr.make_key(fid)
        def check():
            st = cl.invite_status(inv)
            ans = st.get("answer")
            return st.get("session") or ("no" if ans and ans != "yes" else None)
        threading.Thread(target=self._host_session, args=(check, key, f.get("nick", "Amigo"), 120.0),
                         daemon=True).start()
        return True, f"Chamando {f.get('nick', 'Amigo')}… quando entrar, abra o jogo neste console"

    def _host_session(self, check, key: str, nick: str, limit: float) -> None:
        """Wait for the other console, then relay its buttons to 127.0.0.1 (its play key)."""
        cl = self.cloud()
        try:
            session = cl.wait(check, every=2.0, limit=limit)
            if not session or session == "no":
                self.notify(f"{nick} não entrou" if session == "no" else f"{nick} não respondeu a tempo", MUTED)
                return
            spawn_hub_relay(session, key, self.st.get("port") or 8090).wait()
        except Exception as e:  # noqa: BLE001
            self.notify(f"A conexão com {nick} falhou: {e}", BAD)
        finally:
            if self.q_code:
                self.q_code = ""
                self.dirty = True

    def _quick_host(self):
        cl = self.cloud()
        fr = self.friends_store()
        if not self.st.get("running"):
            ok, msg = self.ctl.start()
            if not ok:
                return False, msg
        m = cl.match_new()
        code = self.q_code = m["code"]
        holder = {}

        def check():
            st = cl.match_status(code)
            if st.get("joined"):
                holder["nick"] = st.get("nick") or "Convidado"
                return st["session"]
            if st.get("expired") or self.q_code != code:
                return "no"
            return None

        def run():
            key_box = {}

            def check_and_key():
                r = check()
                if r and r != "no":
                    key_box["key"] = fr.make_key("match:" + code, guest_nick=holder["nick"])
                    self.notify(f"{holder['nick']} entrou pela partida rápida como P2. Abra o jogo.", OK)
                return r
            try:
                session = cl.wait(check_and_key, every=2.0, limit=600.0)
                if not session or session == "no":
                    return
                spawn_hub_relay(session, key_box["key"], self.st.get("port") or 8090).wait()
            except Exception as e:  # noqa: BLE001
                self.notify(f"Partida rápida: {e}", BAD)
            finally:
                if self.q_code == code:
                    self.q_code = ""
                self.dirty = True
        threading.Thread(target=run, daemon=True).start()
        return True, f"Código da partida: {code}. Quem digitar entra como P2 (vale 10 min, uma vez)"

    def _pad_through_hub(self, nick: str, session: str) -> None:
        from .friend_pad import FriendPad
        cl = self.cloud()
        self.padmode = FriendPad(nick, "", 0, "", connect=lambda h, p, path: cl.socket(session))
        self.padmode.start()
        self.pad_state = None
        self.screen = "padmode"
        self.dirty = True

    def _quick_join(self, code: str):
        j = self.cloud().match_join(code)
        self._pad_through_hub(j.get("nick") or "Console", j["session"])
        return True, f"Entrando no jogo de {j.get('nick') or 'Console'}…"

    def on_friends_tab(self) -> bool:
        return self.screen == "main" and TABS[self.tab % len(TABS)][0] == "Amigos"

    def _act_friends(self, key: str, action: str) -> None:
        fr = self.friends_store()
        if not fr or self.demo and action == "ok" and key.startswith(("friend:", "call:")):
            if self.demo:
                self.notify("Demonstração: sem outro console", MUTED)
            return
        me = fr.me
        cl = self.cloud()
        cloud_friend = key.split(":", 1)[-1] in fr.data["friends"] and \
            fr.data["friends"][key.split(":", 1)[-1]].get("cloud")
        if key == "f_me" and action == "ok":  # my profile, as friends see it; A there: the settings
            self.screen = "fme"
            return
        if key == "f_me" and action == "y":
            self.new_friend_code()
            return
        if key == "q" and action == "ok":
            self.run_bg(self._quick_host)
            return
        if key == "f_tg" and action == "ok" and cl:
            if self.f_tg[1]:
                def off():
                    cl.tg_off()
                    self.f_tg = (self.f_tg[0], False)
                    return True, "Avisos do Telegram desligados"
                self.run_bg(off)
                return

            def link():
                self.tg_url = cl.tg_link()
                self.screen = "tglink"
                return True, ""
            self.run_bg(link)
            return
        if key == "q" and action == "y":
            self._open_fedit("match", "")
            return
        if cl and key.startswith("inc:") and (fr.data["incoming"].get(key[4:]) or {}).get("cloud"):
            fid, yes = key[4:], action == "ok"

            def answer():
                cl.answer(fid, yes)
                req = fr.accept_incoming(fid) if yes else fr.refuse_incoming(fid)
                if yes and req:
                    with fr.edit() as d:
                        if fid in d["friends"]:
                            d["friends"][fid]["cloud"] = True
                self.f_cloud_next = 0.0
                return True, (f"{(req or {}).get('nick', 'Amigo')} agora é seu amigo" if yes else "Pedido recusado")
            if action in ("ok", "y"):
                self.run_bg(answer)
            return
        if cl and key.startswith("call:") and (fr.data["calls"].get(key[5:]) or {}).get("cloud"):
            fid = key[5:]
            c = fr.data["calls"][fid]
            if action == "ok" and not c.get("link"):
                self.join_cloud_call(fid)
                return
            if action == "y":
                fr.drop_call(fid)
                threading.Thread(target=decline_invite, args=(cl, c["invite"]), daemon=True).start()
                self.notify("Convite recusado", MUTED)
                return
        if cl and key.startswith("friend:") and cloud_friend:
            fid = key[7:]
            if action == "ok":
                self.run_bg(lambda: self._cloud_call(fid, fr.data["friends"][fid]))
                return
            if action == "y" and self.f_rm[0] == fid and time.monotonic() - self.f_rm[1] < 3:
                threading.Thread(target=lambda: cl.remove(fid), daemon=True).start()
        if key == "f_all" and action == "ok":
            self.open_fall()
            return
        if key in ("f_calls", "f_reqs") and action == "ok":
            self.open_flist({"f_calls": "calls", "f_reqs": "reqs"}[key])
            return
        if key == "f_pic" and action == "ok":
            self.open_fpic()
            return
        if key == "f_nick" and action == "ok":
            self._open_fedit("nick", me.get("nick", ""))
        elif key == "f_add" and action == "ok":
            self.open_near()
        elif key == "f_code" and action == "ok":
            self.new_friend_code()
        elif key.startswith("inc:") and action in ("ok", "y"):
            fid = key[4:]
            self.run_bg(lambda: self._answer_request(fid, action == "ok"))
        elif key.startswith("call:") and action == "ok":
            self.accept_call(key[5:])
        elif key.startswith("call:") and action == "y":
            self.decline_call(key[5:])
        elif key.startswith("friend:") and action == "ok":
            fid = key[7:]
            self.run_bg(lambda: self._call_friend(fid))
        elif key.startswith("friend:") and action == "y":
            fid = key[7:]
            nick = (fr.data["friends"].get(fid) or {}).get("nick", "Amigo")
            if self.f_rm[0] == fid and time.monotonic() - self.f_rm[1] < 3:
                fr.remove(fid)
                self.f_rm = ("", 0.0)
                self.notify(f"{nick} saiu da sua lista", MUTED)
            else:
                self.f_rm = (fid, time.monotonic())
                self.notify(f"Y de novo para tirar {nick} da lista", BAD)

    def accept_call(self, fid: str) -> None:
        fr = self.friends_store()
        cl = fr.data["calls"].get(fid)
        if not cl:
            self.notify("Esse convite expirou", BAD)
            return
        if cl.get("link"):
            game = (cl.get("game") or {}).get("name") or "o jogo"
            m = self.f_match.get(fid)
            fr.drop_call(fid)
            host = (fr.data["friends"].get(fid) or {}).get("host") or reach_any((cl.get("game") or {}).get("addrs"))
            mine = self.f_mine.get(fid)
            cg = cl.get("game") or {}
            cable = netplay.cable_ok(cg.get("system"), cg.get("name", "")) and m in ("same", "different", "partner")
            if (m == "same" or cable) and host and mine:
                if cl.get("invite") and self.cloud():   # a hub invite: the yes goes back there
                    c_ = self.cloud()
                    threading.Thread(target=lambda: c_.invite_answer(cl["invite"], True), daemon=True).start()
                self._netplay_accept(fid, cl.get("nick", "Amigo"), host, mine)
            elif m == "same":
                self.notify(f"Mesmo jogo: abra {game} aqui. Pela rede, só com amigos do Tailscale.", OK)
            else:
                # not the same copy: say exactly which file the friend has, and offer the picture
                self.f_info = {"nick": cl.get("nick", "Amigo"), "game": cl.get("game") or {},
                               "match": m or "missing", "mine": self.f_mine.get(fid)}
                self.f_info_page = 0
                self.f_info_back = self.screen
                self.screen = "flinkinfo"
        elif cl.get("cloud") and cl.get("invite"):
            self.join_cloud_call(fid)
        else:
            self.join_call(fid)

    def decline_call(self, fid: str) -> None:
        """Agora não: the call goes, and the friend's console hears it at once (its seat frees)."""
        fr = self.friends_store()
        me = fr.me
        call = fr.data["calls"].get(fid) or {}
        fr.drop_call(fid)
        cl = self.cloud() if call.get("cloud") and call.get("invite") else None
        if cl:   # a hub invite: the no goes through the hub, tried again if the line drops
            threading.Thread(target=decline_invite, args=(cl, call["invite"]), daemon=True).start()
        host = (fr.data["friends"].get(fid) or {}).get("host")
        if host and not cl:
            # hangup = "no" on the host's side: its lobby frees the seat and says so
            threading.Thread(target=lambda: friends_post(host, "/friends/hangup", {"id": me["id"]}),
                             daemon=True).start()
        self.notify("Convite recusado", MUTED)

    def _answer_request(self, fid: str, yes: bool):
        fr = self.friends_store()
        req = fr.accept_incoming(fid) if yes else fr.refuse_incoming(fid)
        if not req:
            return False, "Esse pedido expirou"
        friends_post(req["host"], "/friends/answer", {"id": fr.me["id"], "ok": yes, "nick": fr.me["nick"]})
        return True, (f"{req['nick']} agora é seu amigo" if yes else "Pedido recusado")

    def _cloud_new_code(self) -> str:
        self.f_cloud_code = self.cloud().new_code()
        self.dirty = True
        return self.f_cloud_code

    def _send_request(self, code: str):
        from ..friends import find_by_code
        fr = self.friends_store()
        cl = self.cloud()
        if cl:
            from ..cloud import CloudError
            try:
                r = cl.request(code)
            except CloudError as e:
                return False, str(e)[:1].upper() + str(e)[1:]
            self.f_cloud_next = 0.0
            nick = (r.get("friend") or {}).get("nick", "o amigo")
            if r.get("already"):
                return True, f"{nick} já era seu amigo"
            if r.get("friends"):
                return True, f"{nick} agora é seu amigo"
            return True, f"Pedido enviado para {nick}. Falta aceitar lá, em Amigos"
        if code == fr.me.get("code"):
            return False, "Esse é o código deste console"
        peers = tailnet_peers()
        if peers is None:
            return False, "Ligue o Tailscale (QR code e endereço > Sala online) para achar amigos"
        found = find_by_code(code, peers, send=friends_post)
        if not found:
            return False, "Nenhum console com esse código está ligado no seu Tailscale agora"
        st, r = friends_post(found["host"], "/friends/request",
                             {"code": code, "id": fr.me["id"], "nick": fr.me["nick"]})
        if st != 200 or not r.get("ok"):
            return False, f"{found['nick']} não aceitou o pedido agora; tente de novo"
        fr.asked(found["id"], found["nick"], found["host"])
        if r.get("already"):
            fr.handle("/friends/answer", {"id": found["id"], "ok": True, "nick": found["nick"]})
            return True, f"{found['nick']} já era seu amigo"
        return True, f"Pedido enviado para {found['nick']}. Falta aceitar lá, em Amigos"

    def _call_friend(self, fid: str, game: dict | None = None):
        fr = self.friends_store()
        f = fr.data["friends"].get(fid)
        if not f:
            return False, "Esse amigo não está mais na lista"
        if not self.st.get("running"):
            ok, msg = self.ctl.start()   # the friend plays through this console's stream server
            if not ok:
                return False, msg
        key = fr.make_key(fid)
        body = {"id": fr.me["id"], "key": key, "port": 8090}
        if game:
            body["game"] = game
        st, r = friends_post(f["host"], "/friends/call", body)
        if st == 200 and r.get("ok"):
            return True, f"Chamando {f['nick']}… quando entrar, abra o jogo neste console"
        return False, f"{f['nick']} não respondeu: o ScreenBridge dele está desligado ou fora do Tailscale"

    def join_cloud_call(self, fid: str) -> None:
        """A on a friend's invite that came through the hub (banner or Convites recebidos)."""
        fr = self.friends_store()
        cl = self.cloud()
        c = fr.data["calls"].get(fid)
        if not cl or not c:
            self.notify("Esse convite expirou", BAD)
            return

        def join():
            from ..cloud import CloudError
            try:
                session = cl.invite_answer(c["invite"], True)["session"]
            except CloudError as e:
                self.f_cloud_next = 0.0
                if e.status in (403, 404, 410):
                    fr.drop_call(fid)
                    return False, (f"Esse convite já acabou: {c.get('nick', 'o amigo')} fechou o lobby "
                                   "ou o tempo passou")
                # the invite stays on the list: A again once the line is back
                return False, "Sem conexão com o servidor de amigos. Tente de novo"
            fr.drop_call(fid)
            self._pad_through_hub(c.get("nick", "Amigo"), session)
            return True, f"Entrando no jogo de {c.get('nick', 'Amigo')}…"
        self.run_bg(join)

    def join_call(self, fid: str) -> None:
        from .friend_pad import FriendPad
        fr = self.friends_store()
        cl = fr.data["calls"].get(fid)
        f = fr.data["friends"].get(fid)
        if not cl or not f:
            self.notify("Esse convite expirou", BAD)
            return
        fr.drop_call(fid)
        me_id = fr.me["id"]
        threading.Thread(target=lambda: friends_post(f["host"], "/friends/reply", {"id": me_id, "ok": True}),
                         daemon=True).start()
        self.padmode = FriendPad(f.get("nick", "Amigo"), f["host"], int(cl.get("port") or 8090), cl.get("key", ""))
        self.padmode.start()
        self.pad_state = None
        self.screen = "padmode"
        self.dirty = True

    def check_padmode(self) -> None:
        p = self.padmode
        if p is None:
            return
        if p.state != getattr(self, "pad_state", None):
            self.pad_state = p.state
            self.dirty = True
        sig = (p.in_lobby, tuple((x.get("id"), x.get("player"), x.get("watch")) for x in p.people()))
        if sig != p.room_sig:
            p.room_sig = sig
            self.dirty = True
        sha = p.own_sha()
        if sha and p.own_checked != sha:
            p.own_checked = sha
            threading.Thread(target=self._own_match, args=(p, sha), daemon=True).start()
        while p.keys:
            self.guest_lobby_key(p, p.keys.pop(0))
        if p.own_answer is not None:
            ok, p.own_answer = p.own_answer, None
            if ok and p.own_game and p.direct_addr:
                self._go_own(p)
                return
            self.notify(f"{p.nick} preferiu continuar com você vendo a tela", MUTED)
            self.dirty = True
        if p.done:
            msg = (f"Não deu para entrar: {p.error}" if p.error and p.state == "ended" and not p.ws
                   else p.error or f"Você saiu do jogo de {p.nick}")
            self.padmode = None
            self.screen = "main"
            self.notify(msg, BAD if p.error else OK)

    # -- Mensagens: the room's chat on the console (chatnote keeps the history) ----------------
    def chat_data(self) -> dict:
        from .. import chatnote
        if self.demo:
            now = time.time() * 1000
            return {"read": 1, "items": [
                {"n": 1, "nick": "Bia", "from": "celular", "text": "Oi! Liga a sala que eu entro", "ts": now - 600000},
                {"n": 2, "nick": "Console", "from": "console", "text": "Já vou!", "ts": now - 540000, "mine": True},
                {"n": 3, "nick": "Leo", "from": "convidado · P2", "text": "Bora Cuphead?", "ts": now - 60000}]}
        return chatnote.load()

    def msgs_value(self) -> str:
        from .. import chatnote
        try:
            d = self.chat_data()
        except Exception:  # noqa: BLE001
            return ""
        n = len(chatnote.unread(d))
        if n:
            return f"{n} nova" if n == 1 else f"{n} novas"
        return ""

    def open_chat(self) -> None:
        from .. import chatnote
        self.c_top = 0            # rows scrolled up from the newest
        self.screen, self.dirty = "chat", True
        if not self.demo:
            try:
                chatnote.mark_read()
            except OSError:
                pass

    def _chat_send(self, text: str):
        if self.demo:
            return True, "Demonstração: enviada"
        if not self.st.get("running"):
            return False, "Ligue a transmissão: a sala e o chat rodam com ela"
        r = self.ctl._post("/api/chat", {"text": text}, timeout=4)
        if r is None:
            return False, "O servidor não respondeu"
        return (True, "Enviada") if r.get("ok") else (False, r.get("error") or "Não foi")

    def _act_chat(self, action: str) -> None:
        items = self.chat_data()["items"]
        if self.screen == "creply":
            opts = len(CHAT_QUICK) + 1
            if action in ("up", "down"):
                self.c_reply = (self.c_reply + (1 if action == "down" else -1)) % opts
            elif action == "back":
                self.screen = "chat"
            elif action == "ok":
                if self.c_reply == 0:
                    self._open_fedit("chat", "")
                    self.f_back = "chat"
                else:
                    text = CHAT_QUICK[self.c_reply - 1]
                    self.screen = "chat"
                    self.run_bg(lambda: self._chat_send(text))
            return
        if action == "up":
            self.c_top = min(self.c_top + 1, max(0, len(items) - 1))
        elif action == "down":
            self.c_top = max(0, self.c_top - 1)
        elif action == "back":
            self.screen = "main"
        elif action == "ok":
            self.c_reply, self.screen = 1, "creply"

    def _draw_chat(self, c: Canvas) -> None:
        items = self.chat_data()["items"]
        c.text(24, 58, "Mensagens", 20, TEXT, BG)
        c.text(W - 24, 62, "da sala por link", 14, MUTED, BG, align="right")
        if not items:
            for i, t in enumerate(wrap("Ainda não chegou nenhuma. Quando alguém escrever no chat da sala "
                                       "(pelo celular, pelo PC ou como convidado), a mensagem aparece aqui "
                                       "e num aviso no alto da tela, até durante o jogo.", 16, W - 48, 4)):
                c.text(24, 110 + i * 24, t, 16, MUTED, BG)
            return
        # newest at the bottom; Up scrolls back
        bottom = H - 36 - 12
        end = len(items) - min(self.c_top, len(items) - 1)
        y = bottom
        for it in reversed(items[:end]):
            mine = it.get("mine")
            lines = wrap(it.get("text", ""), 16, W - 120, 3)
            h = 30 + 20 * len(lines)
            if y - h < 86:
                break
            y -= h + 8
            x0, w = (96, W - 112) if mine else (16, W - 112)
            c.round_rect(x0, y, w, h, ACCENT if mine else PANEL, 12)
            bg = ACCENT if mine else PANEL
            fg = DARK if mine else TEXT
            head = "Você" if mine else f"{it.get('nick', '')} · {it.get('from', '')}"
            c.text(x0 + 12, y + 7, head, 14, fg if mine else ACCENT, bg, max_w=w - 90)
            c.text(x0 + w - 12, y + 7, ago(it.get("ts", 0) / 1000), 14, fg if mine else MUTED, bg, align="right")
            for i, t in enumerate(lines):
                c.text(x0 + 12, y + 27 + i * 20, t, 16, fg, bg)
        if self.c_top:
            c.text(W // 2, 86, f"▲ {self.c_top} mais nova(s) abaixo", 14, MUTED, BG, align="center")

    def _draw_creply(self, c: Canvas) -> None:
        c.text(24, 58, "Responder", 20, TEXT, BG)
        c.text(24, 88, "Vai para todos na sala, assinada por este console.", 16, MUTED, BG)
        opts = ("Escrever…",) + CHAT_QUICK
        y = 122
        for i, t in enumerate(opts):
            on = i == self.c_reply
            c.round_rect(16, y, W - 32, 40, ACCENT if on else PANEL, 12)
            c.text(32, y + 11, t, 16, DARK if on else TEXT, ACCENT if on else PANEL)
            y += 46

    def poll_chat(self) -> None:
        """Every 2 s: new messages refresh the Mensagens row (the notice itself comes from the
        server, over the whole screen); with the screen open they count as read."""
        now = time.monotonic()
        if self.demo or now < getattr(self, "c_next_poll", 0):
            return
        self.c_next_poll = now + 2.0
        try:
            d = self.chat_data()
        except Exception:  # noqa: BLE001
            return
        top = d["items"][-1]["n"] if d["items"] else 0
        if top != getattr(self, "c_seen", None):
            self.c_seen = top
            self.dirty = True
            if self.screen == "chat":
                from .. import chatnote
                try:
                    chatnote.mark_read()
                except OSError:
                    pass

    def _open_fedit(self, mode: str, text: str) -> None:
        self.f_mode, self.f_text, self.f_edit = mode, text, 0
        self.f_back = self.screen if self.screen != "fedit" else "main"   # B goes back to where it came from
        self.screen = "fedit"

    def _act_fedit(self, action: str) -> None:
        from ..friends import ALPHABET, CODE_LEN
        n = len(ED_CHARS)
        code = self.f_mode in ("code", "match")
        if action == "left":
            self.f_edit = (self.f_edit - 1) % n
        elif action == "right":
            self.f_edit = (self.f_edit + 1) % n
        elif action == "y":
            self.f_text = self.f_text[:-1]
        elif action == "back":
            self.screen = getattr(self, "f_back", "main") or "main"
        elif action == "ok":
            ch = ED_CHARS[self.f_edit]
            if ch == "pronto":
                self._fedit_done()
            elif code:
                if ch not in ALPHABET:
                    self.notify("Os códigos não usam I, O, 0, 1 nem espaço", BAD)
                elif len(self.f_text) < CODE_LEN:
                    self.f_text += ch
                    if len(self.f_text) == CODE_LEN:
                        self.f_edit = ED_CHARS.index("pronto")
            elif len(self.f_text) < (CHAT_TYPE_MAX if self.f_mode == "chat" else 16):
                self.f_text += ch if not self.f_text or self.f_text[-1] == " " else ch.lower()

    def _fedit_done(self) -> None:
        from ..friends import CODE_LEN
        if self.f_mode == "chat":
            self.screen = "chat"
            if self.f_text.strip():
                text = self.f_text.strip()
                self.run_bg(lambda: self._chat_send(text))
            return
        fr = self.friends_store()
        if self.f_mode == "nick":
            if self.f_text.strip():
                nick = fr.set_nick(self.f_text.strip())
                self.notify("Apelido: " + nick, OK)
                if self.cloud():
                    threading.Thread(target=lambda: self.cloud().set_nick(nick), daemon=True).start()
            self.screen = getattr(self, "f_back", "main") or "main"   # Você e seus avisos
            return
        if self.f_mode == "match":
            if len(self.f_text) != CODE_LEN:
                self.notify(f"O código tem {CODE_LEN} letras", BAD)
                return
            code = self.f_text
            self.screen = "main"
            self.run_bg(lambda: self._quick_join(code))
            return
        if len(self.f_text) != CODE_LEN:
            self.notify(f"O código tem {CODE_LEN} letras", BAD)
            return
        code = self.f_text
        self.screen = "main"
        self.run_bg(lambda: self._send_request(code))

    def room_store(self):
        from .. import config as config_mod
        from ..room import Room
        if getattr(self, "_room", None) is None:
            self._room = Room(config_mod.PROJECT_ROOT / "config" / "room.json")
        return self._room

    def room_auto_off(self) -> int:
        if self.demo:
            return getattr(self, "_demo_auto_off", 5)
        try:
            return self.room_store().auto_off
        except Exception:  # noqa: BLE001
            return 0

    def cycle_room_auto_off(self) -> None:
        """Y on the room's page: never -> 1 -> 5 -> 15 min after leaving the game."""
        from ..room import AUTO_OFF_CHOICES
        cur = self.room_auto_off()
        nxt = AUTO_OFF_CHOICES[(AUTO_OFF_CHOICES.index(cur) + 1) % len(AUTO_OFF_CHOICES)] \
            if cur in AUTO_OFF_CHOICES else 5
        if self.demo:
            self._demo_auto_off = nxt
        else:
            try:
                self.room_store().set_auto_off(nxt)
            except OSError as e:
                self.notify(f"Não deu para salvar: {e.strerror or e}", BAD)
                return
        self.notify("A sala não desliga sozinha" if not nxt else
                    f"A sala desliga {nxt} min depois que você sair do jogo (e o PIN muda)", OK)
        self.dirty = True

    def poll_room_close(self) -> None:
        """Every second: the countdown the server writes, and a toast when the room closed alone."""
        now = time.monotonic()
        if self.demo or now < getattr(self, "_rc_next", 0.0):
            return
        self._rc_next = now + 1.0
        from ..room import AUTO_OFF_FILE
        try:
            with open(AUTO_OFF_FILE) as f:
                rc = json.load(f)
        except (OSError, ValueError):
            rc = {}
        old = getattr(self, "room_close", {}) or {}
        self.room_close = rc
        closed = rc.get("closed_at") or 0
        if closed and old and closed != old.get("closed_at"):
            self.funnel_st = dict(self.funnel_st or {}, on=False)
            self.notify(f"A sala fechou sozinha: você saiu do jogo. PIN novo: {rc.get('pin', '')}", OK)
        if rc.get("close_at") or old.get("close_at"):
            self.dirty = True

    def room_closing_in(self):
        at = (getattr(self, "room_close", {}) or {}).get("close_at")
        return None if not at else max(0, int(at - time.time() + 0.999))

    def poll_friends(self) -> None:
        """Every 2 s: requests and calls that arrived (a toast on any tab), friends that joined
        this console as P2, and the presence of each friend while the Amigos tab is open."""
        now = time.monotonic()
        if self.demo or now < self.f_next_poll:
            return
        self.f_next_poll = now + 2.0
        fr = self.friends_store()
        if not fr:
            return
        try:
            d = fr.reload()
        except OSError:
            return
        for fid, cl in d.get("calls", {}).items():
            if ("call", fid, cl.get("t")) not in self.f_known:
                self.f_known.add(("call", fid, cl.get("t")))
                if cl.get("link"):
                    self.f_match.pop(fid, None)
                    threading.Thread(target=self._match_link, args=(fid, cl.get("game") or {}), daemon=True).start()
                game = (cl.get("game") or {}).get("name")
                self.alert("call")
                self.banner = {"fid": fid, "nick": cl.get("nick", "Amigo"), "t0": time.monotonic(),
                               "until": time.monotonic() + BANNER_S,
                               "text": ((f"(amigo de {cl['via']}) " if cl.get("via") else "")
                                        + (f"chamou para jogar {game}" if game else "quer jogar com você"))}
                self.dirty = True
        if self.on_friends_tab() and not self.screen_asked_ingame and d["me"].get("show_game") is not None:
            self.screen_asked_ingame = True  # once per run; the file says if it was ever answered
            from .. import ingame
            st = ingame.load()
            if not st.get("asked") and ingame.supported():
                self.screen = "ingameask"
                self.dirty = True
        pa = d.get("page_accept")
        if pa:  # "Aceitar" on the owner's page (PC app, phone): the same as A on the banner
            with fr.edit() as e:
                e.pop("page_accept", None)
            if time.time() - pa.get("t", 0) < 60 and pa.get("fid") in d.get("calls", {}):
                self.banner = None
                self.accept_call(pa["fid"])
        for fid, rq in d.get("incoming", {}).items():
            if ("inc", fid, rq.get("t")) not in self.f_known:
                self.f_known.add(("inc", fid, rq.get("t")))
                self.alert("friend")
                self.notify(f"{rq.get('nick', 'Amigo')} quer ser seu amigo: veja em Amigos", OK)
        self._accepted_alert(fr, d)
        for v in self.st.get("viewers") or []:
            if v.get("friend") and v.get("id") not in self.f_joined:
                self.f_joined.add(v.get("id"))
                self.notify(f"{v.get('device') or 'Seu amigo'} entrou como P2. Abra o jogo neste console.", OK)
        if self.on_friends_tab() and now >= self.f_next_presence and d.get("friends"):
            self.f_next_presence = now + 15.0
            threading.Thread(target=self._presence, daemon=True).start()
        sig = (tuple(d.get("calls", {})), tuple(d.get("incoming", {})), tuple(d.get("friends", {})),
               tuple(sorted(self.f_pres.items())), d["me"].get("nick"), d["me"].get("code"))
        if sig != self.f_sig:
            self.f_sig = sig
            self.dirty = True

    def _accepted_alert(self, fr, d: dict) -> None:
        """A friend that was not a request answered here accepted mine: a sound and a toast,
        also when it happened with the menu closed (friends.json keeps who was already seen)."""
        friends, incoming = set(d.get("friends", {})), set(d.get("incoming", {}))
        seen = d.get("seen")
        if seen is None:            # first time with this version: nothing to tell
            new = set()
        else:
            new = friends - set(seen) - (self.f_prev[1] if self.f_prev else set())
        if new:
            nicks = sorted(d["friends"][f].get("nick", "Amigo") for f in new)
            who = nicks[0] if len(nicks) == 1 else f"{nicks[0]} e mais {len(nicks) - 1}"
            what = "aceitou seu pedido de amizade" if len(nicks) == 1 else "aceitaram seus pedidos de amizade"
            away = " enquanto você estava fora" if time.monotonic() - self.f_started < 60 else ""
            self.alert("friend")
            self.notify(f"{who} {what}{away}", OK)
        if seen is None or set(seen) != friends:
            try:
                with fr.edit() as e:
                    e["seen"] = sorted(set(e.get("friends", {})))
            except OSError:
                pass
        self.f_prev = (friends, incoming)

    def alert(self, name: str) -> None:
        """The friend sounds: "friend" (a request, or yours accepted), "call" (come and play)."""
        from . import ui_sound
        ui_sound.play(name)

    def _match_link(self, fid: str, game: dict) -> None:
        """Is the friend's ROM (by sha256) on this console? Only hashes, the ROM never travels."""
        from ..friends import cable_partner, same_rom
        try:
            games = self.games if self.games is not None else library.refresh()[0]
            # Game Boy / Color: the real cable, each one with their own game (Red with Blue)
            m, mine = (cable_partner(game, games) if netplay.cable_ok((game or {}).get("system"),
                                                                     (game or {}).get("name", ""))
                       else same_rom(game, games))
            self.f_match[fid] = m
            self.f_mine[fid] = mine
        except Exception:  # noqa: BLE001
            self.f_match[fid] = "missing"
        self.f_sig = None
        self.f_next_poll = 0.0

    def _link_friends(self) -> list:
        fr = self.friends_store()
        return sorted((fr.data.get("friends") or {}).items(), key=lambda kv: kv[1].get("nick", "").lower())

    def _act_flink(self, action: str) -> None:
        g, i = self.f_link
        rows = self._link_friends()
        if not rows:
            self.screen, self.f_link = "games", None
            return
        if action in ("up", "down"):
            self.f_link = (g, (i + (-1 if action == "up" else 1)) % len(rows))
        elif action == "back":
            self.screen, self.f_link = "games", None
        elif action == "ok":
            fid, f = rows[i % len(rows)]
            self.screen, self.f_link = "games", None
            self.run_bg(lambda: self._call_link(fid, f, g))

    def _call_link(self, fid: str, f: dict, g: dict):
        from ..friends import link_game
        fr = self.friends_store()
        info = link_game(g)   # name, system and the ROM's sha256 (a few seconds for a big ROM)
        if not info["sha256"]:
            return False, "Não deu para ler a ROM deste jogo"
        if f.get("cloud") and not f.get("host") and self.cloud():
            from ..cloud import local_addresses
            # where this console answers: the friend's console tries these for the netplay
            sent = self.cloud().invite(fid, game=dict(info, addrs=local_addresses()[:4]), link=True)
            st, r = 200, {"ok": True}
            if sent.get("invite"):   # the friend answers at the hub: bring the answer here
                threading.Thread(target=self._watch_link_answer, args=(fid, sent["invite"]), daemon=True).start()
        else:
            st, r = friends_post(f["host"], "/friends/call", {"id": fr.me["id"], "key": "", "port": 8090,
                                                              "link": True, "game": info})
        if st == 200 and r.get("ok"):
            top = min(int(g.get("players") or 2), 4)
            if top >= 2 and not self.demo:
                # 0.2.27: same copy = netplay. The friend's seat waits in the lobby; when they
                # accept with the same ROM it is "pronto pela rede" and counts as a player.
                with fr.edit() as d:
                    d.setdefault("replies", {}).pop(fid, None)
                self.open_lobby(g, top)
                self.g_wait.invited = [{"fid": fid, "nick": f["nick"], "t": time.time(), "state": "convidado…",
                                        "netplay": True}]
                self.screen = "games"
            return True, f"Chamei {f['nick']} para jogar {info['name']} pela rede"
        return False, f"{f['nick']} não respondeu: o ScreenBridge dele está desligado ou fora do Tailscale"

    def _watch_link_answer(self, fid: str, invite: str, limit: float = 600.0) -> None:
        """A netplay / cable invite through the hub: the friend's yes ("seen") or no comes back
        here as a reply, the same as from a friend on the cable or Tailscale."""
        cl, t0 = self.cloud(), time.monotonic()
        while cl and time.monotonic() - t0 < limit:
            try:
                ans = cl.invite_status(invite).get("answer")
            except Exception:  # noqa: BLE001
                ans = None
            if ans:
                fr = self.friends_store()
                with fr.edit() as d:
                    d.setdefault("replies", {})[fid] = {"ok": ans in ("seen", "yes"), "t": time.time()}
                self.dirty = True
                return
            if self.g_wait is None:
                return
            time.sleep(2.0)

    FLINK_PICTURE = ("A imagem vem do console do seu amigo pela internet: pode ter mais atraso "
                     "(normalmente uma fração de segundo), a qualidade cai se a internet de vocês "
                     "oscilar, e o console do seu amigo trabalha mais. Com a mesma cópia do jogo, "
                     "vocês jogam pelo netplay, sem esses efeitos.")
    FLINK_PICTURE_NOW = ("Nesta versão a imagem abre no celular: peça a {nick} o link da Sala online "
                         "e abra no navegador do celular. Você joga como P2. No console, isso vem "
                         "numa próxima versão.")

    def _act_flinkinfo(self, action: str) -> None:
        if action == "ok" and not self.f_info_page:
            self.f_info_page = 1
        elif action == "back" and self.f_info_page:
            self.f_info_page = 0
        elif action in ("ok", "back"):
            self.screen, self.f_info = getattr(self, "f_info_back", "games") or "games", None

    def _draw_flinkinfo(self, c: Canvas) -> None:
        info = self.f_info or {}
        g, nick = info.get("game") or {}, info.get("nick", "Amigo")
        y = 70

        def para(text, color, rows=2):
            nonlocal y
            for t in wrap(text, 16, W - 48, rows):
                c.text(24, y, t, 16, color, BG)
                y += 22
        if not self.f_info_page:
            c.text(24, y, "Vocês precisam ter a mesma cópia do jogo", 20, TEXT, BG)
            y += 36
            para(f"{nick} usa:", MUTED)
            para(g.get("file") or g.get("name") or "?", TEXT)
            if g.get("tags"):
                para(f"Região / versão: {g['tags']}", TEXT)
            y += 8
            mine = info.get("mine") or {}
            if info.get("match") == "different" and mine.get("path"):
                from ..friends import rom_tags
                mf = os.path.basename(str(mine.get("path")))
                para("Você tem:", MUTED)
                para(mf, BAD)
                if rom_tags(mf):
                    para(f"Região / versão: {rom_tags(mf)}", BAD)
            else:
                para("Você não tem esse jogo neste console.", BAD)
            y += 8
            para("Ou jogue recebendo a imagem do console do amigo (A).", ACCENT)
        else:
            c.text(24, y, "Jogar recebendo a imagem do amigo", 20, TEXT, BG)
            y += 36
            para(self.FLINK_PICTURE, MUTED, 6)
            y += 8
            para(self.FLINK_PICTURE_NOW.format(nick=nick), TEXT, 5)

    def _draw_flink(self, c: Canvas) -> None:
        from ..friends import PRESENCE_TEXT
        g, sel = self.f_link
        c.text(24, 70, "Chamar amigo (jogar pela rede)", 20, TEXT, BG)
        for i, t in enumerate(wrap(f"{g['name']}: o amigo vê se tem a mesma ROM (só o código dela é enviado, "
                                   "nunca o jogo).", 16, W - 48, 2)):
            c.text(24, 102 + i * 22, t, 16, MUTED, BG)
        rows = self._link_friends()
        y = 160
        for i, (fid, f) in enumerate(rows[:6]):
            on = i == sel % max(1, len(rows))
            bg = ACCENT if on else PANEL
            c.round_rect(16, y, W - 32, 44, bg, 12)
            text_mid(c, 32, y + 22, f.get("nick", "Amigo"), 20, DARK if on else TEXT, bg)
            pres = PRESENCE_TEXT.get(self.f_pres.get(fid), "")
            if pres:
                text_mid(c, W - 32, y + 22, pres, 16, DARK if on else (OK if pres == "online" else MUTED), bg,
                         align="right")
            y += 50

    def _presence(self) -> None:
        from ..friends import presence_info
        fr = self.friends_store()
        peers = tailnet_peers() or []
        for fid, f in list(fr.data.get("friends", {}).items()):
            if f.get("cloud") and not f.get("host"):
                continue
            state, r = presence_info(f, fr.me["id"], peers, send=friends_post)
            self.f_pres[fid] = state
            if state == "online":
                g = r.get("game") if isinstance(r.get("game"), dict) else None
                fr.note_friend(fid, avatar=faces_mod.clean_ref(r.get("avatar")), playing=g,
                               seen_at=int(time.time()))
            elif f.get("playing"):
                fr.note_friend(fid, playing=None)
        self.f_next_poll = 0.0  # show it now

    def start_friend_server(self) -> None:
        from ..friends import near_listen, serve
        fr = self.friends_store()
        if fr and not self.demo:
            self.f_server = serve(fr)
            self.f_near_sock = near_listen(self.near_info)   # "Adicionar amigo" on other consoles

    # -- "Adicionar amigo": consoles nearby (same Wi-Fi), then a code ---------------------------
    def near_info(self):
        """What this console tells the local network: nickname and friend codes. With the hub
        on, only once its code is known (a request then goes through the hub)."""
        fr = self.friends_store()
        if not fr:
            return None
        me = fr.me
        hub = bool(self.cloud())
        if hub and not self.f_cloud_code:
            return None
        return {"id": me["id"], "nick": me.get("nick", ""), "code": me.get("code", ""),
                "hub_code": self.f_cloud_code if hub else "", "hub_id": self.f_cloud_id if hub else ""}

    def open_near(self) -> None:
        self.screen, self.nr_sel = "fnear", 0
        self.scan_near()

    def scan_near(self) -> None:
        nr = self.near
        if nr["busy"]:
            return
        nr["busy"] = True
        self.dirty = True
        fr = self.friends_store()
        mine = {fr.me["id"]} if fr else set()

        def work():
            try:
                if self.demo:
                    time.sleep(0.4)
                    rows = [{"id": "5a5a5a5a5a5a5a5a", "nick": "Console da Bia", "code": "BKA234", "hub_code": "",
                             "hub_id": "", "host": "192.168.0.23"},
                            {"id": "a1b2c3d4e5f60718", "nick": "Lia", "code": "LKA234", "hub_code": "",
                             "hub_id": "", "host": "192.168.0.31"}]
                else:
                    from ..friends import near_scan
                    rows = near_scan(exclude=mine)
            except OSError:
                rows = []
            nr["rows"], nr["busy"] = rows, False
            self.dirty = True
        threading.Thread(target=work, daemon=True).start()

    def near_rows(self) -> list:
        """[(key, nick, status)]: the consoles found, then "Digitar código"."""
        fr = self.friends_store()
        friends = fr.data["friends"] if fr else {}
        outgoing = fr.data.get("outgoing", {}) if fr else {}
        rows = []
        for p in self.near["rows"]:
            if p["id"] in friends or (p["hub_id"] and p["hub_id"] in friends):
                st = "já é amigo"
            elif p["id"] in self.near["sent"] or p["id"] in outgoing:
                st = "pedido enviado"
            elif not (p["code"] or p["hub_code"]):
                st = "indisponível"
            else:
                st = "pedir amizade"
            rows.append(("near:" + p["id"], p["nick"], st))
        return rows + [("code", "Digitar código", "de um amigo longe")]

    def request_near(self, p: dict):
        """A friend request to a console found nearby: through the hub when both use it,
        otherwise straight to it on the local network. It still waits for its A."""
        fr = self.friends_store()
        cl = self.cloud()
        if cl and p["hub_code"]:
            ok, msg = self._send_request(p["hub_code"])
        elif p["code"]:
            st, r = friends_post(p["host"], "/friends/request",
                                 {"code": p["code"], "id": fr.me["id"], "nick": fr.me["nick"]})
            if st != 200 or not r.get("ok"):
                return False, f"{p['nick']} não recebeu o pedido agora. Tente de novo"
            fr.asked(p["id"], p["nick"], p["host"])
            if r.get("already"):
                fr.handle("/friends/answer", {"id": p["id"], "ok": True, "nick": p["nick"]})
                return True, f"{p['nick']} já era seu amigo"
            ok, msg = True, f"Pedido enviado para {p['nick']}. Falta aceitar lá, em Amigos"
        else:
            return False, "Esse console não aceita pedidos agora"
        if ok:
            self.near["sent"].add(p["id"])
        return ok, msg

    def _act_fnear(self, action: str) -> bool:
        rows = self.near_rows()
        n = len(rows)
        if action == "back":
            self.screen = "main"
        elif action in ("up", "down"):
            self.nr_sel = (self.nr_sel + (1 if action == "down" else -1)) % n
        elif action == "y":
            self.scan_near()
        elif action == "ok":
            key, nick, st = rows[self.nr_sel % n]
            if key == "code":
                self._open_fedit("code", "")
            elif st == "já é amigo":
                self.notify(f"{nick} já é seu amigo", MUTED)
            elif st == "pedido enviado":
                self.notify(f"Pedido já enviado. Falta {nick} aceitar no console", MUTED)
            elif st == "indisponível":
                self.notify("Esse console não aceita pedidos agora", MUTED)
            elif self.demo:
                self.near["sent"].add(key[5:])
                self.notify(f"Pedido enviado para {nick}. Falta aceitar lá, em Amigos", OK)
            else:
                p = next((p for p in self.near["rows"] if p["id"] == key[5:]), None)
                if p:
                    self.run_bg(lambda: self.request_near(p))
        return True

    def _draw_fnear(self, c: Canvas, P: dict) -> None:
        c.fill(P["BG"])
        c.text(20, 14, "Adicionar amigo", 20, P["TEXT"], P["BG"])
        c.text(20, 44, "Consoles com o ScreenBridge aberto na mesma rede Wi-Fi", 14, P["MUTED"], P["BG"])
        rows = self.near_rows()
        found = len(rows) - 1
        sel = self.nr_sel % len(rows)
        y = 76
        if self.near["busy"] and not found:
            c.text(320, y + 34, "Procurando consoles por perto…", 16, P["MUTED"], P["BG"], align="center")
            y += 84
        elif not found:
            c.text(320, y + 22, "Nenhum console por perto agora.", 16, P["TEXT"], P["BG"], align="center")
            c.text(320, y + 48, "No outro console, abra o ScreenBridge e aperte Y aqui.",
                   14, P["MUTED"], P["BG"], align="center")
            y += 84
        first = max(0, min(sel - 4, found - 5))   # up to 6 consoles in view, the selected one among them
        shown = [(i, r) for i, r in enumerate(rows[:-1]) if first <= i < first + 6] + [(found, rows[-1])]
        for i, (key, nick, st) in shown:
            on = i == sel
            if key == "code" and found:
                y += 10   # the code sits apart from the consoles found
            bg = mix(P["PANEL"], gamemenu.PINK, 0.18) if on else P["PANEL"]
            c.round_rect(20, y, 600, 46, gamemenu.PINK if on else P["LINE"], 14)
            c.round_rect(22 if on else 21, y + (2 if on else 1), 596 if on else 598, 42 if on else 44, bg, 12)
            c.text(36, y + 12, nick, 16, P["TEXT"], bg, max_w=360)
            col = P["ACCENT"] if st == "pedir amizade" else P["MUTED"]
            c.text(604, y + 14, st, 14, col, bg, align="right")
            y += 52
        what = {"code": "Digitar código", "pedir amizade": "Pedir amizade"}.get(
            rows[sel][0] if rows[sel][0] == "code" else rows[sel][2], "Escolher")
        gamemenu.footer(c, P, draw_hint, f"Cima/Baixo Escolher   A {what}   Y Procurar de novo   B Voltar")

    def _draw_fedit(self, c: Canvas) -> None:
        code = self.f_mode in ("code", "match")
        c.text(24, 70, {"code": "Adicionar amigo", "match": "Partida rápida", "chat": "Responder"}.get(
               self.f_mode, "Meu apelido"), 20, TEXT, BG)
        if self.f_mode == "chat":
            sub = "Sua mensagem vai para todos na sala, assinada por este console."
        elif self.f_mode == "match":
            sub = "Digite o código que aparece no console de quem vai jogar com você. Você entra como P2."
        elif code and self.cloud():
            sub = "Digite o código do console do amigo (ele vê em Amigos, ao lado do apelido)."
        elif code:
            sub = ("Digite o código do console do amigo (ele vê em Amigos > Meu código). Os dois consoles "
                   "precisam estar no mesmo Tailscale.")
        else:
            sub = "Como seus amigos veem este console."
        for i, t in enumerate(wrap(sub, 16, W - 48, 2)):
            c.text(24, 102 + i * 22, t, 16, MUTED, BG)
        c.round_rect(16, 160, W - 32, 70, PANEL, 14)
        if code:
            from ..friends import CODE_LEN
            cell = 52
            x0 = W // 2 - (CODE_LEN * cell) // 2
            for i in range(CODE_LEN):
                ch = self.f_text[i] if i < len(self.f_text) else ""
                c.round_rect(x0 + i * cell + 4, 170, cell - 8, 50, ACCENT if i == len(self.f_text) else LINE, 10)
                c.round_rect(x0 + i * cell + 6, 172, cell - 12, 46, PANEL, 9)
                if ch:
                    text_mid(c, x0 + i * cell + cell // 2, 195, ch, 30, TEXT, PANEL, align="center")
        else:
            shown = self.f_text or "…"
            room = CHAT_TYPE_MAX if self.f_mode == "chat" else 16
            size = 30 if len(shown) <= 22 else 20 if len(shown) <= 36 else 16
            if self.f_mode == "chat" and len(shown) > 52:
                shown = "…" + shown[-51:]
            text_mid(c, W // 2, 195, shown + ("|" if len(self.f_text) < room else ""), size, TEXT, PANEL,
                     max_w=W - 64, align="center")
        self._draw_letters(c, 262, self.f_edit)

    def _host_fid(self, p) -> str:
        """The lobby owner's id among this console's friends (the hub's, when it is there)."""
        fr = self.friends_store()
        friends = (fr.data.get("friends") or {}) if fr else {}
        by_host = [k for k, f in friends.items() if f.get("cloud") and p.host and f.get("host") == p.host]
        by_nick = [k for k, f in friends.items() if f.get("cloud") and f.get("nick") == p.nick]
        return (by_host or by_nick or [""])[0]

    def _open_guest_call(self, p) -> None:
        """Y in a friend's lobby: pick one of my own friends; the owner invites them in my name."""
        if not self.cloud():
            self.notify(f"Sem o servidor de amigos: peça a {p.nick} para chamar", MUTED)
            return
        host = self._host_fid(p)
        if not host:
            self.notify(f"{p.nick} não está no servidor de amigos: peça a ele para chamar", MUTED)
            return
        here = {x.get("friend") for x in p.people()}
        rows = [(fid, nick) for fid, nick, pres in self.online_friends()
                if fid != host and fid not in here and pres == "online"
                and ((self.friends_store().data.get("friends") or {}).get(fid) or {}).get("cloud")]
        if not rows:
            self.notify("Nenhum amigo seu online agora", MUTED)
            return
        p.call_rows, p.call_pick = rows, 0

    def _guest_call(self, p, fid: str, nick: str) -> None:
        try:
            self.cloud().vouch(fid, self._host_fid(p))
        except Exception as e:  # noqa: BLE001
            self.notify(f"Não deu para chamar {nick}: {e}", BAD)
            return
        p.send({"t": "room_call", "friend": fid, "nick": nick})
        self.notify(f"Pedi para {p.nick} chamar {nick}", OK)

    def _own_match(self, p, sha: str) -> None:
        """Does this console have the host's game (same sha256)? Then X offers to play it here."""
        from ..friends import same_rom
        lb = (p.room or {}).get("lobby") or {}
        if not netplay.netplay_ok(lb.get("system")):
            return
        try:
            games = self.games if self.games is not None else library.refresh()[0]
            m, mine = same_rom({"sha256": sha, "name": lb.get("game"), "system": lb.get("system")}, games)
        except Exception:  # noqa: BLE001
            return
        if m == "same" and mine and p.own_checked == sha:
            p.own_game = mine
            self.notify("Você tem o mesmo jogo: X joga no seu console, sem atraso", OK)
            self.dirty = True

    def _go_own(self, p) -> None:
        """The host said yes: leave the picture, wait for the host's netplay, open our copy."""
        fr = self.friends_store()
        friends = (fr.data.get("friends") or {}) if fr else {}
        fid = next((k for k, f in friends.items() if f.get("nick") == p.nick), "")
        game, host, nick = p.own_game, p.direct_addr, p.nick
        p.leave()
        self.padmode = None
        self._netplay_accept(fid, nick, host, game, reply=False)
        self.dirty = True

    def guest_lobby_key(self, p, key: str) -> None:
        """A button on this console while it waits in a friend's lobby. The friend's console
        owns the room: only they start. Here: play or watch, and leave (SELECT held)."""
        me = p.me()
        if p.call_pick is not None:   # "Chamar mais gente": one of this console's friends
            rows = p.call_rows
            if key == "up" and rows:
                p.call_pick = (p.call_pick - 1) % len(rows)
            elif key == "down" and rows:
                p.call_pick = (p.call_pick + 1) % len(rows)
            elif key == "a" and rows:
                fid, nick = rows[p.call_pick % len(rows)]
                p.call_pick = None
                threading.Thread(target=self._guest_call, args=(p, fid, nick), daemon=True).start()
            elif key == "b":
                p.call_pick = None
            self.dirty = True
            return
        if key == "x" and p.own_game and p.own_sha():
            if not p.own_asked:
                p.ask_own()
                self.notify(f"Pedi para {p.nick}", MUTED)
            self.dirty = True
            return
        if key in ("up", "a") and not me.get("player"):
            p.seat(True)
        elif key in ("down", "x") and me.get("player"):
            p.seat(False)
        elif key == "y":
            self._open_guest_call(p)
        elif key == "start":
            self.notify(f"Só {p.nick} começa o jogo", MUTED)
        elif key == "b":   # Sair do lobby
            p.leave()
        self.dirty = True

    def _draw_guest_lobby(self, c: Canvas, p) -> None:
        """This console is a guest in a friend's lobby: the owner's cards, no "Começar"."""
        fr = self.friends_store()
        friends = (fr.data.get("friends") or {}) if fr else {}

        def face_of(x: dict) -> str:
            fid = x.get("friend") or ""
            if not fid and x.get("role") == "host":   # the owner: the friend with that nick
                fid = next((k for k, f in friends.items() if f.get("nick") == p.nick), "")
                x["friend"] = fid
            if x.get("id") is not None and x.get("id") == me_id:   # this console: its own picture
                return str(((fr.me if fr else {}) or {}).get("avatar") or "")
            return str((friends.get(fid) or {}).get("avatar") or "")
        pal = {k: globals()[k] for k in ("BG", "PANEL", "LINE", "TEXT", "MUTED", "ACCENT", "OK", "BAD")}
        me_id = (p.room or {}).get("me")
        people = [dict(x) for x in p.people()]
        if not any(x.get("role") == "host" for x in people):   # the owner always has seat 1
            people.insert(0, {"id": "host", "role": "host", "nick": p.nick, "player": 1})
        own = ("asked" if p.own_asked else "can") if (p.own_game and p.own_sha()) else ""
        lobby_mod.paint_guest(c, p.room or {}, people, (p.room or {}).get("me"), p.nick, self.faces, face_of,
                              pal, draw_hint, draw_button, text_mid, video=p.view is not None, own=own)
        if p.call_pick is not None:
            lobby_mod.draw_pick(c, "Chamar um amigo seu", f"{p.nick} manda o convite. Quem aceitar entra no lobby.",
                                [n for _f, n in p.call_rows], p.call_pick, pal, text_mid, draw_hint)

    def _draw_padmode(self, c: Canvas) -> None:
        p = self.padmode
        if p is None:
            return
        c.text(W // 2, 96, "Controle do P2", 30, TEXT, BG, align="center")
        line = {"connecting": f"Conectando ao console de {p.nick}…",
                "playing": f"Seus botões vão para o jogo de {p.nick}.",
                "ended": p.error or "Fim"}.get(p.state, "")
        c.text(W // 2, 150, line, 20, OK if p.state == "playing" else MUTED, BG, max_w=W - 48, align="center")
        if p.state == "playing":
            msg = ("A imagem do jogo dele aparece aqui em instantes." if p.view is not None else
                   "A tela do jogo fica no console dele. Para ver a imagem, use o celular ou o PC.")
            for i, t in enumerate(wrap(msg, 16, W - 80, 2)):
                c.text(W // 2, 196 + i * 22, t, 16, MUTED, BG, align="center")
        from .button_data import ICONS
        iw = ICONS["SELECT"][0]
        total = iw + 12 + font(20).width("segure para sair")
        c.round_rect(W // 2 - total // 2 - 28, 290, total + 56, 60, PANEL, 16)
        x = W // 2 - total // 2
        draw_button(c, x + iw // 2, 320, "SELECT", PANEL)
        text_mid(c, x + iw + 12, 320, "segure para sair", 20, TEXT, PANEL)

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
                if self.screen != "pick":  # the theme dialog is previewing another palette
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
    def banner_on(self) -> bool:
        b = self.banner
        if b and time.monotonic() >= b["until"]:
            self.banner, self.dirty = None, True
        return self.banner is not None

    def act(self, action: str) -> bool:
        """Handle one input action; return False to quit."""
        if action in ("ok", "back") and self.banner_on() and self.screen not in ("npwait",):
            fid, self.banner = self.banner["fid"], None
            self.dirty = True
            if action == "ok":
                self.accept_call(fid)
            else:
                self.decline_call(fid)
            return True
        try:
            snap = self._ui_snap()
        except Exception:
            snap = None
        try:
            return self._act(action)
        finally:
            if snap is not None:
                try:
                    self._ui_chirp(action, snap)
                except Exception:
                    pass

    def _ui_snap(self) -> dict:
        ui = self.st.get("ui") or {}
        return {"screen": self.screen, "tab": self.tab, "sel": self.sel, "pin": self.pin_sel,
                "conn": self.conn_sel, "gsel": self.g_sel, "gmenu": self.g_menu, "gfilt": self.g_filter,
                "qr": self.qr_page, "dev": self.dev_top, "preset": self.st["profile"].get("preset"),
                "theme": ui.get("theme"), "appearance": ui.get("appearance"),
                "running": self.st.get("running"), "auto": self.st.get("autostart"),
                "pen": self.pairing.enabled, "ppin": self.pairing.pin}

    def _ui_chirp(self, action: str, before: dict) -> None:
        """Menu blips (ui_sound, our own): page for tabs, move for the cursor, toggle when a
        value changes, select to open, back to leave."""
        from . import ui_sound
        after = self._ui_snap()

        def changed(*keys: str) -> bool:
            return any(before[k] != after[k] for k in keys)

        if action in ("tab_prev", "tab_next"):
            ui_sound.play("page")
        elif action in ("back", "quit"):
            ui_sound.play("back")
        elif action in ("left", "right"):
            if changed("preset", "theme", "appearance", "running", "auto", "pen", "ppin"):
                ui_sound.play("toggle")
            elif before != after:
                ui_sound.play("move")
        elif action == "ok":
            if changed("preset", "theme", "appearance", "running", "auto", "pen", "ppin"):
                ui_sound.play("toggle")
            elif before != after or self.busy:
                ui_sound.play("select")
        elif action in ("up", "down") and before != after:
            ui_sound.play("move")

    def _act(self, action: str) -> bool:
        if action == "quit":  # SELECT: leave the port. An update in progress is not interrupted.
            if self.screen == "update" and self.upd["state"] in ("running", "done"):
                return True
            return False
        if self.padmode is not None:
            return True   # the buttons belong to the friend's game (SELECT held leaves)
        if self.screen == "fedit":
            self._act_fedit(action)
            self.dirty = True
            return True
        if self.screen in ("chat", "creply"):
            self._act_chat(action)
            self.dirty = True
            return True
        if self.screen == "flink":
            self._act_flink(action)
            self.dirty = True
            return True
        if self.screen == "fopts":
            rows = self.fopts_rows()
            if action in ("up", "down"):
                self.o_sel = (self.o_sel + (-1 if action == "up" else 1)) % len(rows)
            elif action == "back":
                self.screen = "fme"
            elif action == "ok":
                key = rows[self.o_sel][0]
                if key == "f_show":
                    self.set_show_game(not self.friends_store().me.get("show_game"))
                elif key == "f_ingame":
                    self._toggle_ingame(not self.ingame_state().get("on"))
                elif key == "f_nick":
                    self._open_fedit("nick", self.friends_store().me.get("nick", ""))
                elif key == "f_code":
                    self.new_friend_code()
                else:
                    self.screen = "main"
                    self._act_friends(key, "ok")
            self.dirty = True
            return True
        if self.screen == "ingameask":
            if action in ("ok", "back"):
                self.screen = "main"
                if action == "ok":
                    self._toggle_ingame(True)
                elif not self.demo:
                    from .. import ingame
                    ingame.save(dict(ingame.load(), asked=True))
            return True
        if self.screen == "showask":
            if action in ("ok", "back"):
                self.set_show_game(action == "ok")
                self.screen = "main"
            return True
        if self.screen == "npwait":
            if action == "back" and self.np_wait:
                w, self.np_wait = self.np_wait, None
                me_id = self.friends_store().me["id"]
                threading.Thread(target=lambda: friends_post(w["host"], "/friends/hangup", {"id": me_id}),
                                 daemon=True).start()
                self.screen = "main"
            self.dirty = True
            return True
        if self.screen == "tglink":
            if action in ("back", "ok"):
                self.screen = "main"
            self.dirty = True
            return True
        if self.screen == "flinkinfo":
            self._act_flinkinfo(action)
            self.dirty = True
            return True
        if self.screen == "games":
            return self.act_games(action)
        if self.screen == "together":
            self._act_together(action)
            self.dirty = True
            return True
        if self.screen in ("gplay", "lmore", "share", "join", "jinv", "fnear", "flist", "fall", "fprof", "fpic", "fme"):
            self.dirty = True
            return getattr(self, "_act_" + self.screen)(action)
        if self.screen == "jpick":
            self._act_jpick(action)
            self.dirty = True
            return True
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
            self._act_devices(action)
            self.dirty = True
            return True
        if self.screen == "qr" and action == "ok" and len(self.qr_pages()) > 1 \
                and self.qr_pages()[self.qr_page % len(self.qr_pages())][0] == ROOM_PAGE:
            self.toggle_funnel()
            return True
        if self.screen == "qr" and action == "y" and len(self.qr_pages()) > 1 \
                and self.qr_pages()[self.qr_page % len(self.qr_pages())][0] == ROOM_PAGE:
            self.cycle_room_auto_off()
            return True
        if self.screen == "qr" and action in ("left", "right", "up", "down") and len(self.qr_pages()) > 1:
            self.qr_page = (self.qr_page + (1 if action in ("right", "down") else -1)) % len(self.qr_pages())
            if self.qr_pages()[self.qr_page][0] == ROOM_PAGE:
                self.room_inv = None   # a fresh invite each visit: the PIN may have changed meanwhile
            self.dirty = True
            return True
        if self.screen == "pick":
            return self._act_pick(action)
        if self.screen == "melhorias":
            return self._act_mel(action)
        if self.screen == "mel3ds":
            return self._act_mel3(action)
        if self.screen == "diag" and action in ("up", "down"):
            n = len(getattr(self, "diag_log", []))
            self.diag_top = max(0, min(max(0, n - DIAG_LOG_ROWS), getattr(self, "diag_top", 0) + (-3 if action == "up" else 3)))
            self.dirty = True
            return True
        if self.screen != "main":
            if action in ("ok", "back"):
                self.screen = "main"
                self.dirty = True
            return True
        if action in ("tab_prev", "tab_next"):
            self._change_tab(1 if action == "tab_next" else -1)
            self.dirty = True
            return True
        items = self.items()
        if action == "up":
            self._nudge_sel(-1, len(items))
        elif action == "down":
            self._nudge_sel(1, len(items))
        elif action == "back":
            return True  # B on the first screen does nothing; SELECT is what leaves the port
        elif TABS[self.tab % len(TABS)][0] == "Amigos" and action in ("ok", "y") and items:
            self._act_friends(items[min(self.sel, len(items) - 1)][0], action)
        elif action in ("ok", "left", "right"):
            key = items[self.sel][0]
            if key == "quit" and action == "ok":
                return False
            if key == "power" and action == "ok":
                self.run_bg(self.ctl.stop if self.st["running"] else self.ctl.start)
            elif key in ("preset", "theme"):
                self._open_pick(key)
            elif key == "games" and action == "ok":
                self.j_mode = None
                self.open_games()
            elif key == "together" and action == "ok":
                self.screen, self.j_sel, self.dirty = "together", 0, True
            elif key == "msgs" and action == "ok":
                self.open_chat()
            elif key == "join" and action == "ok":
                self.screen, self.dirty = "join", True
                self.jn_sel = 1 if self.invite_rows() else 0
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
                self.dev_sel = 0
            elif key == "qr" and action == "ok":
                self.screen, self.room_inv = "qr", None
                self.check_funnel()
            elif key == "melhorias" and action == "ok":
                self.open_melhorias()
            elif key == "diag" and action == "ok":
                self.screen = "diag"
                self.diag_lines = ["Verificando…"]
                threading.Thread(target=self._diagnose, daemon=True).start()
        self.dirty = True
        return True

    def _preset_choices(self) -> list:
        cur = (self.st.get("profile") or {}).get("preset")
        if cur not in PRESET_ORDER:
            return [cur or "personalizado"] + list(PRESET_ORDER)
        return list(PRESET_ORDER)

    def _open_pick(self, kind: str) -> None:
        """List every quality or theme at once, instead of stepping through them."""
        self.pick = kind
        self.screen = "pick"
        if kind == "preset":
            cur = (self.st.get("profile") or {}).get("preset")
            choices = self._preset_choices()
            self.pick_i = choices.index(cur) if cur in choices else 0
        else:
            ui = self.st.get("ui") or {}
            names = list(THEMES)
            name = ui.get("theme", "ametista")
            self.pick_i = names.index(name) if name in names else 0
            self.pick_side = 0 if ui.get("appearance", "dark") != "light" else 1
            self.pick_saved = {"theme": name if name in THEMES else "ametista",
                               "appearance": "light" if self.pick_side else "dark"}
        self.dirty = True

    def _preview_theme(self) -> None:
        name = list(THEMES)[self.pick_i % len(THEMES)]
        use_theme({"theme": name, "appearance": "light" if self.pick_side else "dark"})

    def _act_pick(self, action: str) -> bool:
        if action == "back":
            self._close_pick(False)
            return True
        if self.pick == "preset":
            n = len(self._preset_choices())
            if action == "up":
                self.pick_i = (self.pick_i - 1) % n
            elif action == "down":
                self.pick_i = (self.pick_i + 1) % n
            elif action == "ok":
                self._close_pick(True)
        else:
            names = list(THEMES)
            if action == "up":
                self.pick_i = (self.pick_i - 1) % len(names)
            elif action == "down":
                self.pick_i = (self.pick_i + 1) % len(names)
            elif action == "left":
                self.pick_side = 0
            elif action == "right":
                self.pick_side = 1
            elif action == "ok":
                self._close_pick(True)
                return True
            if action in ("up", "down", "left", "right"):
                self._preview_theme()
        self.dirty = True
        return True

    def _pick_key(self, i: int | None = None, side: int | None = None) -> tuple:
        """What the Tema screen looks like: the theme and side chosen, plus the top bar."""
        fr = self.friends_store()
        me = fr.me if fr else {}
        return (self.pick_i % len(THEMES) if i is None else i, self.pick_side if side is None else side,
                bool(self.st.get("running")), id(fr), str(me.get("avatar") or ""), me.get("nick"))

    def _prebake_pick(self) -> bool:
        """While nothing moves on the Tema screen: paint ONE whole frame the next press may show,
        the neighbours first (up, down, the other side), then the rest. Ten frames in all."""
        n = len(THEMES)
        i, side = self.pick_i % n, self.pick_side
        order = [((i - 1) % n, side), ((i + 1) % n, side), (i, 1 - side)]
        order += [(j, s) for d in range(2, n) for j in ((i - d) % n, (i + d) % n) for s in (side, 1 - side)]
        order += [((i - 1) % n, 1 - side), ((i + 1) % n, 1 - side)]
        frames = self.__dict__.setdefault("_pick_frames", {})
        for j, s in order:
            key = self._pick_key(j, s)
            if key in frames:
                continue
            saved = (self.pick_i, self.pick_side)
            try:
                self.pick_i, self.pick_side = j, s
                self._preview_theme()
                t = Canvas(W, H)
                self._draw_full(t)
                frames[key] = bytes(t.buf)
            finally:
                self.pick_i, self.pick_side = saved
                self._preview_theme()
            return True
        return False

    def _close_pick(self, confirm: bool) -> None:
        self.__dict__.pop("_pick_frames", None)   # ten whole frames: not kept after the screen
        if self.pick == "preset" and confirm:
            name = self._preset_choices()[self.pick_i]
            if name in PRESETS and name != (self.st.get("profile") or {}).get("preset"):
                self.st["profile"]["preset"] = name
                self.run_bg(lambda: self.ctl.apply(preset=name), PRESETS[name]["label"])
        elif self.pick == "theme":
            if confirm:
                name = list(THEMES)[self.pick_i % len(THEMES)]
                ui = {"theme": name, "appearance": "light" if self.pick_side else "dark"}
                self.st["ui"] = ui
                use_theme(ui)
                if ui != self.pick_saved and not self.demo:
                    cover.update_async(ui)
                    self.save_theme(ui)
            elif self.pick_saved:
                use_theme(self.pick_saved)
        self.pick = None
        self.screen = "main"
        self.dirty = True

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

    def _games_base(self, sys_too: bool = True) -> list:
        """Listed games with the search and (optionally) the console applied, A to Z."""
        games = library.multiplayer(self.games or [], self.g_all)
        q = plain(self.g_query).strip()
        out = [g for g in games if (not q or q in plain(g["name"]))
               and (not sys_too or self.g_sys is None or g["system"] == self.g_sys)]
        return sorted(out, key=lambda g: (plain(g["name"]), g["system"]))

    def game_view(self) -> list:
        """The list on screen. Sorting 500+ games takes ~20 ms on the console: kept until the
        games, the filter, the console, the search or a game's own choice change."""
        key = (id(self.games), len(self.games or ()), self.g_filter, self.g_sys, self.g_all, self.g_query,
               self.__dict__.get("_games_rev", 0))
        memo = self.__dict__.get("_view_memo")
        if memo and memo[0] == key:
            return memo[1]
        name, keep = GAME_FILTERS[self.g_filter % len(GAME_FILTERS)]
        view = [g for g in self._games_base() if keep(g)]
        self._view_memo = (key, view)
        return view

    def filter_count(self, i: int) -> int:
        keep = GAME_FILTERS[i % len(GAME_FILTERS)][1]
        return sum(1 for g in self._games_base() if keep(g))

    def system_counts(self) -> list:
        """[(system or None, label, count)]: all consoles first, then each one present,
        counted with the players filter and the search."""
        keep = GAME_FILTERS[self.g_filter % len(GAME_FILTERS)][1]
        games = [g for g in self._games_base(sys_too=False) if keep(g)]
        per = {}
        for g in games:
            per[g["system"]] = per.get(g["system"], 0) + 1
        rows = [(None, "Todos os consoles", len(games))]
        rows += sorted(((s, SYSTEM_LABELS.get(s, s.upper()), n) for s, n in per.items()), key=lambda r: r[1])
        return rows

    def _jump_letter(self, view: list, direction: int) -> None:
        """L1/R1: the first game of the previous/next initial letter."""
        if not view:
            return
        letters = sorted({initial(g["name"]) for g in view})
        cur = initial(view[min(self.g_sel, len(view) - 1)]["name"])
        i = letters.index(cur) if cur in letters else 0
        target = letters[(i + direction) % len(letters)]
        self.g_sel = next(k for k, g in enumerate(view) if initial(g["name"]) == target)
        self.g_jump = (target, time.monotonic() + 0.6)

    def _act_search(self, action: str) -> None:
        """The search line: Left/Right letter, A adds (or "pronto" closes), Y deletes, B clears."""
        n = len(ED_CHARS)
        if action == "left":
            self.g_edit = (self.g_edit - 1) % n
        elif action == "right":
            self.g_edit = (self.g_edit + 1) % n
        elif action == "ok":
            ch = ED_CHARS[self.g_edit]
            if ch == "pronto":
                self.g_edit = None
            elif len(self.g_query) < 24:
                self.g_query += ch.lower()
                self.g_sel = self.g_top = 0
        elif action == "y":
            self.g_query = self.g_query[:-1]
            self.g_sel = self.g_top = 0
        elif action == "back":
            self.g_query, self.g_edit = "", None
            self.g_sel = self.g_top = 0
        elif action in ("up", "down"):
            n_view = len(self.game_view())
            if n_view:
                self.g_sel = (self.g_sel + (-1 if action == "up" else 1)) % n_view

    def game_option_groups(self, g) -> list:
        """X on the list: [(heading, [(key, label, value)])]. Only settings live here:
        playing (alone or with someone) is A, so nothing in this panel repeats it.
        g None = the list is empty (only the list's own settings)."""
        groups = []
        if g:
            auto = g["source"] != "voce"
            groups.append(("Este jogo", [
                ("players", "Jogadores", f"{g['players'] or '?'}" + (" (automático)" if auto else " (você)")),
                ("hide", "Aparece na lista", "Não" if g["hidden"] else "Sim"),
                ("pause", "Pausar o ScreenBridge", "Sim" if g.get("pause") else "Não")]))
        sys_label = next((label for s, label, _n in self.system_counts() if s == self.g_sys), "Todos os consoles")
        groups.append(("Lista de jogos", [
            ("sys", "Console", sys_label),
            ("all", "Mostrar todos os jogos", "Sim" if self.g_all else "Não"),
            ("rescan", "Procurar jogos novos", "")]))
        groups.append(("Som", [("music", "Música no lobby", "Sim" if self.lobby_music() else "Não"),
                               ("opening", "Música de abertura", "Sim" if self.opening_music() else "Não")]))
        return groups

    # -- the lobby's music (ui_sound.music): on by default, a setting in X Ajustes ------------
    def _menu_prefs_path(self):
        from .. import config as config_mod
        return config_mod.PROJECT_ROOT / "config" / "menu.json"

    def lobby_music(self) -> bool:
        if self.demo:
            return True
        try:
            return bool(json.loads(self._menu_prefs_path().read_text(encoding="utf-8")).get("lobby_music", True))
        except (OSError, ValueError, AttributeError):
            return True

    def set_lobby_music(self, on: bool) -> None:
        self._set_menu_pref("lobby_music", on)
        self._music_pref = bool(on)

    def opening_music(self) -> bool:
        """The jingle with the opening animation (splash.py reads the same file): on by default."""
        if self.demo:
            return getattr(self, "_opening_demo", True)
        try:
            return bool(json.loads(self._menu_prefs_path().read_text(encoding="utf-8")).get("opening_music", True))
        except (OSError, ValueError, AttributeError):
            return True

    def set_opening_music(self, on: bool) -> None:
        if self.demo:
            self._opening_demo = bool(on)
            return
        self._set_menu_pref("opening_music", on)

    def _set_menu_pref(self, key: str, on: bool) -> None:
        p = self._menu_prefs_path()
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        d[key] = bool(on)
        try:
            p.write_text(json.dumps(d), encoding="utf-8")
        except OSError:
            pass

    def game_options(self, g) -> list:
        """(key, label, value) of the options panel, the rows that can be chosen, in order."""
        return [row for _head, rows in self.game_option_groups(g) for row in rows]

    def room_players(self) -> list:
        """Guests already seated on P2–P4. Their virtual pad exists, so a game can open."""
        out = []
        for p in self.st.get("room_players") or []:
            try:
                n = int(p.get("player") or 0)
            except (TypeError, ValueError):
                n = 0
            if n >= 2:
                out.append(p)
        return out

    def try_launch(self, g) -> bool:
        """Start g, or open its lobby first. True = close the menu and open the game.

        A game for several players with the room open goes through the lobby: the virtual
        pads P2..Pn are made now (RetroArch only sees a pad that exists when it opens, so
        whoever joins later, even with the game running, lands on one the game knows) and
        the host starts when enough players are in. A game already on the screen is closed
        by start_game, so this never refuses."""
        top = min(int(g.get("players") or 0), 4)
        mode = self.j_mode
        if mode and not self.demo:
            if top < 2:
                self.notify("Esse jogo é de 1 jogador. Escolha um de 2 ou mais.", BAD)
                return False
            if not self.st.get("running"):
                ok, msg = self.ctl.start()
                if not ok:
                    self.notify(msg, BAD)
                    return False
            if mode == "friends":
                self.j_game, self.j_marks, self.j_psel = g, set(), 0
                self.screen = "jpick"
                self.g_menu = None
                threading.Thread(target=self._presence, daemon=True).start()
                return False
            if mode == "link" and not self.st.get("room_on"):
                self.notify("Ligue a Sala na sua página e mande o link + PIN de lá", BAD)
                return False
            self.open_lobby(g, top)
            if mode == "code":
                self._start_code()   # the code, big, on its own screen (with any error there too)
            return False
        if top >= 2 and self.st.get("running") and self.st.get("room_on") and not self.demo:
            self.open_lobby(g, top)
            return False
        self.g_wait = None
        self.launch = g
        return True

    def open_lobby(self, g, top: int) -> None:
        need = library.lobby_min(g)
        fr = self.friends_store()
        me = (fr.me if fr else {}) or {}
        host = {"nick": me.get("nick") or self.st.get("name") or "Console", "face": str(me.get("avatar") or "")}
        av = lobby_mod.Avatars(self.ctl.lobby_avatar, on_ready=self._lobby_dirty, faces=self.faces)
        pal = {k: globals()[k] for k in ("BG", "PANEL", "LINE", "TEXT", "MUTED", "ACCENT", "OK", "BAD")}
        self.g_wait = lobby_mod.Lobby(g, need, top, host, av, pal)

        def face_of(fid: str) -> str:
            f = (fr.data.get("friends") or {}).get(fid) if fr else None
            return str((f or {}).get("avatar") or "")
        self.g_wait.face_of = face_of
        self.g_menu = None

        def work():
            self.ctl.prepare_players(top)
            sha = ""
            if netplay.netplay_ok(g.get("system")) and not self.demo:
                # a friend's console with the same file may ask to play on its own
                try:
                    from ..friends import rom_sha256
                    sha = rom_sha256(g.get("path") or "")
                except Exception:  # noqa: BLE001
                    sha = ""
            self.ctl.lobby_open(g, need, top, sha=sha)
            self.poll_lobby()
        threading.Thread(target=work, daemon=True).start()

    def answer_own(self, lb, ask: dict, ok: bool) -> None:
        """A friend's console in the lobby asked to play on its own (same file). Yes: its seat
        becomes "pronto pela rede", so this console hosts the netplay when it starts."""
        lb.asks = [a for a in lb.asks if a is not ask]
        self.dirty = True

        def work():
            r = self.ctl.lobby_own(ask.get("id"), ok) or {}
            if not ok:
                return
            if not r.get("ok"):
                self.notify(f"Não deu: {r.get('error') or 'o amigo saiu'}", BAD)
                return
            fid, nick = r.get("friend") or ask.get("friend"), r.get("nick") or ask.get("nick") or "Amigo"
            if self.g_wait is lb:
                lb.invited = [i for i in lb.invited if i.get("fid") != fid] + [
                    {"fid": fid, "nick": nick, "t": time.time(), "state": "pronto pela rede",
                     "netplay": True, "ready": True}]
                lb.snap_key = None
            self.notify(f"{nick} vai jogar no próprio console", OK)
            self.dirty = True
        threading.Thread(target=work, daemon=True).start()

    def _lobby_dirty(self) -> None:
        lb = self.g_wait
        if lb is not None:
            lb.snap_key = None
            lb.av.cache.clear()
        self.dirty = True

    def poll_lobby(self, take: bool = False) -> None:
        """The lobby's people, chat and the owner page's "start" (background thread)."""
        lb = self.g_wait
        if lb is None or self.lobby_busy:
            return
        self.lobby_busy = True
        try:
            st = self.ctl.lobby(take=take)
            if st and self.g_wait is lb:
                if lb.update(st):
                    self.dirty = True
                for call in st.get("calls") or []:
                    self._guest_wants(lb, call)
                if st.get("go") and lb.can_start():
                    self.lobby_go = True
        finally:
            self.lobby_busy = False

    def close_lobby(self, start: bool) -> bool:
        lb, self.g_wait = self.g_wait, None
        self.lobby_go = False
        if lb is None:
            return False
        try:
            self.ctl.lobby_open(None, start=start)  # the pages stop showing the lobby
        except Exception:  # noqa: BLE001
            pass
        if not start:
            self._cancel_invites(lb)
        if start:
            self.launch = lb.game
            self.j_mode = None
            together_ids = [i["fid"] for i in lb.invited if i.get("ready") or i.get("state") == "aceitou, abrindo…"]
            fr = self.friends_store()
            if fr and together_ids:
                fr.add_history(together_ids, lb.game)
            if lb.ready_invites():  # friends on their own consoles: this one hosts the netplay
                fr = self.friends_store()
                nick = ((fr.me if fr else {}) or {}).get("nick") or "ScreenBridge"
                gs, gn = lb.game.get("system", ""), lb.game.get("name", "")
                self.launch_extra = (netplay.cable_host_args(nick, system=gs, name=gn) if netplay.cable_ok(gs, gn)
                                     else netplay.host_args(nick, system=gs))
            return True
        self.dirty = True
        return False

    def _cancel_invites(self, lb) -> None:
        """The lobby closed: the friends still invited stop seeing "quer jogar" (hub: cancel;
        local network: hangup, the same as a "no" from this side)."""
        fr = self.friends_store()
        if not fr:
            return
        cl = self.cloud()
        for seat in list(getattr(lb, "invited", []) or []):
            f = fr.data["friends"].get(seat.get("fid")) or {}
            try:
                if seat.get("invite") and cl:
                    cl.invite_cancel(seat["invite"])
                elif f.get("host"):
                    friends_post(f["host"], "/friends/hangup", {"id": fr.me["id"]})
            except Exception:  # noqa: BLE001 - it expires on its own anyway
                pass

    def act_games(self, action: str) -> bool:
        if self.g_wait is not None and self.g_wait.asks and action in ("ok", "back"):
            self.answer_own(self.g_wait, self.g_wait.asks[0], action == "ok")
            return True
        if self.g_wait is not None:
            if action == "y":
                self.screen, self.lm_sel = "lmore", (0 if self.online_friends_n() else 1)
                self.dirty = True
                return True
            if action == "back":
                threading.Thread(target=self.close_lobby, args=(False,), daemon=True).start()
                self.g_wait, self.dirty = None, True
            elif action == "ok" and self.g_wait.can_start():  # only the host starts
                return not self.close_lobby(True)
            elif action == "ok":
                miss = lobby_mod.seats_needed(self.g_wait.seated, self.g_wait.need)
                self.notify(lobby_mod.lobby_missing(miss), BAD)
            self.dirty = True
            return True
        view = self.game_view()
        n = len(view)
        self.g_sel = min(self.g_sel, max(0, n - 1))
        g = view[self.g_sel] if n else None
        self.dirty = True
        if self.g_sys_pick is not None:  # X: the console chooser
            rows = self.system_counts()
            if action == "up":
                self.g_sys_pick = (self.g_sys_pick - 1) % len(rows)
            elif action == "down":
                self.g_sys_pick = (self.g_sys_pick + 1) % len(rows)
            elif action == "ok":
                self.g_sys = rows[self.g_sys_pick % len(rows)][0]
                self.g_sys_pick = None
                self.g_sel = self.g_top = 0
            elif action in ("back", "x"):
                self.g_sys_pick = None
            return True
        if self.g_edit is not None:
            self._act_search(action)
            return True
        if self.g_menu is not None:
            opts = self.game_options(g)
            self.g_menu %= len(opts)
            key = opts[self.g_menu][0]
            if action == "up":
                self.g_menu = (self.g_menu - 1) % len(opts)
            elif action == "down":
                self.g_menu = (self.g_menu + 1) % len(opts)
            elif action in ("back", "x", "start"):
                self.g_menu = None
            elif action == "ok" and key == "sys":   # the console chooser, from Ajustes
                self.g_menu = None
                rows = self.system_counts()
                self.g_sys_pick = next((i for i, r in enumerate(rows) if r[0] == self.g_sys), 0)
            elif key == "players" and action in ("ok", "left", "right"):
                # automatic -> 1 -> 2 -> 3 -> 4 -> automatic
                steps = [0, 1, 2, 3, 4]
                cur = g["players"] if g["source"] == "voce" else 0
                i = steps.index(cur) if cur in steps else 0
                self.set_game(g, players=steps[(i + (-1 if action == "left" else 1)) % len(steps)])
            elif action in ("ok", "left", "right") and key == "hide":
                self.set_game(g, hidden=not g["hidden"])
                if g["hidden"] and not self.g_all:   # it left the list: nothing to adjust here now
                    self.g_menu = None
            elif action in ("ok", "left", "right") and key == "pause":
                # while this game runs the server stops the picture and the sound (gamepause.py)
                self.set_game(g, pause=not g.get("pause"))
            elif action in ("ok", "left", "right") and key == "all":
                self.g_all = not self.g_all
                self.g_sel = self.g_top = 0
                self.g_menu = None
            elif action == "ok" and key == "rescan":
                self.g_menu = None
                self.scan_games(force=True)
            elif action in ("ok", "left", "right") and key == "music":
                self.set_lobby_music(not self.lobby_music())
            elif action in ("ok", "left", "right") and key == "opening":
                self.set_opening_music(not self.opening_music())
            return True
        if action == "up" and n:
            self.g_sel = (self.g_sel - 1) % n
        elif action == "down" and n:
            self.g_sel = (self.g_sel + 1) % n
        elif action in ("left", "right"):
            self.g_filter = (self.g_filter + (-1 if action == "left" else 1)) % len(GAME_FILTERS)
            self.g_sel = self.g_top = 0
        elif action in ("tab_prev", "tab_next"):
            self._jump_letter(view, -1 if action == "tab_prev" else 1)
        elif action == "y":
            self.g_edit = 0
        elif action == "ok" and g and not self.j_mode:
            return self.open_play(g)
        elif action in ("ok", "x", "start"):   # X (blue): Ajustes; START does the same
            self.g_menu, self.g_menu_off = 0, 0
        elif action == "back":
            if self.g_query:
                self.g_query = ""
                self.g_sel = self.g_top = 0
            else:
                self.screen = "together" if self.j_mode else "main"
        return True

    # -- A on a game: how to play it (gamemenu.py) ------------------------------------------
    def invite_rows(self) -> list:
        """Invites waiting for an answer: [(key, text)] with key "call:<fid>"."""
        fr = self.friends_store()
        if not fr:
            return []
        out = []
        from ..friends import LINK_TEXT
        for fid, cl in (fr.data.get("calls") or {}).items():
            game = (cl.get("game") or {}).get("name") or ""
            nick = cl.get("nick", "Amigo")
            # the invite says how it will be, before anyone picks it
            how = (LINK_TEXT.get(self.f_match.get(fid), "conferindo…") if cl.get("link")
                   else f"vendo a tela de {nick}")
            name = game.split(" (")[0].split(" [")[0] if game else "jogar"   # no region tags
            out.append(("call:" + fid, f"{nick}: {name} · {how}"))
        return out

    def invites_value(self) -> str:
        n = len(self.invite_rows())
        return str(n) if n else ""

    def online_friends_n(self) -> int:
        return sum(1 for _fid, _n, p in self.online_friends() if p == "online")

    def open_play(self, g) -> bool:
        """A on a game: one player opens it now; more players choose how to play first."""
        top = min(int(g.get("players") or 0), 4)
        if top < 2 and not gamemenu.visit_path(g):
            return self._play_solo(g)
        if g.get("source") == "melhorias" and not gamemenu.visit_path(g):
            return self._play_solo(g)   # 3DS wireless: each one opens it on their own console
        self.gp_game, self.screen, self.dirty = g, "gplay", True
        self.gp_sel = 1 if self.online_friends_n() else 0
        return True

    def _play_solo(self, g) -> bool:
        if self.demo or not library.can_launch():
            self.notify("Abrir jogos daqui só funciona no ArchR", BAD)
            return True
        self.j_mode, self.g_wait, self.launch = None, None, g
        return False

    def _act_gplay(self, action: str) -> bool:
        g = self.gp_game
        cards = gamemenu.play_cards(g)
        n = len(cards)
        if action == "up":
            self.gp_sel = (self.gp_sel - 1) % n
        elif action == "down":
            self.gp_sel = (self.gp_sel + 1) % n
        elif action == "back":
            self.screen = "games"
        elif action in ("x", "start"):   # the game's Ajustes, over the list
            self.screen, self.g_menu = "games", 0
        elif action == "ok" and g is not None:
            key = cards[self.gp_sel % n]["key"]
            self.screen = "games"
            if key == "solo":
                return self._play_solo(g)
            if key == "visit":
                return self._play_solo(dict(g, path=gamemenu.visit_path(g)))
            if key == "cable":
                self._cable(g)
                return True
            if key == "link":
                self.j_mode = None
                self._room_link(g)
                return True
            if key == "code" and self.demo:
                self.open_lobby(g, min(int(g.get("players") or 2), 4))
                self._start_code()
                return True
            self.j_mode = key
            try:
                if self.try_launch(g):
                    return False
            finally:
                self.j_mode = None   # the friends' list (jpick) only needs j_game
        return True

    def _cable(self, g) -> None:
        """Game Boy / GBA link cable with a friend (each one on their own console)."""
        fr = self.friends_store()
        if not fr or not fr.data.get("friends"):
            self.notify("Jogar pela rede é com um amigo. Adicione um na aba Amigos.", BAD)
            return
        self.g_menu = None
        self.f_link = (g, 0)
        self.screen = "flink"

    def _share_bg(self, sh: dict, fn) -> None:
        """Run fn for the link/code screen off the UI loop. Its outcome is shown on that screen
        (never a stuck "Ligando…"): any failure becomes sh["error"]."""
        def work():
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                sh["error"] = f"Não deu certo agora ({str(e)[:60] or type(e).__name__}). Tente de novo."
            finally:
                sh.pop("busy", None)
                self.dirty = True
        threading.Thread(target=work, daemon=True).start()

    def _start_code(self) -> None:
        """Show the 6-letter code for someone nearby, making a new one when there is none."""
        sh = self.share = {"kind": "code", "busy": "gerando código…"}
        self.screen = "share"
        if self.q_code:
            sh.pop("busy")
            return

        def work():
            if self.demo:
                self.q_code = "KX7P2M"
                return
            if not self.cloud():
                sh["error"] = "O servidor de partidas não está configurado neste console."
                return
            try:
                ok, msg = self._quick_host()
            except OSError:
                sh["error"] = "Sem conexão com o servidor de partidas. Confira a internet e tente de novo."
                return
            if not ok:
                sh["error"] = msg
        self._share_bg(sh, work)

    def _room_link(self, g=None) -> None:
        """Turn the online room on here (if it is off), open the lobby of g (when given) and
        show the link + PIN to send. Leaving the screen before it is ready opens no lobby."""
        fs = self.funnel_st or {}
        sh = self.share = {"kind": "link", "g": g}
        self.screen = "share"
        if fs.get("state") in ("missing", "off", "login"):
            sh["error"] = "A Sala por link usa o Tailscale, que ainda não está conectado neste console."
            sh["fix"] = "qr"
            self.check_funnel()
            return
        sh["busy"] = "Ligando a Sala…"

        def work():
            if self.demo:
                sh.update(url="https://r36s.tail1a2b3.ts.net/#sala=Qx7v2mPa", pin="4821")
            else:
                if not self.st.get("running"):
                    ok, msg = self.ctl.start()
                    if not ok:
                        sh["error"] = msg
                        return
                f = self.funnel()
                if not f:
                    sh["error"] = "A Sala está desligada na configuração do ScreenBridge."
                    return
                st = f.status()
                if not st.get("on"):
                    st = f.set(True)
                self.funnel_st = st
                if not st.get("on"):
                    if st.get("approve"):
                        sh["error"], sh["fix"] = "Falta liberar o Funnel na sua conta Tailscale.", "qr"
                    else:
                        sh["error"] = (st.get("error") or "O Tailscale não ligou a Sala").splitlines()[0][:80]
                    return
                r = self.ctl.room_invite()
                if not r.get("ok"):
                    sh["error"] = r.get("error") or "A Sala ligou, mas não deu o link agora."
                    return
                sh.update(url=r["url"], pin=r.get("pin", ""))
            if g is not None and self.g_wait is None and self.share is sh and self.screen == "share":
                self.open_lobby(g, min(int(g.get("players") or 2), 4))
        self._share_bg(sh, work)

    def _act_lmore(self, action: str) -> bool:
        n = len(gamemenu.MORE)
        lb = self.g_wait
        if action == "up":
            self.lm_sel = (self.lm_sel - 1) % n
        elif action == "down":
            self.lm_sel = (self.lm_sel + 1) % n
        elif action == "back" or lb is None:
            self.screen = "games"
        elif action == "ok":
            key = gamemenu.MORE[self.lm_sel]["key"]
            if key == "friends":
                self.j_game, self.j_marks, self.j_psel = lb.game, set(), 0
                self.screen = "jpick"
                threading.Thread(target=self._presence, daemon=True).start()
            elif key == "link":
                self._room_link()
            else:
                self._start_code()
        return True

    def _act_share(self, action: str) -> bool:
        """Every way in comes from Jogos multiplayer (A on a game, or a lobby): back goes there.
        With an error, A tries again or opens the page that fixes it."""
        sh = self.share or {}
        if action == "ok" and sh.get("error") and sh.get("fix") == "qr":
            self.screen, self.room_inv = "qr", None
            self.qr_page = len(self.qr_pages()) - 1   # the room page (Tailscale)
            self.check_funnel()
        elif action == "ok" and sh.get("error"):
            if sh.get("kind") == "code":
                self._start_code()
            else:
                self._room_link(sh.get("g"))
        elif action in ("back", "ok") and not sh.get("busy"):
            self.screen = "games"
        elif action == "back":   # leaving while it works: it finishes, but opens no lobby
            self.screen = "games"
        return True

    def _act_join(self, action: str) -> bool:
        if action in ("up", "down"):
            self.jn_sel = 1 - self.jn_sel
        elif action == "back":
            self.screen = "main"
        elif action == "ok" and self.jn_sel == 0:
            self._open_fedit("match", "")
        elif action == "ok" and not self.invite_rows():
            self.notify("Nenhum convite agora. Quando um amigo te chamar, aparece aqui.", MUTED)
        elif action == "ok":
            self.screen, self.ji_sel = "jinv", 0
        return True

    def _act_jinv(self, action: str) -> bool:
        rows = self.invite_rows()
        n = len(rows)
        if action == "back":
            self.screen = "join"
        elif action in ("up", "down") and n:
            self.ji_sel = (self.ji_sel + (1 if action == "down" else -1)) % n
        elif action in ("ok", "y") and n:
            key = rows[self.ji_sel % n][0]
            self.screen = "main"
            self._act_friends(key, action)
            if self.screen == "main" and action == "y":
                self.screen = "jinv" if len(self.invite_rows()) else "join"
        return True

    def _gm_pal(self) -> dict:
        return {k: globals()[k] for k in ("BG", "PANEL", "LINE", "TEXT", "MUTED", "ACCENT")}

    def _draw_gm(self, c: Canvas) -> None:
        P = self._gm_pal()
        if self.screen == "gplay":
            g = self.gp_game or {}
            t = self.gp_thumbs.get(g.get("image") or "", P["BG"])
            gamemenu.draw_play(c, g, self.gp_sel, P, t.rows if t else None, self.online_friends_n(), draw_hint)
        elif self.screen == "lmore":
            gamemenu.draw_more(c, self.lm_sel, P, self.online_friends_n(), draw_hint)
        elif self.screen == "join":
            gamemenu.draw_join(c, self.jn_sel, P, len(self.invite_rows()), draw_hint)
        elif self.screen == "jinv":
            self._draw_jinv(c, P)
        elif self.screen == "fnear":
            self._draw_fnear(c, P)
        elif self.screen == "flist":
            self._draw_flist(c, P)
        elif self.screen in ("fall", "fprof", "fpic", "fme"):
            getattr(self, "_draw_" + self.screen)(c, P)
        else:
            self._draw_share(c, P)

    def _draw_share(self, c: Canvas, P: dict) -> None:
        sh = self.share or {}
        where = "lobby" if self.g_wait is not None else "jogos"
        hint = f"A ou B voltar para {'o lobby' if where == 'lobby' else 'os jogos'}"
        title = "Alguém do seu lado" if sh.get("kind") == "code" else "Sala por link"
        if sh.get("error"):
            lines = together.wrap(sh["error"], 16, 560, 3)
            if sh.get("fix") == "qr":
                lines += ["", "A página Sala (em QR code e endereço) mostra como conectar."]
                hint = "A abrir a página Sala   B voltar"
            else:
                hint = "A tentar de novo   B voltar"
            gamemenu.draw_share(c, P, title, "Não deu agora", lines, None, draw_hint, hint)
            return
        if sh.get("busy"):
            gamemenu.draw_share(c, P, title, "", [sh["busy"]], None, draw_hint, "B voltar")
            return
        if sh.get("kind") == "code":
            gamemenu.draw_share(c, P, title, self.q_code or "",
                                ["No console da pessoa: Início, Entrar numa partida, Digitar código.",
                                 "Vale por 10 minutos. Quando ela entrar, aparece no lobby."], None, draw_hint, hint)
            return
        if not sh.get("url"):
            gamemenu.draw_share(c, P, title, "", ["Ligando a Sala…"], None, draw_hint, "B voltar")
            return
        url = sh["url"]
        shown = url.replace("https://", "")
        gamemenu.draw_share(c, P, "Sala por link", f"PIN {sh.get('pin', '')}",
                            [shown, "Mande o link e o PIN. Quem abrir joga pelo navegador."],
                            QrCode(url).modules, draw_hint, hint)

    def _draw_jinv(self, c: Canvas, P: dict) -> None:
        rows = self.invite_rows()

        def paint():
            c.fill(P["BG"])
            c.text(20, 14, "Convites recebidos", 20, P["TEXT"], P["BG"])
            if not rows:
                c.text(320, 200, "Nenhum convite agora.", 16, P["MUTED"], P["BG"], align="center")
            gamemenu.footer(c, P, draw_hint,
                            "Cima/Baixo Escolher   A Entrar   Y Recusar   B Voltar" if rows else "B Voltar")
        gamemenu._chrome(c, ("jinv", bool(rows), gamemenu._pal(P)), paint)
        for i, (_key, text) in enumerate(rows[:7]):
            c.blit(20, 56 + i * 52, gamemenu.row_rows(text, i == self.ji_sel % max(1, len(rows)), P))

    # -- "Jogar junto" ------------------------------------------------------------------------
    def _act_together(self, action: str) -> None:
        n = len(together.CARDS)
        if action == "up":
            self.j_sel = (self.j_sel - 1) % n
        elif action == "down":
            self.j_sel = (self.j_sel + 1) % n
        elif action == "back":
            self.screen, self.j_mode = "main", None
        elif action == "y":
            self._open_fedit("match", "")
        elif action == "ok":
            self.j_mode = together.CARDS[self.j_sel]["key"]
            self.open_games()
            self.notify("Escolha o jogo", ACCENT)

    def online_friends(self) -> list:
        """[(id, nick, presence)] online first: whom the host can invite."""
        fr = self.friends_store()
        if not fr:
            return []
        rows = [(fid, f.get("nick", "Amigo"), self.f_pres.get(fid, "?")) for fid, f in fr.data["friends"].items()]
        return sorted(rows, key=lambda r: (r[2] != "online", r[1].lower()))

    def _act_jpick(self, action: str) -> None:
        rows = self.online_friends()
        n = len(rows)
        if action == "up" and n:
            self.j_psel = (self.j_psel - 1) % n
        elif action == "down" and n:
            self.j_psel = (self.j_psel + 1) % n
        elif action == "back":
            self.screen = "games"
        elif action == "ok" and n:
            fid = rows[self.j_psel % n][0]
            self.j_marks.symmetric_difference_update({fid})
        elif action == "y":
            if not self.j_marks:
                self.notify("Marque pelo menos um amigo com A", BAD)
                return
            g, top = self.j_game, min(int(self.j_game.get("players") or 2), 4)
            nicks = {fid: nick for fid, nick, _p in rows}
            marks = [fid for fid in nicks if fid in self.j_marks][:top - 1]
            self.screen = "games"
            now = time.time()
            new = [{"fid": fid, "nick": nicks[fid], "t": now, "state": "convidado…"} for fid in marks]
            if self.g_wait is not None and self.g_wait.game is g:   # "Chamar mais gente" in a lobby
                have = {i["fid"] for i in self.g_wait.invited}
                self.g_wait.invited += [i for i in new if i["fid"] not in have]
                self.g_wait.snap_key = None
                marks = [i["fid"] for i in new if i["fid"] not in have]
            else:
                self.open_lobby(g, top)
                self.g_wait.invited = new
            fr = self.friends_store()
            with fr.edit() as d:  # answers from an earlier invitation do not count
                for fid in marks:
                    d.setdefault("replies", {}).pop(fid, None)
            game = {"name": g.get("name"), "system": g.get("system")}
            for fid in marks:
                threading.Thread(target=self._invite_friend, args=(fid, game), daemon=True).start()

    def _guest_wants(self, lb, call: dict) -> None:
        """A guest of this lobby asked to bring its own friend: invite them in its name."""
        fid, nick, via = call.get("friend"), call.get("nick") or "Amigo", call.get("via")
        if not fid or not via or not self.cloud():
            return
        if any(i.get("fid") == fid for i in lb.invited) or len(lb.invited) >= 8:   # more watch
            return
        lb.invited.append({"fid": fid, "nick": nick, "t": time.time(), "state": f"chamado por {call.get('by')}…"})
        lb.snap_key = None
        self.notify(f"{call.get('by') or 'Seu amigo'} chamou {nick}", ACCENT)
        game = {"name": lb.game.get("name"), "system": lb.game.get("system")}
        threading.Thread(target=self._invite_cloud_friend, args=(fid, {"nick": nick}, game, via),
                         daemon=True).start()
        self.dirty = True

    def _invite_friend(self, fid: str, game: dict) -> None:
        fr = self.friends_store()
        f = (fr.data["friends"].get(fid) if fr else None) or {}
        if f.get("cloud") and self.cloud():
            self._invite_cloud_friend(fid, f, game)
            return
        ok, msg = self._call_friend(fid, game)
        if not ok:
            self.notify(msg, BAD)
            self._set_invite(fid, None)

    def _invite_cloud_friend(self, fid: str, f: dict, game: dict, via: str = "") -> None:
        """Invite through the hub, valid 10 min. A "yes" on Telegram shows at once; the friend's
        console then joins and its buttons come through the hub as a player."""
        cl = self.cloud()
        try:
            r = cl.invite(fid, game=game, ttl=600, via=via)
        except Exception as e:  # noqa: BLE001
            self.notify(f"Não deu para chamar {f.get('nick', 'Amigo')}: {e}", BAD)
            self._set_invite(fid, None)
            return
        inv = r["invite"]
        for seat in (self.g_wait.invited if self.g_wait else []):
            if seat["fid"] == fid:
                seat["invite"] = inv          # closing the lobby cancels it
        if r.get("telegram"):
            self._set_invite(fid, "avisado no Telegram…")
        key = self.friends_store().make_key(fid, guest_nick=f.get("nick", "") if via else "")

        def check():
            st = cl.invite_status(inv)
            if st.get("telegram") == "yes" and not st.get("session"):
                self._set_invite(fid, "aceitou, abrindo…")
            ans = st.get("answer")
            if ans and ans != "yes":
                self._set_invite(fid, None)
                if ans == "no":
                    self.notify(f"{f.get('nick', 'Amigo')} recusou", MUTED)
            return st.get("session") or ("no" if ans and ans != "yes" else None)
        self._host_session(check, key, f.get("nick", "Amigo"), 600.0)

    def _netplay_accept(self, fid: str, nick: str, host: str, game: dict, reply: bool = True) -> None:
        """Guest of a netplay: say yes, wait in a small screen until the host starts from the
        lobby (its RetroArch listens), then open our own copy connected to it."""
        fr = self.friends_store()
        me = fr.me
        if reply:
            threading.Thread(target=lambda: friends_post(host, "/friends/reply", {"id": me["id"], "ok": True}),
                             daemon=True).start()
        wait = self.np_wait = {"fid": fid, "nick": nick, "host": host, "game": game, "t": time.monotonic()}
        self.screen = "npwait"
        fr.add_history([fid], game)

        gs, gn = game.get("system", ""), game.get("name", "")
        cable = netplay.cable_ok(gs, gn)

        def run():
            # the cable: the host's Gambatte listens one port up; netplay: RetroArch's own port
            if netplay.wait_for_host(host, port=netplay.cable_port(gs, gn) if cable else netplay.PORT, limit=600.0,
                                     stop=lambda: self.np_wait is not wait):
                self.launch = game
                nick = me.get("nick") or "ScreenBridge"
                self.launch_extra = (netplay.cable_client_args(host, nick, system=gs, name=gn) if cable
                                     else netplay.client_args(host, nick, system=game.get("system", "")))
                self.np_go = True
            elif self.np_wait is wait:
                self.np_wait, self.screen = None, "main"
                self.notify(f"{nick} não começou o jogo a tempo", MUTED)
            self.dirty = True
        threading.Thread(target=run, daemon=True).start()

    def _set_invite(self, fid: str, state) -> None:
        lb = self.g_wait
        if lb is None:
            return
        keep = []
        for inv in lb.invited:
            if inv["fid"] == fid:
                if state is None:
                    continue
                inv["state"] = state
            keep.append(inv)
        lb.invited = keep
        lb.snap_key = None
        self.dirty = True

    def invite_tick(self) -> None:
        """Invited friends: accepted, refused (seat freed), arrived (now a person) or expired."""
        lb = self.g_wait
        if lb is None or not lb.invited:
            return
        fr = self.friends_store()
        try:
            replies = (fr.reload() if fr else {}).get("replies", {})
        except OSError:
            return
        here = {(p.get("nick") or "").lower() for p in lb.people}
        now = time.time()
        for inv in list(lb.invited):
            r = replies.get(inv["fid"])
            if inv.get("netplay"):
                if now - inv["t"] > 600:
                    self._set_invite(inv["fid"], None)
                elif r and r.get("t", 0) >= inv["t"] - 5 and not inv.get("ready"):
                    if r.get("ok"):
                        inv["ready"] = True
                        self._set_invite(inv["fid"], "pronto pela rede")
                    else:
                        self._set_invite(inv["fid"], None)
                        self.notify(f"{inv['nick']} recusou", MUTED)
                continue
            if inv["nick"].lower() in here or now - inv["t"] > 600:
                self._set_invite(inv["fid"], None)
            elif r and r.get("t", 0) >= inv["t"] - 5:
                if r.get("ok"):
                    if inv["state"] != "aceitou, abrindo…":
                        self._set_invite(inv["fid"], "aceitou, abrindo…")
                else:
                    self._set_invite(inv["fid"], None)
                    self.notify(f"{inv['nick']} recusou", MUTED)

    def set_game(self, g, players=None, hidden=None, pause=None):
        """The user's own choice for one game, kept in config/games.json."""
        self._games_rev = self.__dict__.get("_games_rev", 0) + 1
        if not self.demo:
            try:
                library.save_override(g["path"], players=players, hidden=hidden, pause=pause)
            except OSError as e:
                self.notify(f"Não deu para salvar: {e.strerror or e}", BAD)
                return
        if pause is not None:
            g["pause"] = pause
            self.notify("Enquanto este jogo rodar, o ScreenBridge pausa imagem e som" if pause
                        else "O ScreenBridge não pausa mais neste jogo", OK)
        if hidden is not None:
            g["hidden"] = hidden
            self.notify("Fora da lista (volta em X, Mostrar todos os jogos)" if hidden
                        else "De volta na lista", OK)
        if players is not None:
            if players:
                g["players"], g["source"] = players, "voce"
                self.notify(f"{g['name']}: {players} jogador(es)", OK)
            else:
                self.notify("Jogadores: automático", OK)
                self.scan_games(force=False)  # the automatic count comes back with the scan

    def _draw_games(self, c: Canvas):
        name = GAME_FILTERS[self.g_filter % len(GAME_FILTERS)][0]
        view = self.game_view()
        chip = f"< {name} · {len(view)} >"
        c.text(W - 16, 68, chip, 16, ACCENT, BG, align="right")
        head = f"{len(view)} jogo" + ("" if len(view) == 1 else "s")
        if self.g_sys is not None:
            head += " · " + SYSTEM_LABELS.get(self.g_sys, self.g_sys.upper())
        if self.g_all:
            head += " · todos"
        if self.games_scanning:
            head += " · procurando…"
        hw = c.text(16, 62, head, 20, TEXT, BG, max_w=W - 48 - font(16).width(chip))
        if self.g_query or self.g_edit is not None:  # the search sits next to the count, not over the list
            c.text(16 + hw + 10, 66, "· buscando: " + (self.g_query or "…"), 16, ACCENT, BG,
                   max_w=max(40, W - 58 - hw - font(16).width(chip)))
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
        if getattr(self, "_rows_off", False):
            return  # painting the chrome snapshot: the rows come on top, every frame
        self._draw_game_rows(c, view)
        self._draw_game_overlays(c, view)

    def _draw_game_overlays(self, c: Canvas, view: list) -> None:
        n = len(view)
        if self.g_menu is not None:
            self._draw_game_menu(c, view[self.g_sel] if n else None)
        if self.g_edit is not None:
            self._draw_letters(c, H - GAME_FOOT - 48)
        if self.g_sys_pick is not None:
            self._draw_sys_pick(c)
        letter, until = self.g_jump
        if letter and time.monotonic() < until:
            c.round_rect(W // 2 - 44, H // 2 - 50, 88, 88, ACCENT, 18)
            text_mid(c, W // 2, H // 2 - 6, letter, 30, DARK, ACCENT, align="center")

    def _draw_game_rows(self, c: Canvas, view: list) -> None:
        n = len(view)
        self.g_sel = min(self.g_sel, max(0, n - 1))
        if self.g_sel < self.g_top:
            self.g_top = self.g_sel
        elif self.g_sel >= self.g_top + GAME_ROWS:
            self.g_top = self.g_sel - GAME_ROWS + 1
        y = GAME_Y0
        f20, f16 = font(20), font(16)
        for slot, i in enumerate(range(self.g_top, min(n, self.g_top + GAME_ROWS))):
            g = view[i]
            sel = i == self.g_sel
            bg = PANEL if sel else BG
            # 0.2.25: the row's card, its pill and its letters are cached pieces copied in
            # (stamps on a flat colour), so moving the selection costs a few slices, not
            # thousands of blended pixels
            c.blit(0, y, self._game_row_bg(slot, sel))
            cy = y + (GAME_ROWH - 4 - COVER_H) // 2
            t = self.thumbs.get(g.get("image") or "", bg)
            if t:
                c.blit(30, cy, t.rows)
            else:
                c.blit(30, cy, self._game_row_piece("cover", LINE, bg, COVER_W, COVER_H, 6))
                c.stamp(30 + COVER_W // 2, cy + COVER_H // 2 - 10, (g["name"][:1] or "?").upper(), 20, MUTED, LINE,
                        align="center")
            x = 30 + COVER_W + 14
            badge = (f"{g['players']}P" if g["players"] else "?") + (" · outro console" if g["link"] else "")
            bw = f16.width(badge) + 16
            room = W - x - bw - 44
            c.stamp(x, y + 5, f20.fit(g["name"], room), 20, TEXT if not g["hidden"] else MUTED, bg)
            sub = SYSTEM_LABELS.get(g["system"], g["system"].upper()) + "  ·  " + SOURCE_LABELS.get(g["source"], "")
            if g["hidden"]:
                sub += "  ·  fora da lista"
            c.stamp(x, y + 30, f16.fit(sub, room), 16, MUTED, bg)
            pill = ACCENT if g["players"] >= 2 else LINE
            c.blit(W - 32 - bw, y + 14, self._game_row_piece(badge, pill, bg, bw, 26, 13,
                                                             DARK if g["players"] >= 2 else MUTED))
            y += GAME_ROWH
        if self.g_top > 0:
            arrow(c, W // 2, GAME_Y0 - 8, MUTED, up=True)
        if self.g_top + GAME_ROWS < n:
            arrow(c, W - 22, GAME_Y0 + GAME_ROWS * GAME_ROWH - 2, MUTED, up=False)

    def _game_row_bg(self, slot: int, sel: bool) -> list:
        """The rounded card of one row of the list, on the wallpaper, as rows to copy."""
        key = ("row", slot, sel, BG, PANEL, ACCENT)
        cache = self.__dict__.setdefault("_row_cache", {})
        rows = cache.get(key)
        if rows is None:
            if len(cache) > 64:
                cache.clear()
            t = Canvas(W, H)
            t.wallpaper(BG, ACCENT)
            y = GAME_Y0 + slot * GAME_ROWH
            t.round_rect(16, y, W - 32, GAME_ROWH - 4, PANEL if sel else BG, 10)
            if sel:
                t.round_rect(16, y, 5, GAME_ROWH - 4, ACCENT, 2)
            rows = [bytes(t.buf[(y + r) * t.pitch:(y + r + 1) * t.pitch]) for r in range(GAME_ROWH - 4)]
            cache[key] = rows
        return rows

    def _game_row_piece(self, label: str, fill, bg, w: int, h: int, r: int, fg=None) -> list:
        """A pill (or the empty cover) with its label, on the row's flat colour."""
        key = ("piece", label, fill, bg, w, h, r, fg)
        cache = self.__dict__.setdefault("_row_cache", {})
        rows = cache.get(key)
        if rows is None:
            if len(cache) > 64:
                cache.clear()
            t = Canvas(w, h)
            t.fill(bg)
            t.round_rect(0, 0, w, h, fill, r)
            if fg is not None:
                text_mid(t, w // 2, h // 2, label, 16, fg, fill, align="center")
            rows = [bytes(t.buf[y * t.pitch:(y + 1) * t.pitch]) for y in range(h)]
            cache[key] = rows
        return rows

    def _draw_ingameask(self, c: Canvas) -> None:
        c.text(W // 2, 150, "Mostrar convites dentro do jogo?", 20, TEXT, BG, max_w=W - 40, align="center")
        c.text(W // 2, 196, "Num jogo do RetroArch, aparece uma linha quando um amigo chama.", 16, MUTED, BG,
               max_w=W - 40, align="center")
        c.text(W // 2, 222, "A porta que o RetroArch usa fica fechada para os outros aparelhos.", 16, MUTED, BG,
               max_w=W - 40, align="center")
        c.text(W // 2, 260, "Dá para desligar depois em Amigos.", 16, MUTED, BG, max_w=W - 40, align="center")

    def _draw_showask(self, c: Canvas) -> None:
        c.text(W // 2, 160, "Mostrar o que você está jogando?", 20, TEXT, BG, max_w=W - 40, align="center")
        c.text(W // 2, 210, "Seus amigos veem o nome e o console do jogo aberto,", 16, MUTED, BG,
               max_w=W - 40, align="center")
        c.text(W // 2, 234, "por exemplo: jogando Contra (NES).", 16, MUTED, BG, max_w=W - 40, align="center")
        c.text(W // 2, 272, "Dá para mudar depois em Amigos.", 16, MUTED, BG, max_w=W - 40, align="center")

    def _draw_npwait_lobby(self, c: Canvas) -> None:
        w = self.np_wait or {}
        fr = self.friends_store()
        me = (fr.me if fr else {}) or {}
        f = ((fr.data.get("friends") or {}).get(w.get("fid")) if fr else None) or {}
        pal = {k: globals()[k] for k in ("BG", "PANEL", "LINE", "TEXT", "MUTED", "ACCENT", "OK", "BAD")}
        game = w.get("game") or {}
        host = {"nick": w.get("nick") or "Amigo", "face": str(f.get("avatar") or ""), "fid": w.get("fid") or ""}
        mine = {"nick": me.get("nick") or "Você", "face": str(me.get("avatar") or ""), "fid": ""}
        lobby_mod.paint_npwait(c, pal, game, host, mine, netplay.cable_ok(game.get("system"), game.get("name", "")),
                               self.faces,
                               draw_hint, draw_button, text_mid)

    def _draw_npwait(self, c: Canvas) -> None:
        w = self.np_wait or {}
        game = (w.get("game") or {}).get("name") or "o jogo"
        dots = "." * (int(time.monotonic() * 2) % 4)
        c.text(W // 2, 150, game, 30, TEXT, BG, max_w=W - 40, align="center")
        c.text(W // 2, 206, f"Esperando {w.get('nick', 'seu amigo')} começar" + dots, 20, ACCENT, BG,
               max_w=W - 40, align="center")
        c.text(W // 2, 250, "Vocês têm a mesma cópia: cada um joga no próprio console.", 16, MUTED, BG,
               max_w=W - 40, align="center")
        c.text(W // 2, 274, "O jogo abre sozinho quando o lobby dele começar.", 16, MUTED, BG,
               max_w=W - 40, align="center")

    def _draw_tglink(self, c: Canvas) -> None:
        c.text(24, 62, "Avisos no Telegram", 20, TEXT, BG)
        c.text(24, 90, "Receba no Telegram os convites e os pedidos de amizade, e responda por lá.", 14, MUTED, BG,
               max_w=W - 48)
        if self.tg_url:
            c.qr(W // 2 - 110, 118, 220, QrCode(self.tg_url).modules)
        c.text(W // 2, 348, "Aponte a câmera do celular e toque em \"Ativar avisos\" no Telegram.", 16, TEXT, BG,
               max_w=W - 32, align="center")
        c.text(W // 2, 374, "O link vale 10 minutos. Para parar: mande /parar ao bot.", 14, MUTED, BG,
               max_w=W - 32, align="center")
        c.text(W // 2, 396, self.tg_url, 14, ACCENT, BG, max_w=W - 32, align="center")

    def _draw_jpick(self, c: Canvas) -> None:
        g = self.j_game or {}
        c.text(24, 62, "Convidar amigos", 20, TEXT, BG)
        top = min(int(g.get("players") or 2), 4)
        c.text(24, 90, f"{g.get('name', 'Jogo')} · até {top - 1} amigo" + ("s" if top > 2 else "")
               + " · marque e aperte Y", 14, MUTED, BG, max_w=W - 48)
        rows = self.online_friends()
        if not rows:
            c.text(W // 2, 200, "Você ainda não tem amigos no ScreenBridge.", 16, MUTED, BG, align="center")
            c.text(W // 2, 226, "Adicione em Amigos com o código deles.", 14, MUTED, BG, align="center")
            return
        if getattr(self, "_rows_off", False):
            return  # painting the chrome snapshot: the rows come on top, every frame
        self._draw_jpick_rows(c, rows)

    def _draw_jpick_rows(self, c: Canvas, rows: list) -> None:
        for i, (fid, nick, pres) in enumerate(rows[:7]):
            c.blit(0, 120 + i * 44, self._jpick_row(i, nick, pres, i == self.j_psel % len(rows), fid in self.j_marks))

    def _jpick_row(self, slot: int, nick: str, pres: str, sel: bool, marked: bool) -> list:
        """One friend's line on the wallpaper, painted once and copied after that."""
        key = ("jpick", slot, nick, pres, sel, marked, BG, PANEL, ACCENT, TEXT, MUTED, LINE, OK)
        cache = self.__dict__.setdefault("_jpick_cache", {})
        rows = cache.get(key)
        if rows is None:
            if len(cache) > 48:
                cache.clear()
            t = Canvas(W, H)
            t.wallpaper(BG, ACCENT)
            y = 120 + slot * 44
            bg = PANEL if sel else BG
            t.round_rect(16, y, W - 32, 40, bg, 10)
            if sel:
                t.round_rect(16, y, 5, 40, together.PINK, 2)
            box = OK if marked else LINE
            t.round_rect(32, y + 10, 20, 20, box, 5)
            if marked:
                text_mid(t, 42, y + 20, "✓", 16, DARK, box, align="center")
            t.text(64, y + 8, nick, 16, TEXT, bg, max_w=360)
            label = {"online": "online", "away": "fora agora", "off": "desligado"}.get(pres, "…")
            t.text(W - 32, y + 10, label, 14, OK if pres == "online" else MUTED, bg, align="right")
            rows = [bytes(t.buf[(y + r) * t.pitch:(y + r + 1) * t.pitch]) for r in range(40)]
            cache[key] = rows
        return rows

    def _draw_jpick_fast(self, c: Canvas) -> None:
        """Top bar, title and footer change only with the game, the theme or the friends: one
        copy of them, then the friends' lines (cached) on top."""
        rows = self.online_friends()
        fr = self.friends_store()
        me = fr.me if fr else {}
        g = self.j_game or {}
        key = (BG, PANEL, ACCENT, TEXT, bool(self.st.get("running")), g.get("name"), g.get("players"), bool(rows),
               id(fr), str(me.get("avatar") or ""), me.get("nick"))
        snap = self.__dict__.get("_jpick_snap")
        if snap is None or snap[0] != key:
            saved = (self.toast, self.busy)
            self._rows_off, self.toast, self.busy = True, ("", 0.0, None), False
            try:
                self._draw_full(c)
            finally:
                self._rows_off = False
                self.toast, self.busy = saved
            self._jpick_snap = (key, bytes(c.buf))
        else:
            c.buf[:] = snap[1]
        if rows:
            self._draw_jpick_rows(c, rows)

    def _draw_letters(self, c: Canvas, y: int, idx: int | None = None) -> None:
        """The letter strip of the editor: the chosen one in a pill, its neighbours around."""
        idx = self.g_edit if idx is None else idx
        n = len(ED_CHARS)
        c.round_rect(16, y, W - 32, 40, PANEL, 12)
        cx = W // 2
        cur = ED_CHARS[idx]
        label = {"pronto": "pronto", " ": "espaço"}.get(cur, cur)
        pw = max(32, font(20).width(label) + 18)
        for side in (-1, 1):
            x = cx + side * (pw // 2 + 8)
            for k in range(1, 8):
                ch = ED_CHARS[(idx + side * k) % n]
                if len(ch) != 1 or ch == " ":
                    ch = "·"
                xx = x + side * (k - 1) * 34 + side * 12
                if 24 < xx < W - 24:
                    text_mid(c, xx, y + 20, ch, 16, MUTED, PANEL, align="center")
        c.round_rect(cx - pw // 2, y + 4, pw, 32, ACCENT, 10)
        text_mid(c, cx, y + 20, label, 20, DARK, ACCENT, align="center")

    def _draw_sys_pick(self, c: Canvas, part: str = "all") -> None:
        """X: consoles with their game count, in the style of the Tema/Qualidade chooser."""
        rows = self.system_counts()
        self.g_sys_pick %= len(rows)
        rowh, shown = 40, 8
        bw = 400
        bh = 56 + rowh * min(shown, len(rows))
        bx, by = (W - bw) // 2, max(64, (H - 36 - bh) // 2 + 10)
        if part != "rows":  # the box (part="box" is cached while the dialog is open)
            c.round_rect(bx - 2, by - 2, bw + 4, bh + 4, LINE, 14)
            c.round_rect(bx, by, bw, bh, PANEL, 12)
            c.stamp(bx + bw // 2, by + 12, "Console", 20, TEXT, PANEL, align="center")
            if part == "box":
                return
        top = max(0, min(self.g_sys_pick - shown // 2, len(rows) - shown))
        y = by + 48
        for i in range(top, min(len(rows), top + shown)):
            key, label, count = rows[i]
            sel = i == self.g_sys_pick
            bg = ACCENT if sel else PANEL
            if sel:
                c.round_rect(bx + 12, y, bw - 24, rowh - 4, ACCENT, 8)
            cy = y + (rowh - 4) / 2
            stamp_mid(c, bx + 26, cy, label, 16, DARK if sel else (ACCENT if key == self.g_sys else TEXT), bg,
                     max_w=bw - 120)
            stamp_mid(c, bx + bw - 26, cy, str(count), 16, DARK if sel else MUTED, bg, align="right")
            y += rowh
        if top > 0:
            arrow(c, bx + bw - 30, by + 24, MUTED, up=True)
        if top + shown < len(rows):
            arrow(c, bx + bw - 30, by + bh - 10, MUTED, up=False)

    def _game_menu_layout(self, g):
        """START's box: where it is and how far its content is scrolled, so it always fits the
        screen (more rows than fit: the selected one stays in view, arrows show there is more)."""
        groups = self.game_option_groups(g)
        n = sum(len(rows) for _h, rows in groups)
        self.g_menu %= n
        bw, rowh, headh = 440, 40, 28
        items, y, i = [], 0, 0          # (kind, y in the content, ...)
        for gi, (head, rows) in enumerate(groups):
            if gi:
                y += 6
                items.append(("line", y - 4))
            items.append(("head", y, head))
            y += headh
            for key, label, value in rows:
                items.append(("row", y, i, key, label, value))
                y += rowh
                i += 1
        full = y
        bh = min(64 + full, GAME_MENU_MAX_H)   # more rows than fit: it scrolls
        avail = bh - 64
        bx, by = (W - bw) // 2, (H - bh) // 2   # centred on the whole screen, clear of both edges
        off = int(getattr(self, "g_menu_off", 0) or 0)
        for it in items:
            if it[0] == "row" and it[2] == self.g_menu:
                top = it[1]
                # its group's heading too, when it is the group's first row
                if any(o[0] == "head" and o[1] + headh == top for o in items):
                    top -= headh
                if top < off:
                    off = top
                elif it[1] + rowh > off + avail:
                    off = it[1] + rowh - avail
        off = max(0, min(off, full - avail))
        self.g_menu_off = off
        return groups, items, (bx, by, bw, bh, rowh, headh, off, avail, full)

    def _draw_game_menu(self, c: Canvas, g, part: str = "all"):
        """START: "Ajustes", settings only, in groups with a small heading each (Este jogo /
        Lista de jogos / Som). part "box" = panel, title and headings; "rows" = the rows only."""
        _groups, items, (bx, by, bw, bh, rowh, headh, off, avail, full) = self._game_menu_layout(g)
        if part != "rows":
            c.round_rect(bx - 2, by - 2, bw + 4, bh + 4, LINE, 14)
            c.round_rect(bx, by, bw, bh, PANEL, 12)
            c.stamp(bx + bw // 2, by + 10, font(20).fit("Ajustes", bw - 32), 20, TEXT, PANEL, align="center")
            if g:
                c.stamp(bx + bw // 2, by + 36, font(14).fit(g["name"], bw - 40), 14, MUTED, PANEL, align="center")
            if off > 0:
                arrow(c, bx + bw - 22, by + 22, MUTED, up=True)
            if off + avail < full:
                arrow(c, bx + bw - 22, by + bh - 8, MUTED, up=False)
        y0 = by + 58 - off
        for it in items:
            kind, y = it[0], it[1]
            h = rowh if kind == "row" else headh if kind == "head" else 1
            if y < off or y + h > off + avail:
                continue                      # out of view
            if kind == "line" and part != "rows":
                c.rect(bx + 20, y0 + y, bw - 40, 1, LINE)
            elif kind == "head" and part != "rows":
                stamp_mid(c, bx + 26, y0 + y + headh / 2, it[2].upper(), 14, ACCENT, PANEL)
            elif kind == "row" and part != "box":
                _k, yy, i, key, label, value = it
                sel = i == self.g_menu
                bg = ACCENT if sel else PANEL
                c.round_rect(bx + 12, y0 + yy, bw - 24, rowh - 4, bg, 8)
                cy = y0 + yy + (rowh - 4) / 2
                stamp_mid(c, bx + 26, cy, label, 16, DARK if sel else TEXT, bg, max_w=bw - 190)
                if value:
                    shown = ("< " + value + " >") if sel and key in ("players", "all", "hide", "pause") else value
                    stamp_mid(c, bx + bw - 26, cy, shown, 16, DARK if sel else ACCENT, bg, align="right")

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
        self.diag_log = recent_log()
        self.diag_top = max(0, len(self.diag_log) - DIAG_LOG_ROWS)  # the newest lines first in view
        self.dirty = True

    # -- drawing ---------------------------------------------------------------------
    def remote_note(self) -> str:
        """Someone works on this console from afar (remote_note.py): checked once a second."""
        now = time.monotonic()
        if now - getattr(self, "_rn_t", 0.0) >= 1.0:
            self._rn_t = now
            from ..remote_note import read
            text = "" if self.demo else read()
            if text != getattr(self, "_rn", ""):
                self._rn = text
                self.dirty = True
        return getattr(self, "_rn", "")

    def draw(self, c: Canvas):
        self._draw_screen(c)
        if self.banner_on():
            self._draw_banner(c)
        elif getattr(self, "_rn", ""):
            self._draw_remote_note(c, self._rn)

    def _draw_remote_note(self, c: Canvas, text: str) -> None:
        """A thin bar on the screen's top edge: this console is being used from afar right now.
        Thin and at the very top, so it covers no card, list or button of the screen under it."""
        bg, fg = (243, 199, 92), (26, 16, 32)
        c.rect(0, 0, W, 20, bg)
        f = font(14)
        t = f.fit(text, W - 40)
        x = (W - f.width(t) - 14) // 2
        c.round_rect(x, 7, 6, 6, fg, 3)
        c.text(x + 14, 2, t, 14, fg, bg)

    def _draw_banner(self, c: Canvas) -> None:
        """Slides down from the top; A entra, B agora não (the console's own button pictures)."""
        b = self.banner
        e = self._ease(b["t0"], 0.22)
        h, top = 64, 10
        y = int(-h + (h + top) * e)
        x, w = 24, W - 48
        c.round_rect(x, y, w, h, TOAST, 14)
        c.rect(x + 14, y + 14, 4, h - 28, ACCENT)
        # the two buttons measured from the right edge, so "agora não" never leaves the box
        from .button_data import ICONS
        f16 = font(16)
        aw, bw = ICONS["A"][0], ICONS["B"][0]
        group = aw + 6 + f16.width("entrar") + 16 + bw + 6 + f16.width("agora não")
        bx = x + w - 16 - group
        c.text(x + 30, y + 10, b["nick"], 20, TEXT, TOAST, max_w=bx - x - 44)
        c.text(x + 30, y + 36, b["text"], 16, MUTED, TOAST, max_w=bx - x - 44)
        draw_button(c, bx + aw // 2, y + h // 2, "A", TOAST)
        tx = bx + aw + 6
        c.text(tx, y + h // 2 - 9, "entrar", 16, TEXT, TOAST)
        bx2 = tx + f16.width("entrar") + 16
        draw_button(c, bx2 + bw // 2, y + h // 2, "B", TOAST)
        c.text(bx2 + bw + 6, y + h // 2 - 9, "agora não", 16, MUTED, TOAST)
        if e < 1 or time.monotonic() + 0.5 > b["until"]:
            self.dirty = True

    def _draw_screen(self, c: Canvas):
        guest = self.screen == "padmode" and self.padmode is not None and self.padmode.in_lobby
        npw = self.screen == "npwait" and self.np_wait is not None
        if guest or npw or (self.screen == "games" and self.g_wait is not None):
            if npw:     # a friend's lobby, playing on this console with its own game
                self._draw_npwait_lobby(c)
            elif guest:   # a friend's lobby: the whole screen, like the owner's
                self._draw_guest_lobby(c, self.padmode)
            else:
                self.g_wait.draw(c, draw_hint, draw_button, text_mid)
                if self.g_wait.asks:
                    lobby_mod.draw_ask(c, self.g_wait.asks[0], self.g_wait.pal, text_mid, draw_hint, wrap)
            msg, until, col = self.toast
            if msg and time.monotonic() < until:
                f = font(16)
                w = f.width(msg) + 32
                c.round_rect((W - w) // 2, H - 92, w, 34, TOAST, 17)
                text_mid(c, W // 2, H - 75, msg, 16, col, TOAST, align="center")
            return
        if self.screen in ("gplay", "lmore", "share", "join", "jinv", "fnear", "flist", "fall", "fprof", "fpic", "fme"):
            self._draw_gm(c)
            self._draw_toast(c)
            return
        if self._games_plain():
            self._draw_games_fast(c)
            return
        if self.screen == "jpick" and self._quiet():
            self._draw_jpick_fast(c)
            return
        if self.screen == "pick" and self.pick == "theme" and self._quiet():
            key = self._pick_key()
            frames = self.__dict__.setdefault("_pick_frames", {})
            if key in frames:
                c.buf[:] = frames[key]
            else:
                self._draw_full(c)
                frames[key] = bytes(c.buf)
            return
        if self.screen == "together" and self._quiet():
            # three cards that only change with the choice: one painted frame per card, then copies
            key = self._jj_key(self.j_sel)
            cache = self.__dict__.setdefault("_jj_frames", {})
            if key not in cache:
                if len(cache) > 6:
                    cache.clear()
                self._draw_full(c)
                cache[key] = bytes(c.buf)
            else:
                c.buf[:] = cache[key]
            return
        if self._can_fast():
            self._draw_fast(c)
        else:
            self._draw_full(c)
        if self.moving():
            self.dirty = True  # keep painting until the pill and the page settle

    def _quiet(self) -> bool:
        """No toast and no busy note over the screen."""
        msg, until, _col = self.toast
        return not self.busy and not (msg and time.monotonic() < until)

    def _games_plain(self) -> bool:
        """The Games list (dialogs, letters and toasts are drawn over the cached chrome)."""
        return self.screen == "games" and self.g_wait is None and self.games is not None

    def _draw_games_fast(self, c: Canvas) -> None:
        """Header, filter chip and footer change only when the filter, the search or the theme
        does: they are painted once into a snapshot, and a frame is that copy plus the rows."""
        view = self.game_view()
        key = self._games_chrome_key(view)
        snaps = self.__dict__.setdefault("_games_snaps", {})
        snap = snaps.get(key)
        if snap is None:
            if len(snaps) > 16:
                snaps.clear()
            self._paint_games_chrome(c)
            snaps[key] = bytes(c.buf)
        else:
            c.buf[:] = snap
        n = len(view)
        dialog = "menu" if self.g_menu is not None else "sys" if self.g_sys_pick is not None else None
        if dialog:  # the rows and the dialog's box do not change while it is open: one copy
            g = view[min(self.g_sel, n - 1)] if n else None
            if dialog == "menu":
                self._game_menu_layout(g)       # the scroll, before the copy's key
            bkey = (key, dialog, self.g_top, self.g_sel, (g or {}).get("path"),
                    len(self.game_options(g)) if dialog == "menu" else len(self.system_counts()),
                    getattr(self, "g_menu_off", 0) if dialog == "menu" else 0)
            base = self.__dict__.get("_games_dialog")
            if base is None or base[0] != bkey:
                self._draw_game_rows(c, view)
                if dialog == "menu":
                    self._draw_game_menu(c, g, "box")
                else:
                    self._draw_sys_pick(c, "box")
                self._games_dialog = (bkey, bytes(c.buf))
            else:
                c.buf[:] = base[1]
            if dialog == "menu":
                self._draw_game_menu(c, g, "rows")
            else:
                self._draw_sys_pick(c, "rows")
        else:
            self._draw_game_rows(c, view)
            self._draw_game_overlays(c, view)
        self._draw_toast(c)

    def _games_chrome_key(self, view: list) -> tuple:
        return (BG, PANEL, ACCENT, TEXT, bool(self.st.get("running")), self.g_filter, self.g_sys, self.g_all,
                self.games_scanning, self.g_query, len(view), id(self.games),
                self.g_menu is not None, self.g_edit is not None, self.g_sys_pick is not None)  # footer hint

    def _paint_games_chrome(self, c: Canvas) -> None:
        """Everything of the Games screen but the rows, dialogs and toasts."""
        saved = (self.toast, self.busy)
        self._rows_off, self.toast, self.busy = True, ("", 0.0, None), False
        try:
            self._draw_full(c)
        finally:
            self._rows_off = False
            self.toast, self.busy = saved

    def _can_fast(self) -> bool:
        """The moving menu can be copied instead of repainted. A toast still needs the full draw."""
        if self.screen != "main" or not self.moving() or self.busy:
            return False
        msg, until, _col = self.toast
        return not (msg and time.monotonic() < until)

    def _draw_full(self, c: Canvas):
        c.wallpaper(BG, ACCENT)
        st = self.st
        c.rect(0, 0, W, 56, PANEL)
        c.rect(0, 55, W, 1, LINE)
        c.blit(16, 12, themes.logo_rows(32, LOGO[0], LOGO[1], PANEL))
        # Size 30 is a 42px box with the letters sitting low in it. y=1 puts
        # the ink on the same center as the 32px logo (both at y=28 in the bar).
        c.text(58, 1, "ScreenBridge", 30, TEXT, PANEL)
        on = st["running"]
        label = "● LIGADO" if on else "○ DESLIGADO"
        pw, ph = 130, 28
        pill = PILL_ON if on else PILL_OFF
        py = (56 - ph) // 2
        px = W - pw - 16
        fr = self.friends_store()
        if fr:   # my picture at the right edge, 12 px after the pill
            size = 38
            cx = W - 16 - size // 2
            px = cx - size // 2 - 12 - pw
            me = fr.me
            self.faces.draw(c, cx, 28, str(me.get("avatar") or ""), me.get("nick", "?"), size, PANEL, text_mid, ring=OK)
        c.round_rect(px, py, pw, ph, pill, ph // 2)
        text_mid(c, px + pw // 2, py + ph / 2, label, 16, OK if on else MUTED, pill, align="center")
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
        elif self.screen == "melhorias":
            self._draw_mel(c)
        elif self.screen == "mel3ds":
            self._draw_mel3(c)
        elif self.screen == "together":
            together.draw(c, self.j_sel, {k: globals()[k] for k in ("BG", "PANEL", "LINE", "TEXT", "MUTED")},
                          draw_button)
        elif self.screen == "jpick":
            self._draw_jpick(c)
        elif self.screen == "tglink":
            self._draw_tglink(c)
        elif self.screen == "npwait":
            self._draw_npwait(c)
        elif self.screen == "showask":
            self._draw_showask(c)
        elif self.screen == "ingameask":
            self._draw_ingameask(c)
        elif self.screen == "fopts":
            self._draw_fopts(c)
        elif self.screen == "pick":
            self._draw_pick(c)
        elif self.screen == "fedit":
            self._draw_fedit(c)
        elif self.screen == "chat":
            self._draw_chat(c)
        elif self.screen == "creply":
            self._draw_creply(c)
        elif self.screen == "flink":
            self._draw_flink(c)
        elif self.screen == "flinkinfo":
            self._draw_flinkinfo(c)
        elif self.screen == "padmode":
            self._draw_padmode(c)
        else:
            self._draw_main(c)
        # footer
        foot = GAME_FOOT if self.screen == "games" else 36
        c.rect(0, H - foot, W, foot, PANEL)
        c.rect(0, H - foot, W, 1, LINE)
        hint = "A ou B voltar"
        if self.screen == "main":
            hint = "Cima/Baixo escolher   A abrir   L1/R1 abas   SELECT sair"
        if self.screen == "pick":
            hint = ("Cima/Baixo tema   Esq/Dir claro/escuro   A usar   B voltar" if self.pick == "theme"
                    else "Cima/Baixo escolher   A usar   B voltar")
        if self.screen in ("conn", "pin"):
            hint = "Cima/Baixo escolher   A usar   B voltar"
        if self.screen == "diag":
            hint = "Cima/Baixo rolar registros   B voltar"
        if self.on_friends_tab():
            key = (self.items() or [("", "", "")])[min(self.sel, max(0, len(self.items()) - 1))][0]
            if key.startswith("friend:"):
                hint = "Cima/Baixo escolher   A chamar para jogar   Y tirar   L1/R1 abas"
            elif key.startswith(("inc:", "call:")):
                hint = "Cima/Baixo escolher   A aceitar   Y recusar   L1/R1 abas"
            elif key in ("f_calls", "f_reqs"):
                hint = "Cima/Baixo escolher   A ver todos   L1/R1 abas"
            elif key == "f_all":
                hint = "Cima/Baixo escolher   A ver amigos   L1/R1 abas"
            elif key == "f_code":
                hint = "Cima/Baixo escolher   A gerar outro código   L1/R1 abas"
            elif key == "q":
                hint = "Cima/Baixo escolher   A criar código   Y entrar com código   L1/R1 abas"
            elif key == "f_me":
                hint = "Cima/Baixo escolher   A meu perfil   L1/R1 abas"
        if self.screen == "fedit":
            hint = "Esq/Dir letra   A pôr   Y apagar   B cancelar"
        if self.screen == "chat":
            hint = "Cima/Baixo rolar   A responder   B voltar"
        if self.screen == "creply":
            hint = "Cima/Baixo escolher   A enviar   B voltar"
        if self.screen == "flink":
            hint = "Cima/Baixo amigo   A chamar   B voltar"
        if self.screen == "flinkinfo":
            hint = "A jogar recebendo a imagem   B voltar" if not self.f_info_page else "A entendi   B voltar"
        if self.screen == "padmode":
            hint = "SELECT segure para sair"
        if self.screen == "qr" and len(self.qr_pages()) > 1:
            on_room = self.qr_pages()[self.qr_page % len(self.qr_pages())][0] == ROOM_PAGE
            ready = (self.funnel_st or {}).get("state", "ready") == "ready"
            hint = ("Cima/Baixo escolher   A " + ("ligar/desligar   Y desligar sozinha" if ready else "conectar")
                    + "   B voltar"
                    if on_room else "Cima/Baixo escolher   B voltar")
        if self.screen == "devices":
            kind = self._dev_kind()
            if kind == "live":
                hint = "Cima/Baixo escolher   A desconectar   B voltar   SELECT sair"
            elif kind == "clear":
                hint = "Cima/Baixo escolher   A apagar tentativas   B voltar   SELECT sair"
            else:
                hint = "Cima/Baixo rolar   B voltar   SELECT sair"
        if self.screen == "games":
            if self.g_sys_pick is not None:
                hint = "Cima/Baixo console   A escolher   B voltar"
            elif self.g_edit is not None:
                hint = "Esq/Dir letra   A pôr   Y apagar   B limpar"
            elif self.g_menu is not None:
                hint = "Cima/Baixo escolher   Esq/Dir mudar   A usar   B fechar"
            else:
                hint = "Cima/Baixo jogo   Esq/Dir filtro   L1/R1 letra   X ajustes   Y buscar   A jogar"
        if self.screen == "together":
            hint = "Cima/Baixo escolher   A continuar   B voltar"
        elif self.screen == "jpick":
            hint = "Cima/Baixo amigo   A marcar   Y convidar   B voltar"
        elif self.screen == "tglink":
            hint = "B voltar"
        elif self.screen == "npwait":
            hint = "B desistir"
        elif self.screen in ("showask", "ingameask"):
            hint = "A sim   B não"
        elif self.screen == "fopts":
            hint = "A mudar   B voltar"
        if self.screen == "melhorias":
            hint = self._mel_hint()
        if self.screen == "mel3ds":
            hint = "Cima/Baixo escolher   A preparar   B voltar"
        if self.screen == "update":
            hint = {"available": "A atualizar agora   B voltar", "running": "Não desligue o console",
                    "done": "Não desligue o console"}.get(self.upd["state"], "A verificar de novo   B voltar")
        draw_hint(c, hint, H - foot // 2, PANEL, MUTED, gap=10 if self.screen == "games" else 18,
                  small=self.screen == "games")
        self._draw_toast(c)

    def _draw_toast(self, c: Canvas) -> None:
        msg, until, col = self.toast
        if self.busy:
            msg, until, col = "Aguarde…", time.monotonic() + 1, ACCENT
        if msg and time.monotonic() < until:
            c.round_rect(40, H - 84, W - 80, 38, TOAST, 10)
            text_mid(c, W // 2, H - 84 + 19, msg, 16, col, TOAST, max_w=W - 100, align="center")

    def _ease(self, t0: float, dur: float = ANIM) -> float:
        if t0 <= 0:
            return 1.0
        t = (time.monotonic() - t0) / dur
        if t >= 1:
            return 1.0
        if t <= 0:
            return 0.0
        return 1 - (1 - t) ** 3

    def _unit_pos(self, origin: float, target: int, t0: float) -> float:
        e = self._ease(t0)
        if e >= 1:
            return float(target)
        return origin + (target - origin) * e

    def moving(self) -> bool:
        """A pill or a page slide still has frames left. The main menu and the lobby animate."""
        if self.screen == "games" and self.g_wait is not None:
            return self.g_wait.moving()
        if self.screen == "melhorias":
            m = self.mel
            return m is not None and ((bool(m.slide) and self._ease(m.slide["t0"]) < 1) or m.fading(time.monotonic()))
        if self.screen != "main":
            return False
        if self._ease(self.tab_t0) < 1 or self._ease(self.sel_t0) < 1:
            return True
        return bool(self.slide) and self._ease(self.slide["t0"]) < 1

    def _change_tab(self, direction: int) -> None:
        old, old_sel = self.tab, self.sel
        visual = self._unit_pos(self.tab_from, old, self.tab_t0)
        new = (old + direction) % len(TABS)
        wrapped = (direction > 0 and new < old) or (direction < 0 and new > old)
        now = time.monotonic()
        self.tab = new
        self.tab_from = float(new - direction) if wrapped else visual
        self._take_chrome(face=False)  # normally baked ahead (prebake); before the slide starts: a full draw ends any slide
        self.slide = {"from": old, "to": new, "t0": now, "dir": direction, "sel": old_sel}
        self._bake_slide()  # the slow paint happens once, then the slide itself is copies
        now = time.monotonic()
        self.tab_t0 = now
        self.slide["t0"] = now
        self.sel = 0
        self.sel_from = 0.0
        self.sel_t0 = 0.0

    def _nudge_sel(self, direction: int, n: int) -> None:
        if n <= 0:
            return
        visual = self._unit_pos(self.sel_from, self.sel, self.sel_t0)
        old = self.sel
        new = (old + direction) % n
        wrapped = (direction > 0 and new < old) or (direction < 0 and new > old)
        self.sel = new
        self.sel_from = float(new - direction) if wrapped else visual
        if self.screen == "main":
            self._take_chrome(face=True)  # normally baked ahead; never inside the clock
        self.sel_t0 = time.monotonic()

    def _sheet(self, key: str, w: int, h: int) -> Canvas:
        c = self._sheets.get(key)
        if c is None or c.w != w or c.h != h:
            c = Canvas(w, h)
            self._sheets[key] = c
        return c

    def _swatch(self, c, x, y, w, h, appearance, name, selected) -> None:
        """A small card in that theme's own colours: background, panel and accent."""
        p = themes.palette(appearance, name)
        if selected:
            c.round_rect(x - 3, y - 3, w + 6, h + 6, p["ACCENT"], 12)
        c.round_rect(x, y, w, h, p["BG"], 10)
        if appearance == "light":
            # a light panel is white on white: show the theme's own gradient (logo colours) instead
            # diagonal, from the accent lightened ~35% to the deepest logo colour darkened ~20%,
            # so the change of colour shows even at this size
            c.blit(x + 8, y + 8, _light_swatch(name, w // 2, h - 16))
        else:
            c.round_rect(x + 8, y + 8, w // 2, h - 16, p["PANEL"], 6)
            c.round_rect(x + 8, y + h - 16, 28, 8, p["ACCENT"], 4)
        text_mid(c, x + w - 10, y + h / 2, "Escuro" if appearance == "dark" else "Claro",
                 16, p["TEXT"], p["BG"], align="right")

    def _draw_pick(self, c: Canvas) -> None:
        if self.pick == "preset":
            c.text(24, 68, "Qualidade", 20, TEXT, BG)
            choices = self._preset_choices()
            y, rowh = 102, 64
            for i, name in enumerate(choices):
                if i == self.pick_i % len(choices):
                    t = 0.18 if sum(PANEL) > 500 else 0.36
                    c.round_rect(16, y, W - 32, rowh - 8, mix(PANEL, ACCENT, t), 12)
                title, detail = PRESET_HELP.get(name, (SHORT.get(name, name), ""))
                c.text(32, y + 6, title, 20, TEXT, BG, max_w=W - 64)
                c.text(32, y + 32, detail, 16, MUTED, BG, max_w=W - 64)
                y += rowh
            return
        c.text(24, 68, "Tema", 20, TEXT, BG)
        names = list(THEMES)
        y, rowh = 100, 58  # tighter rows, list up: not bottom-heavy
        sw_w, sw_h = 176, 46
        for i, name in enumerate(names):
            on = i == self.pick_i % len(names)
            text_mid(c, 24, y + rowh / 2, THEMES[name], 16, ACCENT if on else TEXT, BG)
            for side, appearance in enumerate(("dark", "light")):
                self._swatch(c, 168 + side * (sw_w + 14), y + (rowh - sw_h) // 2,
                             sw_w, sw_h, appearance, name, on and side == self.pick_side)
            y += rowh

    def _rail(self):
        """Side rail geometry. The four tabs sit in a tight block between L1 and R1."""
        x0, w, top, bottom = 12, 132, 66, 432
        slot_h, pill_h = 48, 40
        l1, r1 = top + 22, bottom - 22
        inner_top, inner_bot = l1 + 18, r1 - 18
        block = len(TABS) * slot_h
        slot_y = inner_top + (inner_bot - inner_top - block) / 2
        return x0, w, top, bottom, slot_y, slot_h, pill_h

    def _sheet_geom(self):
        sx, sy, sw, sh = 152, 66, W - 12 - 152, 366
        inset = 10
        ix, iy, iw, ih = sx + inset, sy + inset, sw - 2 * inset, sh - 2 * inset
        return sx, sy, sw, sh, ix, iy, iw, ih, (ix, iy, iw, ih)

    def _draw_tabs(self, c: Canvas):
        """Side rail. The accent pill eases between tabs instead of jumping."""
        x0, w, top, bottom, _slot_y, _slot_h, _pill_h = self._rail()
        c.round_rect(x0, top, w, bottom - top, PANEL, 16)
        cx = x0 + w // 2
        draw_button(c, cx, top + 22, "L1", PANEL)
        draw_button(c, cx, bottom - 22, "R1", PANEL)
        self._draw_tab_face(c)

    def _draw_tab_face(self, c: Canvas):
        x0, w, _top, _bottom, slot_y, slot_h, pill_h = self._rail()
        pos = self._unit_pos(self.tab_from, self.tab, self.tab_t0)
        py = slot_y + pos * slot_h + (slot_h - pill_h) / 2
        c.round_rect(x0 + 8, int(round(py)), w - 16, pill_h, ACCENT, 12)
        fh = font(16).height
        for i, (name, _keys) in enumerate(TABS):
            y = slot_y + i * slot_h
            on = abs(i - pos) < 0.55
            col = DARK if on else MUTED
            _tab_icon(c, x0 + 16, y + (slot_h - 16) // 2, TAB_ICONS[i], col, ACCENT if on else PANEL)
            cy = y + slot_h / 2
            top = cy - ink_mid(16, name)
            # Letters fully on the pill or fully on the rail can be a cached blit.
            # A label the pill is crossing still blends, so it does not gain a square.
            if top >= py + 1 and top + fh <= py + pill_h - 1:
                c.stamp(x0 + 38, int(round(top)), name, 16, col, ACCENT, align="left")
            elif top + fh <= py or top >= py + pill_h:
                c.stamp(x0 + 38, int(round(top)), name, 16, col, PANEL, align="left")
            else:
                text_mid(c, x0 + 38, cy, name, 16, col, col, max_w=w - 54)

    def _chrome_sig(self, face: bool):
        return (face, self.tab, bool(self.st.get("running")), BG, PANEL, ACCENT, TEXT, MUTED, OK, DARK)

    def _take_chrome(self, face: bool) -> Canvas:
        """Wallpaper, header, footer and the rail. `face` also bakes the settled tab pill."""
        key = self._chrome_sig(face)
        hit = self._chromes.get(key)
        if hit is not None:
            return hit
        c = Canvas(W, H)
        self._draw_full(c)
        if not face:
            # Cover the pill and the labels. The fast frame draws them on top.
            x0, w, top, bottom, _sy, _sh, _ph = self._rail()
            c.round_rect(x0, top, w, bottom - top, PANEL, 16)
            cx = x0 + w // 2
            draw_button(c, cx, top + 22, "L1", PANEL)
            draw_button(c, cx, bottom - 22, "R1", PANEL)
        if len(self._chromes) > 10:
            self._chromes.clear()
        self._chromes[key] = c
        return c

    def _prebake_games(self) -> bool:
        """Games list: make the letters of the rows a step away (a page up and down, both as
        the chosen row and not), one row per call, so moving there only copies them."""
        if self.games is None or self.g_wait is not None or self.busy:
            return False
        from .render import _text_rows
        if self.g_menu is None and self.g_edit is None and self.g_sys_pick is None:
            snaps = self.__dict__.setdefault("_games_snaps", {})
            here = self.g_filter
            for f in ((here + 1) % len(GAME_FILTERS), (here - 1) % len(GAME_FILTERS)):
                self.g_filter = f
                try:
                    v = self.game_view()
                    key = self._games_chrome_key(v)
                    if key not in snaps:
                        t = Canvas(W, H)
                        self._paint_games_chrome(t)
                        snaps[key] = bytes(t.buf)
                        return True
                    if self._bake_rows(v, 0, min(len(v), GAME_ROWS)):
                        return True
                finally:
                    self.g_filter = here
            # the footers of the A and X dialogs, so they open without painting the chrome
            for attr in ("g_menu", "g_sys_pick"):
                setattr(self, attr, 0)
                try:
                    key = self._games_chrome_key(self.game_view())
                    if key not in snaps:
                        t = Canvas(W, H)
                        self._paint_games_chrome(t)
                        snaps[key] = bytes(t.buf)
                        return True
                finally:
                    setattr(self, attr, None)
            # the letters of the A dialog of the chosen game, one choice per call
            view = self.game_view()
            if view:
                g = view[min(self.g_sel, len(view) - 1)]
                baked = self.__dict__.setdefault("_menu_baked", set())
                for m in range(len(self.game_options(g))):
                    k = (g.get("path"), m, BG, ACCENT)
                    if k in baked:
                        continue
                    if len(baked) > 400:
                        baked.clear()
                    self.g_menu = m
                    try:
                        self._draw_game_menu(Canvas(W, H), g, "rows")
                    finally:
                        self.g_menu = None
                    baked.add(k)
                    return True
                rows = self.system_counts()
                for m in range(min(len(rows), 12)):
                    k = ("sys", tuple(rows), m, BG, ACCENT)
                    if k in baked:
                        continue
                    self.g_sys_pick = m
                    try:
                        self._draw_sys_pick(Canvas(W, H), "all")
                    finally:
                        self.g_sys_pick = None
                    baked.add(k)
                    return True
        view = self.game_view()
        return self._bake_rows(view, max(0, self.g_top - GAME_ROWS), min(len(view), self.g_top + 2 * GAME_ROWS))

    def _bake_rows(self, view: list, lo: int, hi: int) -> bool:
        """Make the letters of one not yet made row in view[lo:hi]. True if it made one."""
        from .render import _text_rows
        f20, f16 = font(20), font(16)
        x = 30 + COVER_W + 14
        done = self.__dict__.setdefault("_baked", set())
        if len(done) > 4000:
            done.clear()
        for i in range(lo, hi):
            g = view[i]
            k = (g["path"], g["hidden"], g["players"], BG, PANEL)
            if k in done:
                continue
            badge = (f"{g['players']}P" if g["players"] else "?") + (" · outro console" if g["link"] else "")
            room = W - x - (f16.width(badge) + 16) - 44
            sub = SYSTEM_LABELS.get(g["system"], g["system"].upper()) + "  ·  " + SOURCE_LABELS.get(g["source"], "")
            if g["hidden"]:
                sub += "  ·  fora da lista"
            for bg in (PANEL, BG):
                _text_rows(f20.fit(g["name"], room), 20, tuple(TEXT if not g["hidden"] else MUTED), tuple(bg))
                _text_rows(f16.fit(sub, room), 16, tuple(MUTED), tuple(bg))
            done.add(k)
            return True
        return False

    def prebake(self) -> bool:
        """While nothing moves, paint ONE piece the next L1/R1 or up/down will need
        (chrome of this tab and its neighbours, their pages), so the animation is only
        copies. Returns True if it painted something (the main loop then polls again)."""
        if self.screen == "games":
            return self._prebake_games()
        if self.screen == "together" and self._quiet():
            return self._prebake_jj(range(len(together.CARDS)))
        if self.screen in ("gplay", "lmore", "join"):   # the cards the next up/down will copy
            return gamemenu.prebake()
        if self.screen == "pick" and self.pick == "theme" and self._quiet():
            return self._prebake_pick()
        if self.screen != "main" or self.moving() or self.busy or self.slide:
            return False
        _sx, _sy, _sw, _sh, _ix, _iy, iw, ih, _clip = self._sheet_geom()
        here = self.tab
        for tab in (here, (here + 1) % len(TABS), (here - 1) % len(TABS)):
            for face in (True, False):
                if tab == here and self._chrome_sig(face) in self._chromes:
                    continue
                if tab != here:
                    self.tab = tab
                    try:
                        if self._chrome_sig(face) in self._chromes:
                            continue
                    finally:
                        self.tab = here
                saved = (self.tab, self.tab_from, self.tab_t0, self.sel, self.sel_from, self.sel_t0)
                try:
                    self.tab, self.tab_from, self.tab_t0 = tab, float(tab), 0.0
                    self.sel, self.sel_from, self.sel_t0 = 0, 0.0, 0.0
                    self._take_chrome(face)
                finally:
                    self.tab, self.tab_from, self.tab_t0, self.sel, self.sel_from, self.sel_t0 = saved
                return True
            if (self._sheet_sig(tab), iw, ih) not in self._static_sheets:
                self._static_sheet(tab, iw, ih)
                return True
        # the first card of "Jogar junto" (its icons take ~2 s to draw on the console)
        return self._prebake_jj((0,)) if self.tab == 0 and self._quiet() else False

    def _jj_key(self, sel: int) -> tuple:
        return (sel, BG, PANEL, ACCENT, TEXT, bool(self.st.get("running")))

    def _prebake_jj(self, sels) -> bool:
        """Paint one missing frame of "Jogar junto" into its cache. True if it painted."""
        cache = self.__dict__.setdefault("_jj_frames", {})
        for sel in sels:
            if self._jj_key(sel) in cache:
                continue
            saved = (self.screen, self.j_sel)
            try:
                self.screen, self.j_sel = "together", sel
                t = Canvas(W, H)
                self._draw_full(t)
                cache[self._jj_key(sel)] = bytes(t.buf)
            finally:
                self.screen, self.j_sel = saved
            return True
        return False

    def _bake_slide(self, sl=None) -> None:
        sl = sl if sl is not None else self.slide
        if not sl or "a" in sl:
            return
        _sx, _sy, _sw, _sh, _ix, _iy, iw, ih, _clip = self._sheet_geom()
        a, b = Canvas(iw, ih), Canvas(iw, ih)
        self._paint_sheet(a, sl["from"], float(sl["sel"]))
        self._paint_sheet(b, sl["to"], 0.0)
        sl["a"], sl["b"] = a, b

    def _sheet_sig(self, tab: int):
        prev = self.tab
        self.tab = tab
        try:
            items = tuple(self.items())
        finally:
            self.tab = prev
        return (tab, items, PANEL, ACCENT, LINE, TEXT, MUTED, OK)

    def _static_sheet(self, tab: int, w: int, h: int) -> Canvas:
        key = (self._sheet_sig(tab), w, h)
        hit = self._static_sheets.get(key)
        if hit is not None:
            return hit
        c = Canvas(w, h)
        self._paint_static(c, tab)
        if len(self._static_sheets) > 6:
            self._static_sheets.clear()
        self._static_sheets[key] = c
        return c

    def _draw_fast(self, c: Canvas) -> None:
        """One animation frame: copy what stayed still, then move the pill or the page."""
        sl = self.slide  # one snapshot: the full draw below may end the slide meanwhile
        sliding = bool(sl) and self._ease(sl["t0"]) < 1
        chrome = self._take_chrome(face=not sliding)
        c.buf[:] = chrome.buf
        _sx, _sy, _sw, _sh, ix, iy, iw, ih, clip = self._sheet_geom()
        if sliding:
            self._draw_tab_face(c)
            self._bake_slide(sl)
            shift = int(round(self._ease(sl["t0"]) * iw))
            if sl["dir"] > 0:
                c.blit_box(ix - shift, iy, sl["a"], clip=clip)
                c.blit_box(ix + iw - shift, iy, sl["b"], clip=clip)
            else:
                c.blit_box(ix + shift, iy, sl["a"], clip=clip)
                c.blit_box(ix - iw + shift, iy, sl["b"], clip=clip)
            return
        base = self._static_sheet(self.tab, iw, ih)
        live = self._sheet("live", iw, ih)
        live.blit_box(0, 0, base)
        self._paint_face(live, self.tab, self._unit_pos(self.sel_from, self.sel, self.sel_t0), fast=True)
        c.blit_box(ix, iy, live, clip=clip)

    def _draw_main(self, c: Canvas):
        """One sheet of rows. L1/R1 slides the page; up/down eases the row highlight."""
        self._draw_tabs(c)
        sx, sy, sw, sh, ix, iy, iw, ih, clip = self._sheet_geom()
        c.round_rect(sx, sy, sw, sh, PANEL, 16)
        slide = self.slide
        if slide and self._ease(slide["t0"]) < 1:
            e = self._ease(slide["t0"])
            shift = int(round(e * iw))
            old_c = self._sheet("out", iw, ih)
            new_c = self._sheet("in", iw, ih)
            self._paint_sheet(old_c, slide["from"], float(slide["sel"]))
            self._paint_sheet(new_c, slide["to"], 0.0)
            if slide["dir"] > 0:
                c.blit_box(ix - shift, iy, old_c, 0, 0, iw, ih, clip)
                c.blit_box(ix + iw - shift, iy, new_c, 0, 0, iw, ih, clip)
            else:
                c.blit_box(ix + shift, iy, old_c, 0, 0, iw, ih, clip)
                c.blit_box(ix - iw + shift, iy, new_c, 0, 0, iw, ih, clip)
        else:
            body = self._sheet("body", iw, ih)
            sel = self._unit_pos(self.sel_from, self.sel, self.sel_t0)
            self._paint_sheet(body, self.tab, sel)
            c.blit_box(ix, iy, body, 0, 0, iw, ih, clip)
            self.slide = None

    def _value_color(self, key: str, value: str):
        if key.startswith("friend:"):
            return OK if value == "online" else MUTED
        if key.startswith(("call:", "inc:")):
            return OK
        if key == "update" and self.upd["state"] == "available":
            return OK
        if key == "devices" and self.pairing.failures:
            return BAD
        if value in ("LIGADA", "Sim"):
            return OK
        if key == "power":
            return MUTED
        return ACCENT

    def _row_layout(self, c: Canvas, tab: int):
        home = TABS[tab % len(TABS)][0] == "Início"
        qr_w = 196 if home else 0
        row_x = 4
        row_w = c.w - 8 - (qr_w + 6 if qr_w else 0)
        return home, qr_w, row_x, row_w, (68 if home else 60)

    def _paint_static(self, c: Canvas, tab: int) -> None:
        """Fill, hairlines and the home QR. The moving highlight is drawn on top."""
        c.fill(PANEL)
        prev = self.tab
        self.tab = tab
        try:
            home, qr_w, row_x, row_w, row_h = self._row_layout(c, tab)
            items = self.items()
            for i in range(1, len(items)):
                c.rect(row_x + 10, i * row_h, row_w - 20, 1, LINE)
            if home:
                self._paint_qr(c, c.w - qr_w, 0, qr_w, c.h)
        finally:
            self.tab = prev

    def _sheet_text(self, c, x, top, text, size, fg, align, max_w, fast, hy, hh, hi) -> int:
        """Glyphs. While a row is sliding, a label fully on the highlight or fully off it
        is a cached blit; one the highlight is crossing still blends."""
        if not text:
            return 0
        if not fast:
            return c.text(x, top, text, size, fg, PANEL, max_w=max_w, align=align)
        shown = font(size).fit(text, max_w) if max_w else text
        bot = top + font(size).height
        if bot <= hy or top >= hy + hh:
            bg = PANEL
        elif top >= hy and bot <= hy + hh:
            bg = hi
        else:
            return c.text(x, top, shown, size, fg, PANEL, align=align)
        return c.stamp(x, int(round(top)), shown, size, fg, bg, align=align)

    def _paint_face(self, c: Canvas, tab: int, sel_pos: float, fast: bool = False) -> None:
        prev = self.tab
        self.tab = tab
        try:
            home, _qr, row_x, row_w, row_h = self._row_layout(c, tab)
            items = self.items()
            hi, hy, hh = PANEL, 0.0, 0.0
            if items:
                t = 0.18 if sum(PANEL) > 500 else 0.36
                hy = sel_pos * row_h + 6
                hh = row_h - 12
                hi = mix(PANEL, ACCENT, t)
                c.round_rect(row_x, int(round(hy)), row_w, int(hh), hi, 12)
            for i, (key, label, value) in enumerate(items):
                y = i * row_h
                vcol = self._value_color(key, value) if value else TEXT
                if home and key in ("join", "msgs"):
                    ltop = int(round(y + row_h / 2 - ink_mid(16, label)))
                    self._sheet_text(c, row_x + 12, ltop, label, 16, TEXT, "left", row_w - 60, fast, hy, hh, hi)
                    if value:
                        bw = max(26, font(16).width(value) + 14)
                        bx, by = row_x + row_w - 14 - bw, int(y + row_h / 2 - 13)
                        c.round_rect(bx, by, bw, 26, gamemenu.PINK, 13)
                        c.text(bx + bw // 2, by + 1, value, 16, gamemenu.CHIP_FG, gamemenu.PINK, align="center")
                elif home:
                    # one line: centred on the chip by its ink; two lines: label over value
                    ltop = y + 12 if value else int(round(y + row_h / 2 - ink_mid(16, label)))
                    self._sheet_text(c, row_x + 12, ltop, label, 16, TEXT, "left", row_w - 24,
                                     fast, hy, hh, hi)
                    if value:
                        self._sheet_text(c, row_x + 12, y + 34, value, 16, vcol, "left", row_w - 24,
                                         fast, hy, hh, hi)
                else:
                    cy = y + row_h / 2
                    vw = 0
                    btn, _, rest = value.partition(" ") if value else ("", "", "")
                    if btn in ("A", "B", "X", "Y") and rest:   # "A aceitar": the red A, then the word
                        top = int(round(cy - ink_mid(16, rest)))
                        vw = self._sheet_text(c, row_x + row_w - 12, top, rest, 16, vcol, "right",
                                              row_w // 2 - 40, fast, hy, hh, hi)
                        on = hy <= cy <= hy + hh
                        bwid = draw_button(c, row_x + row_w - 12 - vw - 6 - 12, int(round(cy)), btn,
                                           hi if on else PANEL, 24)
                        vw += 6 + bwid
                    elif value:
                        top = int(round(cy - ink_mid(16, value)))
                        vw = self._sheet_text(c, row_x + row_w - 12, top, value, 16, vcol, "right",
                                              row_w // 2 - 8, fast, hy, hh, hi)
                    top = int(round(cy - ink_mid(16, label)))
                    self._sheet_text(c, row_x + 12, top, label, 16, TEXT, "left",
                                     row_w - 28 - (vw + 8 if vw else 0), fast, hy, hh, hi)
        finally:
            self.tab = prev

    def _paint_sheet(self, c: Canvas, tab: int, sel_pos: float) -> None:
        """Rows (and the home QR) on a sheet-sized canvas. `sel_pos` may be fractional."""
        self._paint_static(c, tab)
        self._paint_face(c, tab, sel_pos, fast=False)

    def _paint_qr(self, c: Canvas, x: int, y: int, w: int, h: int) -> None:
        st = self.st
        hs = self.hotspot()
        cx = x + w // 2
        q = w - 8

        def lines(pairs, top):
            yy = top
            for text, size, col in pairs:
                c.text(cx, yy, text, size, col, PANEL, max_w=w - 8, align="center")
                yy += size + 8

        def qr_bottom(box_y):
            side = c.qr(x + 4, box_y, q, modules)
            return box_y + (q - side) // 2 + side

        if st["running"] and hs:
            modules = QrCode(hs["qr"]).modules
            lines([("Entre na rede do console:", 16, TEXT), (hs["ssid"], 16, ACCENT),
                   ("senha " + hs["psk"], 16, TEXT), ("depois: QR code e endereço", 16, MUTED)],
                  qr_bottom(y + 4) + 18)
        elif st["running"] and st["urls"]:
            url = st["urls"][0]
            modules = QrCode(url).modules
            tail = ([(f"PIN {self.pairing.pin}", 16, ACCENT)] if self.pairing.enabled
                    else [(f"{st['clients']} conectado(s)", 16, MUTED)])
            lines([("Aponte a câmera do iPad", 16, TEXT), ("ou abra no navegador:", 16, MUTED),
                   (url.replace("http://", ""), 16, ACCENT)] + tail, qr_bottom(y + 4) + 18)
        elif st["running"]:
            c.text(cx, y + h // 2 - 10, "Sem rede Wi-Fi", 16, BAD, PANEL, align="center")
        else:
            lines([("Ligue a transmissão", 16, TEXT), ("para ver o endereço", 16, MUTED),
                   ("e o QR code.", 16, MUTED)], y + h // 2 - 28)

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

    def room_invite_info(self):
        """The online room's invite (link with its token + PIN) for the Sala online page, fetched
        once in the background while the room is open. None while it is coming (or closed)."""
        fs = self.funnel_st or {}
        if not fs.get("on"):
            self.room_inv, self.room_inv_err = None, ""   # closed: the PIN changes, the next one is new
            return None
        inv = getattr(self, "room_inv", None)
        now = time.time()
        if inv and (inv.get("exp") or 0) > now + 600:
            return inv
        if getattr(self, "_inv_busy", False) or now < getattr(self, "_inv_retry", 0):
            return inv
        self._inv_busy = True

        def work():
            try:
                if self.demo:
                    r = {"ok": True, "url": (fs.get("url") or "https://r36s.tail1a2b3.ts.net").rstrip("/") +
                         "/#sala=Qx7v2mPaL9kT3wZ1", "pin": "4821", "exp": time.time() + 86400}
                else:
                    r = self.ctl.room_invite() or {}
                if r.get("ok") and r.get("url"):
                    self.room_inv, self.room_inv_err = r, ""
                else:
                    self.room_inv_err = r.get("error") or "Não deu para criar o convite agora"
                    self._inv_retry = time.time() + 20
            except Exception as e:  # noqa: BLE001
                self.room_inv_err, self._inv_retry = str(e)[:60], time.time() + 20
            finally:
                self._inv_busy, self.dirty = False, True
        threading.Thread(target=work, daemon=True).start()
        return inv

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
                return False, "Libere o Funnel na sua conta Tailscale: leia o QR desta tela"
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
        parts = status_lines(line, W - 48)
        for i, t in enumerate(parts):
            c.text(W // 2, 400 + i * 20, t, 16, col, BG, align="center")

    def _draw_room_card(self, c: Canvas, qx: int, qw: int, top: int, h: int):
        """The online room's switch: big on/off pill, the public address, what A does."""
        fs = self.funnel_st or {}
        on = bool(fs.get("on"))
        cx = qx + qw // 2
        if fs.get("state") in ("missing", "off", "login"):
            self._draw_ts_card(c, fs, cx, qw, top, h)
            return
        if fs.get("approve") and not on and not self.busy:
            self._draw_funnel_approve(c, fs, cx, qw, top, h)
            return
        if on:   # open: the invite to send, as a QR + PIN + link (the bare address lets nobody in)
            label = "Sala na internet"
            pill_w = font(16).width("LIGADA") + 30
            gx = cx - (font(20).width(label) + 12 + pill_w) // 2
            c.text(gx, top + 12, label, 20, TEXT, PANEL)
            px0 = gx + font(20).width(label) + 12
            c.round_rect(px0, top + 14, pill_w, 26, PILL_ON, 13)
            text_mid(c, px0 + pill_w // 2, top + 27, "LIGADA", 16, OK, PILL_ON, align="center")
            inv = self.room_invite_info()
            if inv:
                size = 128
                qy = top + 56
                c.round_rect(cx - size // 2 - 7, qy - 7, size + 14, size + 14, (255, 255, 255), 12)
                c.qr(cx - size // 2, qy, size, QrCode(inv["url"]).modules)
                y = qy + size + 14
                c.text(cx, y, "PIN " + str(inv.get("pin", "")), 30, TEXT, PANEL, align="center")
                y += 42
                link = inv["url"].replace("https://", "")
                head, _, tok = link.partition("#")   # no spaces to wrap on: address, then the token
                for t in ([head, "#" + tok] if tok else [link]):
                    c.text(cx, y, t, 14, ACCENT, PANEL, max_w=qw - 24, align="center")
                    y += 18
            else:
                err = getattr(self, "room_inv_err", "")
                c.text(cx, top + h // 2 - 30, err[:60] if err else "Preparando o convite…", 16,
                       BAD if err else MUTED, PANEL, max_w=qw - 24, align="center")
        else:
            c.text(cx, top + 34, "Sala na internet", 20, TEXT, PANEL, align="center")
            pw, ph = 230, 54
            px0, py0 = cx - pw // 2, top + 76
            c.round_rect(px0, py0, pw, ph, PILL_OFF, ph // 2)
            c.round_rect(px0 + 5, py0 + 5, ph - 10, ph - 10, MUTED, (ph - 10) // 2)
            text_mid(c, (px0 + ph + px0 + pw - 18) // 2, py0 + ph / 2, "DESLIGADA", 20, MUTED, PILL_OFF, align="center")
            for i, t in enumerate(["Fechada: ninguém de fora", "consegue entrar."]):
                c.text(cx, py0 + ph + 30 + i * 26, t, 16, MUTED, PANEL, max_w=qw - 24, align="center")
        if fs.get("error"):
            for i, t in enumerate(wrap(fs["error"].splitlines()[0], 16, qw - 32, 2)):
                c.text(cx, top + h - 92 + i * 22, t, 16, BAD, PANEL, align="center")
        else:
            left, mins = self.room_closing_in(), self.room_auto_off()
            if left is not None and on:
                auto, col = f"Nenhum jogo aberto: desliga em {left // 60}:{left % 60:02d}", ACCENT
            else:
                auto, col = (f"Desliga sozinha {mins} min depois do jogo" if mins
                             else "Não desliga sozinha"), MUTED
            c.text(cx, top + h - 70, auto, 16, col, PANEL, max_w=qw - 24, align="center")
        self._button_line(c, cx, top + h - 30, ("desligar" if on else "ligar") +
                          ("   ·   mande o link e o PIN" if on else ""), qw - 24)

    def _button_line(self, c: Canvas, cx: int, cy: int, text: str, max_w: int, button: str = "A") -> None:
        """The A button's picture, then what it does (centred), instead of "A: ...". """
        from .button_data import ICONS
        iw = ICONS[button][0]
        text = font(16).fit(text, max_w - iw - 8)
        total = iw + 8 + font(16).width(text)
        x = cx - total // 2
        draw_button(c, x + iw // 2, cy, button, PANEL)
        text_mid(c, x + iw + 8, cy, text, 16, MUTED, PANEL)

    def _draw_funnel_approve(self, c: Canvas, fs: dict, cx: int, qw: int, top: int, h: int) -> None:
        """Funnel not allowed in the Tailscale account yet: the link to allow it, as a QR."""
        c.text(cx, top + 14, "Libere o Funnel na sua conta", 20, TEXT, PANEL, align="center")
        size = 168
        x0, y0 = cx - size // 2, top + 56
        c.round_rect(x0 - 10, y0 - 10, size + 20, size + 20, (255, 255, 255), 14)
        c.qr(x0, y0, size, QrCode(fs["approve"]).modules)
        y = y0 + size + 24
        for t in wrap("Leia com o celular, entre na conta e toque em Enable. Depois, ligue a sala de novo.",
                      16, qw - 36, 2):
            c.text(cx, y, t, 16, MUTED, PANEL, align="center")
            y += 22
        self._button_line(c, cx, top + h - 30, "ligar de novo", qw - 24)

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
            verb = "instalar e conectar" if state == "missing" else "conectar"
            from .button_data import ICONS
            icon_w = ICONS["A"][0]
            gap = 12
            total = icon_w + gap + font(20).width(verb)
            bw = min(qw - 36, max(220, total + 36))
            topb = y + 10
            c.round_rect(cx - bw // 2, topb, bw, 46, ACCENT, 23)
            cy = topb + 23
            gx = cx - total // 2
            draw_button(c, gx + icon_w // 2, cy, "A", ACCENT)
            text_mid(c, gx + icon_w + gap, cy, verb, 20, DARK, ACCENT)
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
            text_mid(c, lx + 40, ry + 20, name, 20, DARK if on else TEXT, bg, max_w=lw - 52)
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
        status = status_lines(line, qw - 40)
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
        """(kind, left, right, id). kind "head" | "live" | "row" | "bad" | "muted" | "clear".
        "live" is someone connected now (A disconnects them). "clear" wipes wrong PINs."""
        now = time.time()
        out = []
        viewers = self.st.get("viewers") or []
        out.append(("head", f"Conectados agora ({len(viewers)})", "", ""))
        for v in viewers:
            state = "vendo a tela" if v.get("watching") else "esperando o PIN" if not v.get("pin") else "conectado"
            out.append(("live", f"{v.get('device') or 'Navegador'} · {v.get('ip', '')}",
                        f"desde {when(v.get('since'), now)} · {state}", v.get("id") or ""))
        if not viewers:
            out.append(("muted", "Ninguém vendo a tela agora", "", ""))
        p = self.pairing
        if p.enabled or p.devices:
            devs = p.device_list()
            out.append(("head", f"Entraram com o PIN ({len(devs)})", "", ""))
            for d in devs:
                out.append(("row", f"{d.get('name') or 'Aparelho'} · {d.get('ip', '')}".rstrip(" ·"),
                            f"última vez {when(d.get('last') or d.get('t'), now)}", ""))
            if not devs:
                out.append(("muted", "Nenhum ainda", "", ""))
        fails = p.failures
        out.append(("head", f"Tentativas com PIN errado ({len(fails)})", "", ""))
        for f in fails:
            right = when(f.get("t"), now) + (f" · pausa de {fmt_pause(f['pause'])}" if f.get("pause") else "")
            out.append(("bad", f"{f.get('name') or 'Aparelho'} · {f.get('ip', '')}".rstrip(" ·"), right, ""))
        if not fails:
            out.append(("muted", "Nenhuma" if p.enabled else "Nenhuma (o PIN está desligado)", "", ""))
        elif fails:
            out.append(("clear", "Apagar tentativas com PIN errado", "", ""))
        return out

    def _dev_targets(self, lines=None) -> list:
        lines = self.device_lines() if lines is None else lines
        return [i for i, row in enumerate(lines) if row[0] in ("live", "clear")]

    def _dev_kind(self) -> str:
        lines = self.device_lines()
        targets = self._dev_targets(lines)
        if self.dev_sel not in targets and targets:
            self.dev_sel = targets[0]
        if 0 <= self.dev_sel < len(lines) and lines[self.dev_sel][0] in ("live", "clear"):
            return lines[self.dev_sel][0]
        return ""

    def _act_devices(self, action: str) -> None:
        lines = self.device_lines()
        targets = self._dev_targets(lines)
        if action == "back":
            self.screen = "main"
            return
        if action in ("up", "down"):
            if not targets:
                n = len(lines)
                if action == "up":
                    self.dev_top = max(0, self.dev_top - 1)
                else:
                    self.dev_top = max(0, min(n - DEV_ROWS, self.dev_top + 1))
                return
            if self.dev_sel not in targets:
                self.dev_sel = targets[0]
            else:
                i = targets.index(self.dev_sel)
                self.dev_sel = targets[(i + (1 if action == "down" else -1)) % len(targets)]
            if self.dev_sel < self.dev_top:
                self.dev_top = self.dev_sel
            elif self.dev_sel >= self.dev_top + DEV_ROWS:
                self.dev_top = self.dev_sel - DEV_ROWS + 1
            return
        if action != "ok":
            return
        if targets and self.dev_sel not in targets:
            self.dev_sel = targets[0]
        if not (0 <= self.dev_sel < len(lines)):
            return
        kind = lines[self.dev_sel][0]
        if kind == "live":
            self._disconnect_line(lines[self.dev_sel])
        elif kind == "clear":
            try:
                self.pairing.clear_failures()
                self.notify("Tentativas apagadas", OK)
            except OSError as e:
                self.notify(f"Não deu para salvar: {e.strerror or e}", BAD)

    def _disconnect_line(self, row) -> None:
        """Drop one connected PC/iPad. The page is told not to reconnect by itself."""
        vid, label = row[3], (row[1].split(" · ")[0] or "Aparelho")
        if self.demo or not vid:
            viewers = list(self.st.get("viewers") or [])
            if vid:
                viewers = [v for v in viewers if v.get("id") != vid]
            else:
                viewers = [v for v in viewers
                           if f"{v.get('device') or 'Navegador'} · {v.get('ip', '')}" != row[1]]
            self.st["viewers"] = viewers
            self.notify(f"{label} desconectado", OK)
            return
        self.run_bg(lambda: self.ctl.drop_viewer(vid))

    def _draw_devices(self, c: Canvas):
        c.text(24, 66, "Aparelhos", 20, TEXT, BG)
        lines = self.device_lines()
        targets = self._dev_targets(lines)
        if targets and self.dev_sel not in targets:
            self.dev_sel = targets[0]
        self.dev_top = max(0, min(self.dev_top, max(0, len(lines) - DEV_ROWS)))
        y = 96
        for i, row in enumerate(lines[self.dev_top:self.dev_top + DEV_ROWS], start=self.dev_top):
            kind, left, right = row[0], row[1], row[2]
            sel = i == self.dev_sel and kind in ("live", "clear")
            if sel:
                c.round_rect(12, y, W - 24, DEV_ROWH - 2, PANEL, 8)
                c.round_rect(12, y, 5, DEV_ROWH - 2, ACCENT, 2)
            if kind == "head":
                c.rect(16, y + 26, W - 32, 1, LINE)
                c.text(16, y + 4, left, 16, ACCENT, BG)
            else:
                col = BAD if kind == "bad" else MUTED if kind == "muted" else TEXT
                c.text(28, y + 4, left, 16, col, PANEL if sel else BG, max_w=300)
                if right:
                    c.text(W - 16, y + 4, right, 16, MUTED, PANEL if sel else BG, max_w=W - 350, align="right")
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
            return "Nenhum aparelho chegou ainda. Se o iPad não abre: menu > Conexão > Rede do console", MUTED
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

    # -- Sistema > Melhorias (melhorias.py): one page per improvement, left/right slides ---------
    MEL_X, MEL_Y, MEL_W, MEL_H = 52, 90, 536, 346

    def mel_value(self) -> str:
        if self.demo:
            st = {}
        elif self.mel is not None:
            st = self.mel.st
        else:   # read once: the list is drawn every frame
            st = self.__dict__.get("_mel_st_once")
            if st is None:
                st = self._mel_st_once = mel_mod.found_done(mel_mod.load_state())
        n = sum(1 for it in mel_mod.ITEMS if mel_mod.status(it, st) != "feito")
        return f"{n} para fazer" if n else "Tudo feito"

    def open_melhorias(self) -> None:
        if self.mel is None:
            self.mel = mel_mod.Melhorias(demo=self.demo)
            self.mel.on_ready = self._mel_ready
        self.mel.t_open = time.monotonic()
        self.mel.slide = None
        self._mel_read_games()
        self.screen = "melhorias"
        self.mel.warm()
        if not getattr(self, "_mel_baking", False):   # every page's card ready before L/R
            self._mel_baking = True

            def bake():
                try:
                    for i in range(len(mel_mod.ITEMS)):
                        self._mel_card_cached(i)
                finally:
                    self._mel_baking = False
            threading.Thread(target=bake, daemon=True).start()
        self.dirty = True

    def _mel_ready(self) -> None:
        self.dirty = True

    def _act_mel(self, action: str) -> bool:
        m = self.mel
        n = len(mel_mod.ITEMS)
        if action == "back":
            self.screen = "main"
        elif action in ("left", "right") and n > 1:
            d = 1 if action == "right" else -1
            old = m.page
            m.page = (old + d) % n
            m.slide = {"from": old, "to": m.page, "dir": d, "t0": 0.0}
            self._mel_bake()
            m.slide["t0"] = time.monotonic()
        elif action == "ok" and m.item()["id"] == "3ds-amigos" and (getattr(m, "games3", None) or {}).get("rows"):
            self.mel3_sel, self.mel3_ask = 0, None
            self.screen = "mel3ds"
        elif action == "ok" and not m.has_game() and m.status() == "baixar":
            pass   # nothing to prepare: the page says so
        elif action == "ok":
            stt = m.status()
            if stt == "feito":
                self.notify("Já está feito. Libera de novo quando sair uma versão nova.", MUTED)
            elif m.item()["id"] in mel_mod.PN_ITEMS:
                self._mel_confirm("ok", f"Baixa {prepare3ds.PN_URL.rsplit('/', 1)[1]} "
                                        f"({prepare3ds.PN_SIZE >> 20} MB) do GitHub oficial do Pocket Native. "
                                        "A de novo para começar", self._mel_prepare)
            elif m.item()["id"] in self.MEL_MORE:
                self._mel_confirm("ok", self.MEL_MORE[m.item()["id"]][0] + " A de novo para fazer",
                                  self._mel_more_prepare)
            else:
                self.notify("Preparar ainda não está pronto nesta versão.", MUTED)
        elif action == "y" and m.status() != "baixar":
            if m.item()["id"] in mel_mod.PN_ITEMS:
                self._mel_confirm("y", "Desfaz: tira o Pocket Native 0.7.5; os saves dele ficam guardados. "
                                       "Y de novo para desfazer", self._mel_undo)
            elif m.item()["id"] in self.MEL_MORE:
                self._mel_confirm("y", self.MEL_MORE[m.item()["id"]][1] + " Y de novo para desfazer",
                                  self._mel_more_undo)
            else:
                self.notify("Desfazer ainda não está pronto nesta versão.", MUTED)
        self.dirty = True
        return True

    def _mel_confirm(self, key: str, msg: str, fn) -> None:
        """The first press says what will happen (file, source, size); the same button again does it."""
        m = self.mel
        ask = getattr(m, "ask", None)
        if ask and ask[0] == key and ask[1] == m.page and time.monotonic() - ask[2] < 8:
            m.ask = None
            fn()
        else:
            m.ask = (key, m.page, time.monotonic())
            self.notify(msg, ACCENT)

    def _mel_prepare(self) -> None:
        m = self.mel
        tids = prepare3ds.NEW_LEAF if m.item()["id"] == "animal-crossing-amigos" else prepare3ds.POKEMON
        page = m.page

        def work():
            def prog(stage, frac):
                self.notify(f"{stage}… {int(frac * 100)}%", MUTED)
            try:
                res = prepare3ds.prepare(tids, name=self._mel_nick(),
                                         progress=prog)
            except prepare3ds.PrepareError as e:
                return False, f"Não deu: {e}"
            for it in mel_mod.ITEMS:     # one install covers both 3DS pages
                if it["id"] in mel_mod.PN_ITEMS and (it["id"] == m.item(page)["id"] or
                                                     mel_mod.has_game(it)):
                    m.st[it["id"]] = {"version": it["version"], "at": time.time()}   # the page's own version
            mel_mod.save_state(m.st)
            m._has.clear()
            n = len(res["games"])
            miss = f" ({len(res['skipped'])} não deu)" if res["skipped"] else ""
            return True, f"Pronto: {n} jogo(s) com modo sem fio{miss}. Abra pelo Pocket Native."
        self.run_bg(work)

    # what A and Y say before doing it, for the improvements without a download
    MEL_MORE = {
        "stadium-transfer": ("Copia o cartucho e o save do seu Pokémon de Game Boy para o lado do Stadium "
                             "e liga o Transfer Pak no RetroArch.",
                             "Desfaz: desliga o Transfer Pak e tira as cópias; um save que o jogo mudou fica guardado."),
        "dragons-crown-amigos": ("Põe uma linha no launcher do Dragon's Crown para o jogo em grupo achar o "
                                 "console do seu amigo.", "Desfaz: tira essa linha do launcher."),
    }

    def _mel_more_prepare(self) -> None:
        m = self.mel
        it = m.item()

        def work():
            try:
                if it["id"] == "stadium-transfer":
                    res = prepare_more.prepare_stadium()
                    msg = "Pronto: " + "; ".join(f"{a} com {b}" for a, b in res["linked"])
                else:
                    prepare_more.prepare_dragons()
                    msg = "Pronto: o Dragon's Crown vai procurar o console do seu amigo."
            except prepare_more.PrepareError as e:
                return False, f"Não deu: {e}"
            m.st[it["id"]] = {"version": it["version"], "at": time.time()}
            mel_mod.save_state(m.st)
            return True, msg
        self.run_bg(work)

    def _mel_more_undo(self) -> None:
        m = self.mel
        it = m.item()

        def work():
            try:
                if it["id"] == "stadium-transfer":
                    kept = prepare_more.undo_stadium()
                    extra = f" Saves mudados guardados: {', '.join(kept)}" if kept else ""
                else:
                    prepare_more.undo_dragons()
                    extra = ""
            except prepare_more.PrepareError as e:
                return False, f"Não deu: {e}"
            m.st.pop(it["id"], None)
            mel_mod.save_state(m.st)
            return True, "Desfeito." + extra
        self.run_bg(work)

    def _mel_nick(self) -> str:
        """The name other consoles see in the 3DS games: the nickname from Amigos."""
        try:
            fr = self.friends_store()
            return (fr.me.get("nick", "") if fr else "") or ""
        except Exception:  # noqa: BLE001
            return ""

    def _mel_undo(self) -> None:
        m = self.mel

        def work():
            kept = prepare3ds.undo()
            for k in mel_mod.PN_ITEMS:
                m.st.pop(k, None)
            mel_mod.save_state(m.st)
            return True, "Desfeito." + (f" Saves guardados em {kept}" if kept else "")
        self.run_bg(work)

    # -- Melhorias > Pokémon de 3DS: one game or all of them ------------------------------
    def _mel_read_games(self) -> None:
        m = self.mel
        if self.demo:
            names = list(mel_mod.TITLES.values())
            m.games3 = {"rows": [{"tid": t, "done": k < 2, "need": (150 << 20) if k < 5 else (2 << 30)}
                                 for k, t in enumerate(names[:6])], "free": 1600 << 20, "install": 0}
            return
        try:
            m.games3 = prepare3ds.games_status(prepare3ds.POKEMON)
        except OSError:
            m.games3 = None

    def _mel3_rows(self) -> list:
        """[(key, name, right text, colour, tids)]: "all the missing ones" first, then each game."""
        g = getattr(self.mel, "games3", None) or {"rows": [], "free": 0, "install": 0}
        free = g["free"] - g["install"]
        todo = [r for r in g["rows"] if not r["done"]]
        out = []
        if todo:
            need = sum(r["need"] for r in todo)
            fits = need <= free
            out.append(("all", f"Todos os que faltam ({len(todo)})", mel_mod.size_text(need) if fits else
                        f"{mel_mod.size_text(need)} · não cabe", MUTED if fits else BAD, [r["tid"] for r in todo]))
        for r in sorted(g["rows"], key=lambda r: mel_mod.TID_NAME.get(r["tid"], r["tid"])):
            name = mel_mod.TID_NAME.get(r["tid"], r["tid"])
            if r["done"]:
                out.append(("done", name, "Com a melhoria", OK, []))
            else:
                fits = r["need"] <= free
                out.append(("one", name, mel_mod.size_text(r["need"]) if fits else "Não cabe",
                            MUTED if fits else BAD, [r["tid"]]))
        return out

    def _act_mel3(self, action: str) -> bool:
        rows = self._mel3_rows()
        n = max(1, len(rows))
        if action == "back":
            self.screen = "melhorias"
        elif action == "up":
            self.mel3_sel, self.mel3_ask = (self.mel3_sel - 1) % n, None
        elif action == "down":
            self.mel3_sel, self.mel3_ask = (self.mel3_sel + 1) % n, None
        elif action == "ok" and rows:
            key, name, right, col, tids = rows[self.mel3_sel % n]
            if key == "done":
                self.notify(f"{name} já tem a melhoria.", MUTED)
                return True
            if col == BAD:
                g = self.mel.games3
                self.notify(f"Não cabe: o cartão tem {mel_mod.size_text(g['free'])} livres.", BAD)
                return True
            ask = self.mel3_ask
            if ask and ask[0] == key + ",".join(tids) and time.monotonic() - ask[1] < 8:
                self.mel3_ask = None
                self._mel3_prepare(tids)
            else:
                self.mel3_ask = (key + ",".join(tids), time.monotonic())
                what = name if key == "one" else f"{len(tids)} jogos"
                dl = "" if not self.mel.games3["install"] else f" Baixa o Pocket Native ({prepare3ds.PN_SIZE >> 20} MB)."
                self.notify(f"Prepara {what}, usa uns {right.split(' ·')[0]}.{dl} A de novo para começar", ACCENT)
        return True

    def _mel3_prepare(self, tids) -> None:
        m = self.mel

        def work():
            def prog(stage, frac):
                self.notify(f"{stage}… {int(frac * 100)}%", MUTED)
            try:
                res = prepare3ds.prepare(tuple(tids), name=self._mel_nick(), progress=prog)
            except prepare3ds.PrepareError as e:
                return False, f"Não deu: {e}"
            for it in mel_mod.ITEMS:
                if it["id"] == "3ds-amigos":
                    m.st[it["id"]] = {"version": it["version"], "at": time.time()}
            mel_mod.save_state(m.st)
            m._has.clear()
            self._mel_read_games()
            self.dirty = True
            miss = f" ({len(res['skipped'])} não deu)" if res["skipped"] else ""
            return True, f"Pronto: {len(res['built'])} jogo(s) com a melhoria{miss}."
        self.run_bg(work)

    def _draw_mel3(self, c: Canvas) -> None:
        g = getattr(self.mel, "games3", None) or {"free": 0}
        c.text(24, 60, "Pokémon de 3DS com amigos", 20, TEXT, BG)
        c.text(W - 24, 64, f"{mel_mod.size_text(g['free'])} livres", 16, MUTED, BG, align="right")
        rows = self._mel3_rows()
        top, rh, gap = 94, 38, 4
        visible = (H - 42 - top) // (rh + gap)
        sel = self.mel3_sel % max(1, len(rows))
        first = max(0, min(sel - visible + 1, len(rows) - visible)) if sel >= visible else 0
        for k, (key, name, right, col, _t) in enumerate(rows[first:first + visible]):
            y = top + k * (rh + gap)
            on = first + k == sel
            if on:
                c.round_rect(23, y - 1, W - 46, rh + 2, ACCENT, 13)
            c.round_rect(24, y, W - 48, rh, PANEL, 12)
            cy = y + rh // 2
            if key == "done":           # a filled check: this one has it
                _disc(c, 48, cy, 11, OK)
                for j in range(9):
                    f_ = j / 8.0
                    if f_ < 0.4:
                        xx, yy = 43 + f_ / 0.4 * 3.5, cy + f_ / 0.4 * 3.5
                    else:
                        xx, yy = 46.5 + (f_ - 0.4) / 0.6 * 6.5, cy + 3.5 - (f_ - 0.4) / 0.6 * 8
                    _disc(c, xx, yy, 1.2, PANEL)
            elif key == "all":          # the list mark: three short lines
                for j in (-5, 0, 5):
                    c.rect(41, cy + j, 14, 2, TEXT)
            else:                       # an empty ring: not yet
                _disc(c, 48, cy, 11, mix(PANEL, TEXT, 0.45))
                _disc(c, 48, cy, 9.5, PANEL)
            text_mid(c, 72, cy, name, 16, TEXT, PANEL, max_w=W - 48 - 72 - 170)
            text_mid(c, W - 40, cy, right, 14, col, PANEL, align="right")

    def _mel_hint(self) -> str:
        m = self.mel
        stt = m.status() if m else "baixar"
        if m and m.item()["id"] == "3ds-amigos" and (getattr(m, "games3", None) or {}).get("rows"):
            y = "Y desfazer   " if stt != "baixar" else ""
            return f"Esq/Dir trocar   A escolher jogos   {y}B voltar"
        a = {"baixar": "A baixar   ", "atualizar": "A atualizar   ", "feito": ""}[stt]
        if stt == "baixar" and m and not m.has_game():
            a = ""
        y = "Y desfazer   " if stt != "baixar" else ""
        return f"Esq/Dir trocar   {a}{y}B voltar"

    def _mel_card(self, cv: Canvas, i: int, wall: Canvas | None) -> None:
        """One page's card, without the 3DS picture (that one fades: drawn over it each frame)."""
        m = self.mel
        it = mel_mod.ITEMS[i]
        stt = m.status(i)
        w, h = cv.w, cv.h
        if wall is not None:   # the wallpaper behind the rounded corners
            cv.blit_box(0, 0, wall, sx=self.MEL_X, sy=self.MEL_Y, w=w, h=h)
        cv.round_rect(0, 0, w, h, LINE, 16)
        cv.round_rect(1, 1, w - 2, h - 2, PANEL, 15)
        hh = mel_mod.HERO_H
        banner = it["hero"].startswith("banner:") and (mel_mod.DATA / f"banner-{it['hero'][7:]}.png").is_file()
        if it["hero"] != "3ds" and not banner:
            self._mel_icon_hero(cv, 1, 1, w - 2, hh, it["hero"])
        cv.rect(1, 1 + hh, w - 2, 1, LINE)
        # text block, left; button and size centred under it; all centred in the box's height
        x, tw = 26, w - 52
        lines = wrap(it["text"], 14, tw, 3)
        block = 28 + len(lines) * 18 + 10 + 30 + 20
        top = 1 + hh + (h - 1 - hh - 14 - block) // 2
        cv.text(x, top, it["title"], 20, TEXT, PANEL, max_w=tw)
        for k, line in enumerate(lines):
            cv.text(x, top + 28 + k * 18, line, 14, MUTED, PANEL)
        by = top + 28 + len(lines) * 18 + 10
        off = stt == "baixar" and not m.has_game(i)
        if off:
            label, fg, bg, btn = "Baixar e preparar", mix(PANEL, TEXT, 0.4), mix(PANEL, TEXT, 0.1), "A"
        elif stt == "feito":
            label, fg, bg, btn = f"Feito · versão {it['version']}", OK, mix(PANEL, OK, 0.16), None
        elif stt == "atualizar":
            label, fg, bg, btn = "Atualizar", (26, 16, 32), (243, 199, 92), "A"
        else:
            label, fg, bg, btn = "Baixar e preparar", (26, 16, 32), ACCENT, "A"
        g3 = getattr(m, "games3", None) if it["id"] == "3ds-amigos" else None
        if g3 and g3["rows"] and not off:   # one game or all of them, with a check on the ready ones
            label, fg, bg, btn = "Escolher jogos", (26, 16, 32), ACCENT, "A"
            stt = "escolher"
        f = font(16)
        bw = f.width(label) + (36 if btn else 0) + 32
        bx = (w - bw) // 2
        if stt == "feito" or off:
            cv.round_rect(bx - 1, by - 1, bw + 2, 32, mix(PANEL, OK if not off else TEXT, 0.55 if not off else 0.22), 15)
        cv.round_rect(bx, by, bw, 30, bg, 14)
        tx = bx + 16
        if btn and off:     # a dim A: nothing happens
            _disc(cv, tx + 12, by + 15, 10, mix(bg, TEXT, 0.18))
            text_mid(cv, tx + 12, by + 15, "A", 14, bg, mix(bg, TEXT, 0.18), align="center")
            tx += 32
        elif btn:
            draw_button(cv, tx + 12, by + 15, btn, bg)
            tx += 32
        text_mid(cv, tx, by + 15, label, 16, fg, bg)
        under = it["size"] if stt != "feito" else "Libera de novo quando sair uma versão nova"
        if stt == "escolher":
            ready = sum(1 for r in g3["rows"] if r["done"])
            under = f"{ready} de {len(g3['rows'])} com a melhoria"
        if off:
            warn = "Você não tem nenhum desses jogos no console"
            ww = font(14).width(warn) + 22
            wx = (w - ww) // 2
            yc = by + 30 + 12
            gold = (243, 199, 92)
            for k in range(9):   # a small warning triangle, outline
                cv.rect(int(wx + 7 - k * 0.8), yc + 4 - (8 - k), 1, 1, gold)
                cv.rect(int(wx + 7 + k * 0.8), yc + 4 - (8 - k), 1, 1, gold)
            cv.rect(wx, yc + 4, 15, 1, gold)
            cv.rect(wx + 7, yc - 2, 1, 3, gold)
            cv.rect(wx + 7, yc + 2, 1, 1, gold)
            text_mid(cv, wx + 22, yc, warn, 14, gold, PANEL)
        else:
            text_mid(cv, w // 2, by + 30 + 12, under, 14, MUTED, PANEL, align="center")
        # page dots
        n = len(mel_mod.ITEMS)
        dw = sum(18 if k == i else 6 for k in range(n)) + 6 * (n - 1)
        dx = (w - dw) // 2
        for k in range(n):
            ww = 18 if k == i else 6
            cv.round_rect(dx, h - 14, ww, 6, ACCENT if k == i else mix(PANEL, TEXT, 0.3), 3)
            dx += ww + 6

    def _mel_icon_hero(self, cv: Canvas, x: int, y: int, w: int, h: int, kind: str) -> None:
        """A page with no covers: a line drawing on a soft panel (two controllers and a link)."""
        bg = mix(PANEL, ACCENT, 0.14)
        cv.rect(x, y + 15, w, h - 15, bg)
        cv.round_rect(x, y, w, 30, bg, 15)
        cx, cy = x + w // 2, y + h // 2
        for side in (-1, 1):
            px_ = cx + side * 110
            cv.round_rect(px_ - 52, cy - 30, 104, 60, ACCENT, 30)
            cv.round_rect(px_ - 49, cy - 27, 98, 54, bg, 27)
            cv.rect(px_ - 30, cy - 3, 20, 6, ACCENT)
            cv.rect(px_ - 23, cy - 10, 6, 20, ACCENT)
            _disc(cv, px_ + 22, cy - 6, 4, ACCENT)
            _disc(cv, px_ + 32, cy + 4, 4, ACCENT)
        self._mel_link(cv, cx, cy, bg)

    def _mel_link(self, cv: Canvas, cx: int, cy: int, under) -> None:
        """The round link badge between two covers or two controllers."""
        for k in range(-48, 49, 8):    # dashed line under it (not over covers)
            if abs(k) > 22 and under != PANEL:
                cv.rect(cx + k - 2, cy, 4, 2, ACCENT)
        _disc(cv, cx, cy, 22, ACCENT)
        _disc(cv, cx, cy, 20.5, (28, 10, 16))
        # two chain links on the diagonal: capsule outlines, 2 px, anti-aliased
        segs = (((-7.5, 7.5), (-2.0, 2.0)), ((2.0, -2.0), (7.5, -7.5)))
        for yy in range(-13, 14):
            for xx in range(-13, 14):
                px_, py_ = xx + 0.5, yy + 0.5
                best = 99.0
                for (ax_, ay_), (bx_, by_) in segs:
                    vx, vy = bx_ - ax_, by_ - ay_
                    t = max(0.0, min(1.0, ((px_ - ax_) * vx + (py_ - ay_) * vy) / (vx * vx + vy * vy)))
                    best = min(best, math.hypot(px_ - ax_ - t * vx, py_ - ay_ - t * vy))
                a_ = 1.0 - abs(best - 4.2) / 1.1
                if a_ > 0:
                    _cov(cv, cx + xx, cy + yy, ACCENT, min(1.0, a_ * 1.4))

    def _mel_wall(self) -> Canvas:
        """The wallpaper behind the cards' rounded corners (drawn once: slow on the console)."""
        key = (BG, ACCENT)
        if getattr(self, "_mel_wall_key", None) != key:
            wall = Canvas(W, H)
            wall.wallpaper(BG, ACCENT)
            self._mel_wall_cv, self._mel_wall_key = wall, key
        return self._mel_wall_cv

    def _mel_card_cached(self, i: int) -> Canvas:
        m = self.mel
        g3 = getattr(m, "games3", None)
        ready = sum(1 for r in g3["rows"] if r["done"]) if g3 else -1
        key = (i, m.status(i), m.has_game(i), ready, BG, PANEL, ACCENT, TEXT)
        cache = self.__dict__.setdefault("_mel_cards", {})
        card = cache.get(key)
        if card is None:
            card = Canvas(self.MEL_W, self.MEL_H)
            self._mel_card(card, i, self._mel_wall())
            cache[key] = card
        return card

    def _mel_bake(self) -> None:
        sl = self.mel.slide
        if not sl or "a" in sl:
            return
        now = time.monotonic()
        out = []
        for i in (sl["from"], sl["to"]):
            cv = Canvas(self.MEL_W, self.MEL_H)
            card = self._mel_card_cached(i)
            cv.blit_box(0, 0, card)
            hero = self.mel.picture(i, now)
            if hero is not None:
                self._mel_put_hero(cv, hero, mel_mod.ITEMS[i]["hero"] == "3ds", card)
            out.append(cv)
        sl["a"], sl["b"] = out

    def _mel_put_hero(self, cv: Canvas, hero: Canvas, link: bool = True, card: Canvas | None = None) -> None:
        """The picture strip at the top of the card, inside the card's rounded top corners: what
        lies outside the curve comes back from the card itself (its border and the wallpaper)."""
        cv.blit_box(1, 1, hero)
        r = 16
        for cxx in (r, cv.w - r):
            x0 = 0 if cxx == r else cv.w - r
            for py in range(0, r):
                for px_ in range(x0, x0 + r):
                    d = math.hypot(px_ + 0.5 - cxx, py + 0.5 - r)
                    t = (d - (r - 2.0)) / 1.5      # 0 inside the picture, 1 past the border
                    if t <= 0:
                        continue
                    o = py * cv.pitch + px_ * 4
                    if card is not None:
                        a = 1.0 if t >= 1 else t
                        if a >= 1:
                            cv.buf[o:o + 4] = card.buf[o:o + 4]
                        else:
                            for k in range(3):
                                cv.buf[o + k] = int(cv.buf[o + k] * (1 - a) + card.buf[o + k] * a)
                    else:
                        cv._blend_px(px_, py, PANEL, 255 if t >= 1 else int(t * 255))
        if link:
            self._mel_link(cv, 1 + hero.w // 2, 1 + hero.h // 2, PANEL)

    def _draw_mel(self, c: Canvas) -> None:
        m = self.mel
        n = len(mel_mod.ITEMS)
        c.text(24, 60, "Melhorias", 20, TEXT, BG)
        c.text(W - 24, 64, f"{m.page + 1} de {n}", 16, MUTED, BG, align="right")
        X, Y, Wc, Hc = self.MEL_X, self.MEL_Y, self.MEL_W, self.MEL_H
        sl = m.slide
        if sl and self._ease(sl["t0"], MEL_ANIM) < 1 and "a" in sl:
            shift = int(round(self._ease(sl["t0"], MEL_ANIM) * (Wc + 40)))
            if sl["dir"] > 0:
                c.blit_box(X - shift, Y, sl["a"], h=Hc)
                c.blit_box(X + Wc + 40 - shift, Y, sl["b"], h=Hc)
            else:
                c.blit_box(X + shift, Y, sl["a"], h=Hc)
                c.blit_box(X - Wc - 40 + shift, Y, sl["b"], h=Hc)
        else:
            m.slide = None
            card = self._mel_card_cached(m.page)
            live = self._sheet("mel", Wc, Hc)
            live.blit_box(0, 0, card)
            hero = m.picture(m.page, time.monotonic())
            if hero is not None:
                self._mel_put_hero(live, hero, m.item()["hero"] == "3ds", card)
            c.blit_box(X, Y, live)
        if n > 1:   # the arrows at the sides
            for ax, d in ((X - 26, 1), (X + Wc + 26, -1)):
                cy = Y + Hc // 2
                _disc(c, ax, cy, 15, LINE)
                _disc(c, ax, cy, 14, PANEL)
                for k in range(13):   # a chevron, 2 px thick: d=1 points left, -1 right
                    f = k / 12.0
                    yy = cy - 6 + 12 * f
                    xx = ax - d * 3 + d * 6 * abs(f - 0.5) * 2 - d * 0
                    _disc(c, xx, yy, 1.1, TEXT)

    def _draw_diag(self, c: Canvas):
        c.text(24, 66, "Diagnóstico", 20, TEXT, BG)
        for i, line in enumerate(self.diag_lines[:7]):
            col = OK if line.startswith("✓") else BAD if line.startswith("✗") else TEXT
            c.text(24, 98 + i * 22, line, 16, col, BG, max_w=W - 48)
        # the last lines of ScreenBridge's log, scrolled with up/down
        logs = getattr(self, "diag_log", [])
        top, box_h = 260, H - 36 - 260 - 8
        c.round_rect(16, top, W - 32, box_h, PANEL, 12)
        c.text(28, top + 6, "Últimos registros do ScreenBridge", 16, MUTED, PANEL)
        if not logs:
            c.text(28, top + 34, "Nada no registro ainda." if self.diag_lines != ["Verificando…"] else "Lendo…",
                   16, MUTED, PANEL)
            return
        first = max(0, min(getattr(self, "diag_top", 0), len(logs) - DIAG_LOG_ROWS))
        for i, line in enumerate(logs[first:first + DIAG_LOG_ROWS]):
            low = line.lower()
            col = BAD if (" e " in line[:12] or " w " in line[:12] or "error" in low or "traceback" in low) else TEXT
            c.text(28, top + 32 + i * 20, line, 16, col, PANEL, max_w=W - 64)
        if first > 0:
            arrow(c, W - 30, top + 14, MUTED, up=True)
        if first + DIAG_LOG_ROWS < len(logs):
            arrow(c, W - 30, top + box_h - 12, MUTED, up=False)


DIAG_LOG_ROWS = 7


def friends_post(host, path, body, timeout: float = 3.0):
    from ..friends import post
    return post(host, path, body, timeout=timeout)


def tailnet_peers():
    """Peers of this console's Tailscale ([{"host", "name", "online"}]), None without Tailscale."""
    import json as _json
    import shutil
    import subprocess
    from ..friends import peers
    ts = shutil.which("tailscale") or ("/usr/sbin/tailscale" if os.path.exists("/usr/sbin/tailscale") else "")
    if not ts:
        return None
    try:
        r = subprocess.run([ts, "status", "--json"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=6)
        info = _json.loads(r.stdout or b"{}")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    if info.get("BackendState") != "Running":
        return None
    return peers(info)


def recent_log(n: int = 120) -> list:
    """The last lines of ScreenBridge's log (the service's journal, else the menu's own log),
    for Sistema > Diagnóstico. Short lines: no date, no host."""
    import subprocess
    out = ""
    try:
        r = subprocess.run(["journalctl", "-u", "screenbridge", "-n", str(n), "-o", "cat", "--no-pager"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
        out = r.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        pass
    if not out.strip():
        try:
            with open("/tmp/screenbridge-menu.log", encoding="utf-8", errors="replace") as fh:
                out = "".join(fh.readlines()[-n:])
        except OSError:
            out = ""
    return [ln.rstrip().replace("screenbridge.", "").replace("screenbridge:", "sb:")
            for ln in out.splitlines() if ln.strip()][-n:]


def _game_label(game: dict) -> str:
    """Title and file name together: the region tag (Japan) is often only in the file name."""
    return f'{game.get("name") or ""} {os.path.basename(game.get("path") or "")}'


def start_game(game: dict, sdl_pads, extra=()) -> None:
    """Run the game the way ArchR's launcher does (runemu.sh, the pads in SDL order, so the
    controllers ScreenBridge adds come in as P2-P4), then come back to this list.

    This menu runs as a Ports entry, inside runemu.sh's own session: runemu.sh is made to be
    called this way by other launchers (see its "Other launchers" notes). The menu's Python
    is replaced by a small shell while the game runs, so it holds no memory meanwhile."""
    from .. import config as config_mod
    server_dir = str(config_mod.PROJECT_ROOT / "server")
    library.close_other_games()  # the previous game goes before this one opens
    if extra:  # netplay: ArchR leaves two settings behind, the menu puts them back after
        netplay.note_settings()
        try:
            netplay.set_same_opts(game.get("system", ""))
            netplay.set_delay(game.get("system", ""))
        except OSError:
            pass
    elif netplay.multitap_needed(game.get("system", ""), len(sdl_pads or ()), _game_label(game)):
        # 3-5 pads: the system's adapter (multitap, Team Player, Four Score...) for this game
        # only, put back when the menu returns
        try:
            netplay.set_adapter(game.get("system", ""), _game_label(game), len(sdl_pads or ()))
        except OSError:
            pass
    args = library.launch_args(game, sdl_pads) + list(extra or ())
    print("ScreenBridge: abrindo", " ".join(args), flush=True)
    script = ('"$@"; cd "$SB_SERVER_DIR" && PYTHONPATH="$SB_SERVER_DIR" '
              'exec "$SB_PYTHON" -m screenbridge.console_ui --open games')
    os.environ["SB_SERVER_DIR"] = server_dir
    os.environ["SB_PYTHON"] = sys.executable
    os.execv("/bin/sh", ["sh", "-c", script, "sh"] + args)


def build(argv=None):
    """Arguments and the menu, ready to draw (no window yet)."""
    ap = argparse.ArgumentParser(prog="screenbridge.console_ui")
    ap.add_argument("--window", action="store_true", help="windowed (development)")
    ap.add_argument("--screenshot", help="render one screen to PNG and exit (docs)")
    ap.add_argument("--screen", default="main", choices=["main", "qr", "diag", "melhorias", "conn", "update", "pin", "devices", "games", "chat", "creply"])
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
    return args, app


def main(argv=None, disp=None, prepared=None) -> int:
    """`disp` and `prepared` = (args, app, first frame) come from splash.boot()."""
    if prepared:
        args, app, canvas = prepared
    else:
        args, app = build(argv)
        canvas = Canvas(W, H)
    if not args.screenshot and not args.demo:
        netplay.restore_settings()  # back from a netplay game
        library.close_other_games()  # a crash or a second port must not leave a game behind
    if args.screenshot:
        app.screen, app.sel = args.screen, args.select
        app.c_top, app.c_reply = 0, 1
        app.tab = int(os.environ.get("SB_SHOT_TAB", "0"))
        if args.screen == "games":
            app.g_sel = args.select
            app.g_menu = 0 if os.environ.get("SB_SHOT_MENU") else None
        if args.screen == "qr" and os.environ.get("SB_SHOT_TS"):   # docs: the room page, Tailscale not ready
            ts = os.environ["SB_SHOT_TS"]
            app.funnel_st = {"available": True, "state": ts, "on": False, "url": "", "error": "",
                             "login": "https://login.tailscale.com/a/7f3k2m9q" if ts == "login" else ""}
            app.qr_page = len(app.qr_pages()) - 1
        if args.screen == "melhorias":   # docs: SB_SHOT_MEL="page:baixar|feito|atualizar:sem-x,sem-y"
            app.open_melhorias()
            page, _, rest = os.environ.get("SB_SHOT_MEL", "0").partition(":")
            stt, _, missing = rest.partition(":")
            app.mel.page = int(page or 0)
            it = mel_mod.ITEMS[app.mel.page]
            if stt in ("feito", "atualizar"):
                app.mel.st = {it["id"]: {"version": it["version"] if stt == "feito" else "0"}}
            if missing == "nenhum":
                app.mel.owned = set()
                app.mel.demo_none = True
            elif missing:
                app.mel.owned -= set(missing.split(","))
            app.mel.freeze = float(os.environ.get("SB_SHOT_MEL_T", "0.5"))
        if args.screen == "diag":
            app.diag_lines = ["✓ Codificador JPEG: turbojpeg", "✓ Toque/mouse virtuais: ok",
                              "✓ Servidor ligado — captura: drm", f"• Sistema: Arch R · ScreenBridge {__version__}",
                              "• http://192.168.1.50:8090/"]
        app.draw(canvas)
        canvas.to_png(args.screenshot)
        return 0
    from .display import SDLDisplay
    from .gamepad import Gamepads
    if disp is None:
        try:
            disp = SDLDisplay(W, H, windowed=args.window)
        except Exception as e:  # noqa: BLE001
            print(f"Não foi possível abrir a tela: {e}\nUse a linha de comando: python3 -m screenbridge.ctl --help")
            return 1
    if prepared:
        disp.show(canvas)  # the first frame was drawn while the logo animated
    pads = Gamepads()
    app.start_friend_server()  # other consoles' friend requests and calls (port 8092)
    from . import ui_sound
    ui_sound.warm()            # the menu's sounds, made in the background
    cover.update_async(app.st.get("ui"))  # Ports cover in the current theme (only rewritten if it changed)
    app.check_update()  # one small request to GitHub; the menu says if there is a new version
    if args.start and not app.st["running"]:
        app.run_bg(app.ctl.start)
    if args.open == "games":
        app.open_games()
    last_status = time.monotonic()
    last_lobby = 0.0
    running = True
    try:
        while running:
            frame = time.monotonic()
            hot = app.dirty or app.moving() or (app.toast[0] and time.monotonic() < app.toast[1] + 0.1)
            if app.padmode is not None:   # this console is a friend's player 2
                disp.poll()
                pads.poll(0.0)            # drained: these presses go to the friend's game
                pm = app.padmode
                pm.pump(0.01 if pm.showing else 0.03)
                if pm.showing and pm.view.fresh:   # the friend's game on this screen
                    pm.view.show(disp)
                app.check_padmode()
                actions = []
            else:
                actions = disp.poll() + pads.poll(0.0 if hot else 0.03)
            app.remote_note()
            app.poll_conn()
            app.poll_friends()
            app.poll_chat()
            app.cloud_sync()
            app.poll_room_close()
            if app.g_wait is None:
                ui_sound.music(False)
            else:   # while a lobby is open: calm music, if not turned off in X Ajustes
                if getattr(app, "_music_pref", None) is None:
                    app._music_pref = app.lobby_music()
                ui_sound.music(app._music_pref)
            for a in actions:
                if not app.act(a):
                    running = False
                    break
            if app.np_go:  # netplay guest: the host's game is up, open ours connected to it
                running = False
                break
            if time.monotonic() - last_status > 2 and not app.busy:
                last_status = time.monotonic()
                threading.Thread(target=app.refresh, daemon=True).start()
            if app.g_wait is not None:
                if time.monotonic() - last_lobby > 0.5:
                    last_lobby = time.monotonic()
                    threading.Thread(target=app.poll_lobby, args=(True,), daemon=True).start()
                    app.invite_tick()
                if app.lobby_go and app.close_lobby(True):  # the owner's page pressed "start"
                    running = False
                    break
            if app.padmode is not None and app.padmode.showing:
                app.dirty = False             # the picture is the screen now
            elif app.dirty or app.moving() or (app.toast[0] and time.monotonic() < app.toast[1] + 0.1):
                app.dirty = False
                app.draw(canvas)
                disp.show(canvas)
                spare = 0.016 - (time.monotonic() - frame)
                if app.moving() and spare > 0.001:
                    time.sleep(spare)
            elif not actions and not hot:
                app.prebake()  # one piece at a time, so a button press waits at most one paint
            if app.reopen:
                running = False
    finally:
        pads.close()
        sdl_pads = disp.joysticks() if app.launch else []
        disp.close()
    if app.launch:
        start_game(app.launch, sdl_pads, app.launch_extra)  # does not return
    if app.reopen:  # after an update: start the menu again with the new code (same process, same launcher)
        from .. import config as config_mod
        server_dir = str(config_mod.PROJECT_ROOT / "server")
        os.environ["PYTHONPATH"] = server_dir
        os.chdir(server_dir)
        os.execv(sys.executable, [sys.executable, "-m", "screenbridge.console_ui"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
