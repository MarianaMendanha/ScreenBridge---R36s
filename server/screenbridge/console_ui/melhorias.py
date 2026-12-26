"""Sistema > Melhorias: one page per improvement that ScreenBridge can prepare on this console
(a carousel, left/right slides like the main menu's tabs).

Each improvement has a version. Installed and current: "Feito · versão X", locked. A newer one
in a ScreenBridge update: "Atualizar". Y undoes it. What was installed is kept in
config/melhorias.json.

The 3DS page shows the original covers drawn for ScreenBridge (design/melhorias), pair by
pair with a cross-fade; a game the person doesn't have is greyed out. Never game art.
"""

from __future__ import annotations

import glob
import json
import os
import threading
import time
from pathlib import Path

from .render import Canvas, font
from . import thumbs

DATA = Path(__file__).resolve().parents[1] / "data" / "melhorias"
HERO_W, HERO_H = 534, 178
COVER_W, COVER_H, COVER_Y = 223, 152, 13
COVER_X = (22, 289)
FADE_EVERY = 3.0      # seconds from one pair to the next: ~2 s still, then the fade
FADE_S = 1.0          # the cross-fade itself (her ask: slower and softer)
FADE_STEPS = 12

# Title IDs (the folder names Pocket Native uses) of the games each 3DS cover stands for.
TITLES = {"x": "0004000000055D00", "y": "0004000000055E00", "sun": "0004000000164800",
          "moon": "0004000000175E00", "ultra-sun": "00040000001B5000", "ultra-moon": "00040000001B5100",
          "omega-ruby": "000400000011C400", "alpha-sapphire": "000400000011C500"}
NAMES = {"x": "Pokémon X", "y": "Pokémon Y", "sun": "Pokémon Sun", "moon": "Pokémon Moon",
         "ultra-sun": "Pokémon Ultra Sun", "ultra-moon": "Pokémon Ultra Moon",
         "omega-ruby": "Pokémon Omega Ruby", "alpha-sapphire": "Pokémon Alpha Sapphire"}
TID_NAME = {tid: NAMES[k] for k, tid in TITLES.items()}


def size_text(n: int) -> str:
    """1,8 GB / 350 MB, the way the page says sizes."""
    if n >= 1 << 30:
        return f"{n / (1 << 30):.1f} GB".replace(".", ",")
    return f"{max(1, round(n / (1 << 20)))} MB"


PAIRS = (("x", "y"), ("sun", "moon"), ("ultra-sun", "ultra-moon"), ("omega-ruby", "alpha-sapphire"))

ITEMS = (
    {"id": "3ds-amigos", "title": "Pokémon de 3DS com amigos", "version": "0.7.5.1", "hero": "3ds",
     "text": "Troque e batalhe nos Pokémon de 3DS, cada um no seu console. Atualiza o emulador "
             "(Pocket Native 0.7.5), liga o modo sem fio e prepara os jogos que você já tem. Seus "
             "saves ficam guardados.",
     "size": "35 MB · uns 10 min"},
    {"id": "animal-crossing-amigos", "title": "Animal Crossing com amigos", "version": "0.7.5.1",
     "hero": "banner:animal-crossing",
     "text": "Visitem a cidade um do outro no New Leaf, cada um no seu console. Usa o mesmo emulador "
             "de 3DS dos Pokémon (uma instalação serve para os dois) e prepara o jogo que você já tem. "
             "Seu save fica guardado.",
     "size": "35 MB · uns 10 min"},
    {"id": "stardew-amigos", "title": "Stardew Valley com amigos", "version": "1", "hero": "banner:stardew",
     "text": "Cuidem da mesma fazenda, cada um no seu console. Instala o que falta para o Stardew rodar "
             "(o Mono do PortMaster) e, ao entrar na fazenda de um amigo, o ScreenBridge já preenche o "
             "endereço dele.",
     "size": "Download do PortMaster · uns 5 min"},
    {"id": "dragons-crown-amigos", "title": "Dragon's Crown com amigos", "version": "1",
     "hero": "banner:dragons-crown",
     "text": "Joguem em grupo, cada um no seu console: aponta o multijogador local do jogo para o "
             "console do amigo. O multijogador precisa já estar liberado na sua partida.",
     "size": "Sem download · menos de 1 min"},
    {"id": "stadium-transfer", "title": "Pokémon Stadium com seus Pokémon", "version": "1",
     "hero": "banner:pokemon-stadium",
     "text": "Use no Stadium os Pokémon dos seus jogos de Game Boy. Liga o Transfer Pak e liga cada "
             "Stadium ao save certo: Red, Blue e Yellow no 1; Gold e Silver no 2. Só os seus arquivos.",
     "size": "Sem download · menos de 1 min"},
    {"id": "retroarch-amigos", "title": "RetroArch com amigos", "version": "1", "hero": "retro",
     "text": "Ajusta o RetroArch para jogar de 2 em consoles diferentes: liga o netplay nos núcleos "
             "que aceitam e acerta os controles do segundo jogador. Desfazer volta tudo como era.",
     "size": "Sem download · menos de 1 min"},
)

