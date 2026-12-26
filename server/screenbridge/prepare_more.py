"""Melhorias that need no download: Pokémon Stadium with the Transfer Pak, and Dragon's Crown's
local co-op pointed at a friend's console.

Stadium (RetroArch, Mupen64Plus-Next): the core takes the Game Boy cartridge for the Transfer Pak
from "<N64 ROM>.gb" and its save from "<N64 ROM>.sav" next to the ROM (libretro.c, retro_load_game),
and needs the pak1 core option set to "transfer". prepare_stadium() copies the console's own
Red/Blue/Yellow (Stadium) or Gold/Silver/Crystal (Stadium 2) ROM and save there. They are copies:
FAT has no links. undo_stadium() puts the option back and removes the copies; a save the game
changed is kept in a dated folder beside the ROM, never thrown away.

Dragon's Crown (AeolusUX's dcrt runtime): its ad hoc play broadcasts on the local network
(DCRT_ADHOC_BCAST, src/hle_adhoc.c). Two consoles that are not on the same Wi-Fi (the cable, or
Tailscale) reach each other when that address is the friend's console instead: the launcher
gets one line that asks screenbridge.lanpeer for it before the game starts.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

from . import config as config_mod

ROMS = ("/storage/roms", "/roms", "/storage/games-external")
PORTS = ("/storage/roms/ports", "/roms/ports", "/storage/games-external/ports")
CORE_OPTS = Path("/storage/.config/retroarch/retroarch-core-options.cfg")
SAVE_DIRS = (Path("/storage/.config/retroarch/saves"), Path("/storage/roms/savestates"))
STATE = config_mod.PROJECT_ROOT / "config" / "melhorias-arquivos.json"
MARK = "# ScreenBridge Melhorias: multijogador com o console do amigo"

N64_EXT = (".z64", ".n64", ".v64")
GB1 = ("red", "blue", "yellow", "green")
GB2 = ("gold", "silver", "crystal")


class PrepareError(Exception):
    pass


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _state(path: Path = STATE) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(d: dict, path: Path = STATE) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _roots(roms) -> list:
    """The ROM folders once each (/roms is a link to /storage/roms on ArchR)."""
    out, seen = [], set()
    for r in roms:
        k = os.path.realpath(r)
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def _ls(d) -> list:
    try:
        return sorted(os.listdir(d))
    except OSError:
        return []


# -- Pokémon Stadium ------------------------------------------------------------------------

def stadium_roms(roms=ROMS) -> list:
    """(path, generation) of every uncompressed Stadium ROM (a zip is unpacked to a temporary
    folder by RetroArch, where the .gb beside it would never be found)."""
    out = []
    for r in _roots(roms):
        for f in _ls(os.path.join(r, "n64")):
            low = f.lower()
            if "stadium" in low and low.endswith(N64_EXT):
                gen = 2 if re.search(r"stadium\W*2", low) else 1
                out.append((Path(r) / "n64" / f, gen))
    return out


def _gb_rom_bytes(p: Path) -> bytes | None:
    if p.suffix.lower() in (".gb", ".gbc"):
        return p.read_bytes()
    if p.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(p) as z:
                for n in z.namelist():
                    if n.lower().endswith((".gb", ".gbc")):
                        return z.read(n)
        except (OSError, zipfile.BadZipFile):
            return None
    return None


def _save_for(rom: Path, save_dirs=SAVE_DIRS) -> Path | None:
    for d in (rom.parent,) + tuple(save_dirs):
        for ext in (".srm", ".sav"):
            p = Path(d) / (rom.stem + ext)
            if p.is_file() and p.stat().st_size > 0:
                return p
    return None


def gb_games(gen: int, roms=ROMS, save_dirs=SAVE_DIRS) -> list:
    """(rom, save or None) of the console's own Pokémon GB games the Stadium takes, saves first."""
    names = GB1 if gen == 1 else GB1 + GB2
    out = []
    for r in _roots(roms):
        for sysd in ("gb", "gbc"):
            for f in _ls(os.path.join(r, sysd)):
                low = f.lower()
                if "pok" in low and any(n in low for n in names) and low.endswith((".gb", ".gbc", ".zip")):
                    p = Path(r) / sysd / f
                    out.append((p, _save_for(p, save_dirs)))
    order = {n: i for i, n in enumerate(GB2 + GB1 if gen == 2 else GB1)}
    out.sort(key=lambda g: (g[1] is None, min((order[n] for n in order if n in g[0].name.lower()), default=9)))
    return out


def set_option(text: str, key_re: str, default_key: str, value: str) -> tuple:
    """(new text, {key: old value}) with every key matching key_re set to value (added if none)."""
    old, out, hit = {}, [], False
    for line in text.splitlines():
        m = re.match(r'^\s*(' + key_re + r')\s*=\s*"?([^"]*)"?\s*$', line)
        if m:
            old[m.group(1)] = m.group(2)
            line, hit = f'{m.group(1)} = "{value}"', True
        out.append(line)
    if not hit:
        out.append(f'{default_key} = "{value}"')
        old[default_key] = None
    return "\n".join(out) + "\n", old


def retroarch_running() -> bool:
    try:
        return subprocess.run(["pidof", "retroarch"], capture_output=True).returncode == 0
    except OSError:
        return False