NEW_LEAF = "0004000000086400"
PORTS = ("/storage/roms/ports", "/roms/ports", "/storage/games-external/ports")
ROMS = ("/storage/roms", "/roms", "/storage/games-external")
GAME_ROOTS = ("/storage/roms/ports/*/games/{tid}", "/storage/roms/ports/*/roms/{tid}.3ds",
              "/storage/pn075/*/games/{tid}", "/roms/ports/*/games/{tid}", "/storage/games-external/ports/*/games/{tid}")


def state_file() -> Path:
    from ..library import CONFIG_DIR
    return CONFIG_DIR / "melhorias.json"


def load_state() -> dict:
    try:
        return json.loads(state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(st: dict) -> None:
    f = state_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".part")
    tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
    os.replace(tmp, f)


PN_ITEMS = ("3ds-amigos", "animal-crossing-amigos")   # both come from the one Pocket Native 0.7.5


def _vkey(v: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in str(v).split("."))


def found_done(st: dict) -> dict:
    """The 3DS pages done without this menu (by hand, or saved with the engine's version by
    0.2.51): this ScreenBridge's shim is in place, and for Animal Crossing its two copies."""
    try:
        from .. import prepare3ds as p
        base = p.BASE
        shim = base / "shim" / "liblowhole.so"
        if not (p.manifest_path(base).is_file() and shim.is_file()
                and shim.read_bytes() == p.SHIM_SRC.read_bytes()):
            return st
    except (OSError, ImportError, AttributeError):
        return st
    out = dict(st)
    for it in ITEMS:
        if it["id"] not in PN_ITEMS or status(it, out) == "feito":
            continue
        if it["id"] == "animal-crossing-amigos" and not (base / "visitar").is_dir():
            continue
        if it["id"] == "3ds-amigos" and not any(
                (base / "Pocket Native" / "games" / t).is_dir() for t in TITLES.values()):
            continue
        out[it["id"]] = {"version": it["version"], "found": True}
    return out


def status(item: dict, st: dict) -> str:
    """"baixar" (not done), "feito" (current) or "atualizar" (a newer version came)."""
    have = (st.get(item["id"]) or {}).get("version")
    if not have:
        return "baixar"
    return "atualizar" if _vkey(have) < _vkey(item["version"]) else "feito"


def owned_3ds() -> set:
    """Which of the eight covers this console has a game for (by Title ID, in any port)."""
    out = set()
    for name, tid in TITLES.items():
        if any(glob.glob(r.format(tid=tid)) or glob.glob(r.format(tid=tid.lower())) for r in GAME_ROOTS):
            out.add(name)
    return out


def _has_tid(tid: str) -> bool:
    return any(glob.glob(r.format(tid=tid)) or glob.glob(r.format(tid=tid.lower())) for r in GAME_ROOTS)


def has_game(item: dict, owned3ds=None) -> bool:
    """At least one of the improvement's games is on this console (else it can't be prepared)."""
    i = item["id"]
    if i == "3ds-amigos":
        return bool(owned_3ds() if owned3ds is None else owned3ds)
    if i == "animal-crossing-amigos":
        return _has_tid(NEW_LEAF)
    if i == "stardew-amigos":
        return any(os.path.isdir(os.path.join(p, "stardewvalley")) for p in PORTS)
    if i == "dragons-crown-amigos":
        return any(os.path.isdir(os.path.join(p, "dragonscrown")) for p in PORTS)
    if i == "stadium-transfer":
        # uncompressed only: the Transfer Pak cartridge goes beside the ROM (see prepare_more)
        return any("stadium" in f.lower() and f.lower().endswith((".z64", ".n64", ".v64"))
                   for r in ROMS for f in _ls(os.path.join(r, "n64")))
    return True


def _ls(d: str) -> list:
    try:
        return os.listdir(d)
    except OSError:
        return []


def _blend(a: bytes, b: bytes, t: float) -> bytes:
    """a..b, t from 0 to 1 (BGRA, same size)."""
    k = int(t * 256)
    j = 256 - k
    return bytes((x * j + y * k) >> 8 for x, y in zip(a, b))


def _grey(full: bytes, back: bytes) -> bytes:
    """Grayscale at 0.7 brightness, 0.6 opaque over the backdrop (BGRA)."""
    out = bytearray(len(full))
    for o in range(0, len(full), 4):
        b, g, r = full[o], full[o + 1], full[o + 2]
        y = (r * 77 + g * 150 + b * 29) >> 8
        y = (y * 7) // 10
        for i in range(3):
            out[o + i] = (y * 6 + back[o + i] * 4) // 10
        out[o + 3] = 255
    return bytes(out)


class Melhorias:
    """The carousel's state and its pictures (decoded once, in the background)."""

    def __init__(self, demo: bool = False):
        self.demo = demo
        self.page = 0
        self.st = {} if demo else found_done(load_state())
        self.owned = {"x", "y", "moon", "ultra-sun", "ultra-moon", "omega-ruby"} if demo else owned_3ds()
        self.slide = None          # {"from", "to", "dir", "t0", "a", "b"}
        self.t_open = time.monotonic()
        self._heroes = {}          # pair index -> Canvas (covers, greyed where not owned)
        self._fades = {}           # (pair, step) -> bytes
        self._lock = threading.Lock()
        self._busy = False
        self.on_ready = None
        self.freeze = None
        self._has = {}

    # -- pictures ----------------------------------------------------------------------
    def hero(self, pair: int):
        h = self._heroes.get(pair)
        if h is None:
            h = self._make_hero(pair)
            self._heroes[pair] = h
        return h

    def _make_hero(self, pair: int):
        left, right = PAIRS[pair]
        base = f"{left}-{right}"
        full = thumbs.load(str(DATA / f"{base}-capas.png"), HERO_W, HERO_H, (0, 0, 0))
        if full is None:
            return None
        c = Canvas(HERO_W, HERO_H)
        for y, row in enumerate(full.rows):
            c.buf[y * c.pitch:(y + 1) * c.pitch] = row
        missing = [i for i, n in enumerate((left, right)) if n not in self.owned]
        if missing:
            back = thumbs.load(str(DATA / f"{base}-fundo.png"), HERO_W, HERO_H, (0, 0, 0))
            if back is not None:
                for i in missing:
                    x0 = COVER_X[i] * 4
                    for y in range(COVER_Y, COVER_Y + COVER_H):
                        o = y * c.pitch + x0
                        seg = bytes(c.buf[o:o + COVER_W * 4])
                        c.buf[o:o + COVER_W * 4] = _grey(seg, back.rows[y][x0:x0 + COVER_W * 4])
        return c

    def banner(self, name: str):
        key = "banner:" + name
        h = self._heroes.get(key)
        if h is None:
            t = thumbs.load(str(DATA / f"banner-{name}.png"), HERO_W, HERO_H, (0, 0, 0))
            if t is None:
                return None
            h = Canvas(HERO_W, HERO_H)
            for y, row in enumerate(t.rows):
                h.buf[y * h.pitch:(y + 1) * h.pitch] = row
            self._heroes[key] = h
        return h

    def picture(self, i: int, now: float):
        """The strip at the top of page i: the 3DS fade, a banner, or None (drawn with lines)."""
        hero = ITEMS[i]["hero"]
        if hero == "3ds":
            return self.fade_frame(now)
        if hero.startswith("banner:"):
            return self.banner(hero[7:])
        return None

    def fade_frame(self, now: float):
        """The 3DS picture right now: a pair, or a cross-fade step to the next one."""
        if self.freeze is not None:   # docs screenshots: decoding must not move the clock
            now = self.t_open + self.freeze
        t = max(0.0, now - self.t_open)
        pair = int(t // FADE_EVERY) % len(PAIRS)
        into = t % FADE_EVERY
        cur = self.hero(pair)
        if into < FADE_EVERY - FADE_S or cur is None:
            return cur
        nxt = (pair + 1) % len(PAIRS)
        step = min(FADE_STEPS - 1, int((into - (FADE_EVERY - FADE_S)) / FADE_S * FADE_STEPS))
        key = (pair, step)
        hit = self._fades.get(key)
        if hit is None:
            other = self.hero(nxt)
            if other is None:
                return cur
            hit = Canvas(HERO_W, HERO_H)
            x = (step + 1) / (FADE_STEPS + 1)
            hit.buf[:] = _blend(cur.buf, other.buf, x * x * (3 - 2 * x))   # eased: no jump at the ends
            self._fades[key] = hit
        return hit

    def warm(self) -> None:
        """Decode the heroes and fade steps in a thread, so the fade never waits."""
        if self._busy:
            return
        self._busy = True

        def work():
            try:
                for p in range(len(PAIRS)):
                    self.hero(p)
                for p in range(len(PAIRS)):
                    for s in range(FADE_STEPS):
                        self.fade_frame(self.t_open + p * FADE_EVERY + FADE_EVERY - FADE_S + (s + 0.5) * FADE_S / FADE_STEPS)
                for it in ITEMS:
                    if it["hero"].startswith("banner:"):
                        self.banner(it["hero"][7:])
            finally:
                self._busy = False
                if self.on_ready:
                    self.on_ready()
        threading.Thread(target=work, daemon=True).start()

    def item(self, i=None) -> dict:
        return ITEMS[self.page if i is None else i]

    def status(self, i=None) -> str:
        return status(self.item(i), self.st)

    def has_game(self, i=None) -> bool:
        it = self.item(i)
        if it["id"] not in self._has:
            self._has[it["id"]] = (not getattr(self, "demo_none", False)) if self.demo else has_game(it, self.owned if it["id"] == "3ds-amigos" else None)
        return self._has[it["id"]]

    def fading(self, now: float) -> bool:
        """The 3DS page needs frames: in a cross-fade, or until the next one starts."""
        return self.item()["hero"] == "3ds"