def prepare_stadium(roms=ROMS, save_dirs=SAVE_DIRS, opts: Path = CORE_OPTS, state: Path = STATE,
                    check_running=retroarch_running) -> dict:
    if check_running():
        raise PrepareError("feche o RetroArch antes (ele regrava as opções ao sair).")
    st = _state(state)
    done = st.setdefault("stadium", {"files": [], "options": {}})
    linked, missing = [], []
    for n64, gen in stadium_roms(roms):
        games = gb_games(gen, roms, save_dirs)
        if not games:
            missing.append(n64.name)
            continue
        rom, save = games[0]
        gb, sav = Path(str(n64) + ".gb"), Path(str(n64) + ".sav")
        mine = {f["path"] for f in done["files"]}
        if gb.exists() and str(gb) not in mine:
            linked.append((n64.name, "já tinha um cartucho seu"))
            continue
        data = _gb_rom_bytes(rom)
        if not data:
            missing.append(n64.name)
            continue
        gb.write_bytes(data)
        if str(gb) not in mine:
            done["files"].append({"path": str(gb), "sha": hashlib.sha256(data).hexdigest()})
        if save and not (sav.exists() and str(sav) not in mine):
            shutil.copyfile(save, sav)
            if str(sav) not in mine:
                done["files"].append({"path": str(sav), "sha": _sha(sav), "from": str(save)})
        linked.append((n64.name, rom.name + (" com save" if save else " (sem save)")))
    if not linked:
        raise PrepareError("não achei um Pokémon de Game Boy seu para ligar ao Stadium."
                           if missing else "você não tem o Pokémon Stadium (sem zip) no console.")
    text = opts.read_text(encoding="utf-8") if opts.exists() else ""
    new, old = set_option(text, r"mupen64plus(?:-next)?-pak1", "mupen64plus-pak1", "transfer")
    for k, v in old.items():
        done["options"].setdefault(k, v)      # the value from before the first prepare
    if new != text:
        if opts.exists() and not Path(str(opts) + ".antes-stadium").exists():
            shutil.copyfile(opts, str(opts) + ".antes-stadium")
        opts.parent.mkdir(parents=True, exist_ok=True)
        opts.write_text(new, encoding="utf-8")
    _save_state(st, state)
    return {"linked": linked, "missing": missing}


def undo_stadium(opts: Path = CORE_OPTS, state: Path = STATE, check_running=retroarch_running) -> list:
    """Puts pak1 back and removes the copies; returns the saves kept (changed by the game)."""
    if check_running():
        raise PrepareError("feche o RetroArch antes.")
    st = _state(state)
    done = st.get("stadium") or {"files": [], "options": {}}
    kept = []
    stamp = time.strftime("%Y%m%d-%H%M")
    for f in done["files"]:
        p = Path(f["path"])
        if not p.exists():
            continue
        if _sha(p) == f["sha"]:
            p.unlink()
        else:
            d = p.parent / f"stadium-saves-{stamp}"
            d.mkdir(exist_ok=True)
            shutil.move(str(p), d / p.name)
            kept.append(str(d / p.name))
    if opts.exists() and done.get("options"):
        lines = []
        for line in opts.read_text(encoding="utf-8").splitlines():
            m = re.match(r'^\s*([\w-]+)\s*=', line)
            if m and m.group(1) in done["options"]:
                v = done["options"][m.group(1)]
                if v is None:
                    continue
                line = f'{m.group(1)} = "{v}"'
            lines.append(line)
        opts.write_text("\n".join(lines) + "\n", encoding="utf-8")
    st.pop("stadium", None)
    _save_state(st, state)
    return kept


# -- Dragon's Crown -------------------------------------------------------------------------

HOOK = ('[ -d /storage/screenbridge/server ] && export DCRT_ADHOC_BCAST="$(cd /storage/screenbridge/server '
        '&& timeout 5 python3 -m screenbridge.lanpeer 2>/dev/null)"; [ -n "$DCRT_ADHOC_BCAST" ] || '
        'unset DCRT_ADHOC_BCAST  ' + MARK)


def dragons_launcher(ports=PORTS) -> Path | None:
    for p in ports:
        if os.path.isdir(os.path.join(p, "dragonscrown")):
            for f in _ls(p):
                if f.lower().endswith(".sh") and "dragon" in f.lower():
                    return Path(p) / f
    return None


def patch_dragons(text: str) -> str:
    if MARK in text:
        return text
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if re.match(r'^\s*\./\$BINARY\b', line) or re.match(r'^\s*\./dcrt', line):
            lines.insert(i, HOOK + "\n")
            return "".join(lines)
    raise PrepareError("o launcher do Dragon's Crown mudou; não sei onde pôr a linha.")


def prepare_dragons(ports=PORTS) -> Path:
    sh = dragons_launcher(ports)
    if not sh:
        raise PrepareError("você não tem o Dragon's Crown no console.")
    text = sh.read_text(encoding="utf-8")
    new = patch_dragons(text)
    if new != text:
        bak = Path(str(sh) + ".antes-screenbridge")
        if not bak.exists():
            shutil.copyfile(sh, bak)
        sh.write_text(new, encoding="utf-8")
    return sh


def undo_dragons(ports=PORTS) -> None:
    sh = dragons_launcher(ports)
    if sh:
        text = sh.read_text(encoding="utf-8")
        new = "".join(l for l in text.splitlines(keepends=True) if MARK not in l)
        if new != text:
            sh.write_text(new, encoding="utf-8")
