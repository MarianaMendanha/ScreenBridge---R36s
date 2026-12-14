"""Game saves: copy them to the PC/iPad and back.

Runs as its own process, at the lowest CPU and disk priority, started by the
server for each request, so scanning a card or zipping saves never slows the
picture down. It refuses to work while a game is running: the emulator might
write the same file at the same time.

    python3 -m screenbridge.saves list               JSON: every save found, with its game
    python3 -m screenbridge.saves pack ID... | --all zip on stdout (manifest.json + files)
    python3 -m screenbridge.saves image ID           the game's picture (PSP icon, box art)
    python3 -m screenbridge.saves plan FILE NAME     JSON: what sending FILE would write where
    python3 -m screenbridge.saves apply FILE NAME N… write the chosen plan entries
    python3 -m screenbridge.saves playing            JSON: the game running now, if any

Where saves are (Arch-R, the same for most R36S systems):
  * RetroArch writes in-game saves next to the ROM (.srm, .sav, .dsv, .eep…),
    on either card: TF1 = /storage/roms, TF2 = /storage/games-external;
  * PPSSPP keeps one folder per save in <psp>/PSP/SAVEDATA, named after the
    game's code (ULUS10336DATA0) with PARAM.SFO (game title) and ICON0.PNG.
  * Ports keep their saves inside their own folder (<card>/ports/<game>/...), each
    in its own place: PORT_SAVE_DIRS / PORT_SAVE_GLOBS below say where to look
    (3DS pocket-native, Unity, Stardew, GemRB, Klei, Supergiant...). One port is
    one item with every save file of that game, by its path inside the folder.
    The page asks for them with "list --ports" (older PC apps keep files flat
    and would drop the port's subfolders).
Save states (.state) are not included: they belong to one emulator version.

Sending saves back never loses anything: a file that would be replaced is first
copied to screenbridge/save-backups/<date>/, and nothing is written unless the
user ticked it after seeing the plan.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree

SAVE_EXT = {".srm", ".sav", ".dsv", ".eep", ".fla", ".sra", ".mpk", ".mcd", ".mcr", ".rtc", ".bkr"}
SKIP_DIRS = {"bios", "backups", "ports", "portmaster", "screenshots", "savestates", "music", "bgmusic", "movies",
             "launchimages", "videos", "media", "images", "manuals", "system volume information", "found.000",
             "retroarch-import", "psp", "tools", "themes", "downloads", "lost+found", "nvram", "hi", "cfg",
             "artwork", "samples", "snap", "cheats", "overlays", "shaders"}
SAVE_SUBDIRS = ("backup", "saves", "save")  # DraStic keeps .dsv in nds/backup, next to the ROMs' folder
MAX_DEPTH = 4
MAX_UPLOAD_ITEMS = 2000
MANIFEST = "manifest.json"
KEEP_BACKUPS = 15

CARDS = [("tf1", "Cartão 1 (TF1)", "/storage/roms"), ("tf2", "Cartão 2 (TF2)", "/storage/games-external")]
RA_SAVES = ("ra", "RetroArch", "/storage/.config/retroarch/saves")
if os.environ.get("SCREENBRIDGE_SAVES_CARDS"):  # tests / development: "tf1=/path;tf2=/path"
    CARDS = [(c, f"Cartão {i + 1} ({c.upper()})", p) for i, (c, _, p) in
             enumerate(x.partition("=") for x in os.environ["SCREENBRIDGE_SAVES_CARDS"].split(";") if "=" in x)]
    RA_SAVES = None
SYSTEMS_CFG = ("/storage/.config/archr/systems.cfg", "/usr/share/archr/systems.cfg")

# -- ports ---------------------------------------------------------------------------------
PORTS_DIR = "ports"
PORT_SKIP = {"portmaster", "media", "images", "update", "autoinstall", "covers", "videos", "manuals"}
# folders (any depth up to PORT_DEPTH) whose name says "saves": everything inside is kept
PORT_SAVE_DIRS = {"save", "saves", "savedata", "savegames", "savegame", "shared_prefs"}
# places with a fixed shape (relative to the port folder; glob patterns), files or folders
PORT_SAVE_GLOBS = (
    "games/*/data/user/savedata", "games/*/data/user/extdata",   # 3DS (pocket-native)
    "config/unity3d", "home/*",                                   # Unity / games writing to $HOME
    "conf/user*.dat", "conf/.klei/*/save", "conf/.config/*",      # Hollow Knight, Don't Starve, XDG
    "data/files", "files/Documents",                              # Android-style ports, Hades
    "games/*/Save", "games/*/MPSave",                             # GemRB (Baldur's Gate)
    "*.rxdata", "LastSave.dat", "*savegame*.txt", "*.sav", "*.srm",
)
# never inside a port's saves: big or throwaway things
PORT_NOISE_DIRS = {"logs", "log", "cache", "caches", "shadercache", "shaders", "textures", "analytics", "insights",
                   "crashes", "crashdumps", "gpucache", "save-backups", "backups", "trophies-local", "historico",
                   "il2cpp", "assets", "gamedata", "game_data", "lib", "libs", "runtime", "mods", "unityshadercache",
                   "soundbanks", "decodedbanks", "unity", "mus", "music", "vid", "video", "videos", "sound", "sounds", "audio", "fonts"}
PORT_NOISE_FILES = re.compile(r"(\.log|\.tmp|\.lock|\.pid|\.bak\d*|\.bak-.*|\.orig|\.old|\.prev|\.ogg|\.mp3|\.wav"
                              r"|\.mp4|\.webm|\.bnk|\.wem|\.ini|\.aspx|\.dll|\.so|\.pck|\.png|\.jpe?g)$|^player(-prev)?\.log$"
                              r"|^events\.jsonl$|^output_log|^tombstone_", re.I)
TITLE_ID = re.compile(r"\b(000[0-9A-Fa-f]{13})\b")  # 3DS title id, as the launch scripts pass it
PORT_DEPTH = 4           # how deep to look for a "saves" folder (game data stays out of the walk)
PORT_FILE_MAX = 64 << 20
PORT_ITEM_MAX = 256 << 20
CURRENT_GAME = os.environ.get("SCREENBRIDGE_CURRENT_GAME", "/run/archr/current-game")
SAVING = "/run/archr/saving"
# a game started outside runemu.sh still shows up by its process name
EMULATORS = {"retroarch", "retroarch32", "PPSSPPSDL", "ppsspp", "drastic", "mupen64plus", "pocket-native",
             "flycast", "dolphin-emu", "mednafen", "scummvm", "yabasanshiro", "duckstation", "melonDS",
             "hypseus", "gzdoom", "lzdoom", "amiberry", "dosbox", "solarus", "easyrpg-player", "runemu.sh"}

SYSTEM_NAMES = {  # when systems.cfg is not there (another OS, tests)
    "psx": "PlayStation", "psp": "PSP", "gba": "Game Boy Advance", "gbc": "Game Boy Color", "gb": "Game Boy",
    "nds": "Nintendo DS", "n64": "Nintendo 64", "snes": "Super Nintendo", "sfc": "Super Famicom",
    "nes": "Nintendo", "fc": "Famicom", "megadrive": "Mega Drive", "genesis": "Genesis",
    "mastersystem": "Master System", "gamegear": "Game Gear", "pcengine": "PC Engine", "dreamcast": "Dreamcast",
    "saturn": "Saturn", "segacd": "Sega CD", "neogeo": "Neo Geo", "arcade": "Arcade", "atarilynx": "Atari Lynx",
    "wonderswan": "WonderSwan", "wonderswancolor": "WonderSwan Color", "ngp": "Neo Geo Pocket",
    "ngpc": "Neo Geo Pocket Color", "virtualboy": "Virtual Boy", "pokemini": "Pokémon Mini",
}


class SavesError(Exception):
    pass


# -- is a game running? ------------------------------------------------------------------
def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except (PermissionError, OSError):
        return True


def playing(current: str = CURRENT_GAME, saving: str = SAVING, proc: str = "/proc") -> dict:
    """{"playing": bool, "game": name or ""}. Arch-R's runemu.sh writes the running
    game and its PID to /run/archr/current-game; any emulator process counts too."""
    try:
        lines = Path(current).read_text().splitlines()
        if len(lines) >= 2 and lines[1].strip().isdigit() and _alive(int(lines[1])):
            return {"playing": True, "game": nice_title(Path(lines[0]).stem)}
    except OSError:
        pass
    if os.path.exists(saving):
        return {"playing": True, "game": "salvando o jogo"}
    try:
        for d in os.listdir(proc):
            if d.isdigit():
                try:
                    comm = Path(proc, d, "comm").read_text().strip()
                except OSError:
                    continue
                if comm in EMULATORS:
                    return {"playing": True, "game": comm}
    except OSError:
        pass
    return {"playing": False, "game": ""}


def require_idle():
    p = playing()
    if p["playing"]:
        raise SavesError(f"Feche o jogo no console primeiro ({p['game']}).")


# -- names ---------------------------------------------------------------------------------
_TAGS = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
_HASH = re.compile(r"[.\-_][0-9a-fA-F]{8}([0-9a-fA-F]{24})?$")


def nice_title(stem: str) -> str:
    """"Super Mario 64 (E) (M3) [!]-45676429" -> "Super Mario 64"."""
    s = _HASH.sub("", stem)
    s = _TAGS.sub("", s).strip(" -_.")
    s = re.sub(r"^\d{3,4}\s+", "", s)  # "0010 Super King Kong 1" (numbered packs)
    return s or stem


NAMES_CACHE = os.path.join(tempfile.gettempdir(), "screenbridge-system-names.json")


def system_names() -> dict:
    names = dict(SYSTEM_NAMES)
    for p in SYSTEMS_CFG:
        try:
            mtime = os.path.getmtime(p)
        except OSError:
            continue
        try:  # systems.cfg is big: parsed once, then read from a small cache
            with open(NAMES_CACHE) as f:
                c = json.load(f)
            if c.get("src") == p and c.get("mtime") == mtime:
                names.update(c["names"])
                return names
        except (OSError, ValueError, KeyError):
            pass
        try:
            root = ElementTree.parse(p).getroot()
        except (OSError, ElementTree.ParseError):
            continue
        found = {}
        for sy in root.iter("system"):
            n, f = sy.findtext("name"), sy.findtext("fullname")
            if n and f:
                found[n] = f
        names.update(found)
        try:
            with open(NAMES_CACHE, "w") as f:
                json.dump({"src": p, "mtime": mtime, "names": found}, f)
        except OSError:
            pass
        break
    return names


def parse_sfo(data: bytes) -> dict:
    """PSP PARAM.SFO -> {"TITLE": ..., "SAVEDATA_TITLE": ..., ...} (strings only)."""
    if len(data) < 20 or data[:4] != b"\0PSF":
        return {}
    _, key_start, data_start, n = struct.unpack_from("<IIII", data, 4)
    out = {}
    for i in range(min(n, 64)):
        off = 20 + i * 16
        if off + 16 > len(data):
            break
        k_off, fmt, length, _, d_off = struct.unpack_from("<HHIII", data, off)
        k_end = data.find(b"\0", key_start + k_off)
        key = data[key_start + k_off:k_end].decode("ascii", "replace")
        raw = data[data_start + d_off:data_start + d_off + length]
        if fmt in (0x0204, 0x0004):
            out[key] = raw.split(b"\0", 1)[0].decode("utf-8", "replace").strip()
    return out


# -- finding saves --------------------------------------------------------------------------
def roots(cards=None) -> list:
    """[(card id, label, path)] that exist, each real folder once."""
    seen, out = set(), []
    for cid, label, path in (cards or CARDS):
        try:
            real = os.path.realpath(path)
        except OSError:
            continue
        if os.path.isdir(real) and real not in seen:
            seen.add(real)
            out.append((cid, label, real))
    return out


def psp_dirs(card_roots) -> list:
    """SAVEDATA folders: PPSSPP's on Arch-R first (<card>/psp/PSP/SAVEDATA), then older layouts."""
    out, seen = [], set()
    for cid, label, root in card_roots:
        for rel in ("psp/PSP/SAVEDATA", "PSP/SAVEDATA", "PSP/ppsspp/PSP/SAVEDATA", "psp/ppsspp/PSP/SAVEDATA"):
            p = os.path.join(root, rel)
            try:
                st = os.stat(p)
            except OSError:
                continue
            key = (st.st_dev, st.st_ino)  # exFAT ignores case: psp/ and PSP/ are one folder
            if os.path.isdir(p) and key not in seen:
                seen.add(key)
                out.append((cid, label, root, rel))
    return out


def _id(*parts) -> str:
    return hashlib.sha1("\0".join(parts).encode("utf-8", "surrogateescape")).hexdigest()[:12]


def _image_for(folder: str, stem: str):
    for sub in ("media/images", "media/boxart", "media/covers", "media/box3d", "media/mix", "media/screenshots",
                "images", "media/wheel"):
        for name in (stem, stem + "-image", stem + "-thumb", stem + "-boxart"):
            for ext in (".png", ".jpg", ".jpeg"):
                p = os.path.join(folder, sub, name + ext)
                if os.path.isfile(p):
                    return p
    return None


def _roms_by_stem(folder: str) -> dict:
    out = {}
    try:
        for e in os.scandir(folder):
            if e.is_file() and os.path.splitext(e.name)[1].lower() not in SAVE_EXT and not e.name.startswith("."):
                out.setdefault(os.path.splitext(e.name)[0], e.name)
    except OSError:
        pass
    return out


def _rom_for(save_stem: str, roms: dict):
    """The ROM a save belongs to: same name, or the save's name with a hash added."""
    if save_stem in roms:
        return save_stem
    best = None
    for stem in roms:
        if save_stem.startswith(stem) and (best is None or len(stem) > len(best)):
            rest = save_stem[len(stem):]
            if _HASH.fullmatch(rest) or rest.startswith("."):
                best = stem
    return best


def _file_item(cid, label, root, folder, fname, roms, base, names):
    p = os.path.join(folder, fname)
    try:
        st = os.stat(p)
    except OSError:
        return None
    if st.st_size == 0:
        return None
    stem = os.path.splitext(fname)[0]
    rom_stem = _rom_for(stem, roms)
    system = os.path.relpath(base, root).split(os.sep)[0]
    return {
        "id": _id(cid, p), "ref": f"{cid}:{os.path.relpath(p, root)}", "kind": "file", "system": system,
        "system_name": names.get(system, system), "game": nice_title(rom_stem or stem),
        "detail": fname, "card": cid, "card_label": label,
        "rel": os.path.relpath(p, root), "path": p, "files": 1, "size": st.st_size,
        "mtime": int(st.st_mtime), "has_rom": rom_stem is not None,
        "rom": roms.get(rom_stem, "") if rom_stem else "",
        "image": _image_for(folder, rom_stem or stem) or _image_for(base, rom_stem or stem)
        or (_image_for(os.path.dirname(folder), rom_stem or stem)
            if os.path.basename(folder).lower() in SAVE_SUBDIRS else None),
    }


def _folder_roms(folder):
    roms = _roms_by_stem(folder)
    if os.path.basename(folder).lower() in SAVE_SUBDIRS:
        roms = {**_roms_by_stem(os.path.dirname(folder)), **roms}
    return roms


def _psp_item(cid, label, root, rel_savedata, name, names):
    d = os.path.join(root, rel_savedata, name)
    files, size, mtime = 0, 0, 0
    try:
        for f in os.listdir(d):
            fp = os.path.join(d, f)
            if os.path.isfile(fp):
                st = os.stat(fp)
                files, size, mtime = files + 1, size + st.st_size, max(mtime, int(st.st_mtime))
    except OSError:
        return None
    if not files:
        return None
    try:
        sfo = parse_sfo(Path(d, "PARAM.SFO").read_bytes())
    except OSError:
        sfo = {}
    detail = " · ".join(x for x in (sfo.get("SAVEDATA_TITLE"), sfo.get("SAVEDATA_DETAIL", "").split("\n")[0])
                        if x) or name
    detail = re.sub(r"\s{2,}", " ", detail)
    icon = os.path.join(d, "ICON0.PNG")
    rel = os.path.join(rel_savedata, name)
    return {
        "id": _id(cid, d), "ref": f"{cid}:{rel}", "kind": "psp", "system": "psp",
        "system_name": names.get("psp", "PSP"), "game": sfo.get("TITLE") or name[:9], "code": name,
        "detail": detail[:120], "card": cid,
        "card_label": label + ("" if rel_savedata.startswith("psp/PSP") else " · pasta antiga"),
        "rel": rel, "path": d, "files": files, "size": size, "mtime": mtime,
        "has_rom": True, "rom": "", "image": icon if os.path.isfile(icon) else None,
    }


# -- ports: each game keeps its saves in its own folder -----------------------------------------
def safe_rel(name: str) -> bool:
    """A relative path inside a port's folder ("conf/user1.dat"): no way out, no absolute path."""
    if not name or "\\" in name or "\0" in name or name.startswith("/"):
        return False
    parts = name.split("/")
    return all(p and p not in (".", "..") for p in parts)


def _port_noise(name: str) -> bool:
    return bool(PORT_NOISE_FILES.search(name)) or name.startswith(".sb-")


def _port_collect(folder: str, rel: str, out: dict):
    """Every save-ish file under folder/rel (file or folder) into out {relpath: stat}."""
    p = os.path.join(folder, rel)
    if os.path.isfile(p):
        if not _port_noise(os.path.basename(p)):
            try:
                st = os.stat(p)
            except OSError:
                return
            if 0 < st.st_size <= PORT_FILE_MAX:
                out[rel] = st
        return
    for d, dirs, files in os.walk(p):
        dirs[:] = [x for x in dirs if x.lower() not in PORT_NOISE_DIRS - PORT_SAVE_DIRS and not x.startswith(".nx")]
        for f in files:
            if _port_noise(f):
                continue
            fp = os.path.join(d, f)
            try:
                st = os.stat(fp)
            except OSError:
                continue
            if 0 < st.st_size <= PORT_FILE_MAX:
                out[os.path.relpath(fp, folder).replace(os.sep, "/")] = st


def port_save_files(folder: str) -> dict:
    """{path inside the port folder: stat} of the game's saves."""
    import glob
    out = {}
    for pat in PORT_SAVE_GLOBS:
        for hit in glob.glob(os.path.join(glob.escape(folder), pat)):
            rel = os.path.relpath(hit, folder).replace(os.sep, "/")
            dirs = rel.split("/") if os.path.isdir(hit) else rel.split("/")[:-1]
            if not any(x.lower() in PORT_NOISE_DIRS - PORT_SAVE_DIRS for x in dirs):  # home/il2cpp is the game
                _port_collect(folder, rel, out)
    for d, dirs, files in os.walk(folder):
        depth = d[len(folder):].count(os.sep)
        keep = []
        for x in dirs:
            lx = x.lower()
            if lx in PORT_SAVE_DIRS:
                _port_collect(folder, os.path.relpath(os.path.join(d, x), folder).replace(os.sep, "/"), out)
            elif depth < PORT_DEPTH - 1 and lx not in PORT_NOISE_DIRS and not x.startswith("."):
                keep.append(x)
        dirs[:] = keep
    total, kept = 0, {}
    for rel in sorted(out, key=lambda r: -out[r].st_mtime):  # over the limit: the newest files stay
        total += out[rel].st_size
        if total > PORT_ITEM_MAX:
            break
        kept[rel] = out[rel]
    return kept


_PORT_TITLES: dict = {}


def port_titles(ports_dir: str) -> dict:
    """{port folder: (title, image path)} from the menu's gamelist.xml and the launch scripts."""
    try:
        key = (ports_dir, os.path.getmtime(ports_dir))
    except OSError:
        return {}
    if key in _PORT_TITLES:
        return _PORT_TITLES[key]
    games = {}
    try:
        root = ElementTree.parse(os.path.join(ports_dir, "gamelist.xml")).getroot()
        for g in root.iter("game"):
            path, name = (g.findtext("path") or "").strip(), (g.findtext("name") or "").strip()
            if path.endswith(".sh") and name:
                img = (g.findtext("image") or "").strip()
                games[os.path.basename(path)] = (name, os.path.normpath(os.path.join(ports_dir, img)) if img else None)
    except (OSError, ElementTree.ParseError):
        pass
    try:
        folders = [e.name for e in os.scandir(ports_dir) if e.is_dir() and not e.name.startswith(".")]
        scripts = [e.name for e in os.scandir(ports_dir) if e.is_file() and e.name.endswith(".sh")]
    except OSError:
        folders, scripts = [], []
    out = {}
    for sh in scripts:
        try:
            with open(os.path.join(ports_dir, sh), "rb") as f:
                text = f.read(16384).decode("utf-8", "replace")
        except OSError:
            continue
        # the folder the script runs: the longest folder name it mentions as a path part
        hits = [d for d in folders if d.lower() not in PORT_SKIP and d in text  # cheap test first
                and re.search(r'[/"\'$}]' + re.escape(d) + r'(?:[/"\'\s]|$)', text)]
        if not hits:
            continue
        d = max(hits, key=len)
        title, img = games.get(sh, (nice_title(os.path.splitext(sh)[0]), None))
        img = img if img and os.path.isfile(img) else None
        tid = TITLE_ID.search(text)
        if tid:  # one folder, several 3DS games (pocket-native): one title per game
            out[f"{d}#{tid.group(1).upper()}"] = (title, img)
        if d not in out or sh in games:
            out[d] = (title, img)
    _PORT_TITLES.clear()
    _PORT_TITLES[key] = out
    return out


def _port_games(folder: str) -> list:
    """3DS title ids when one port folder holds several games (pocket-native packs)."""
    try:
        ids = [e.name.upper() for e in os.scandir(os.path.join(folder, "games")) if e.is_dir()
               and TITLE_ID.fullmatch(e.name)]
    except OSError:
        return []
    return sorted(ids) if len(ids) > 1 else []


def _port_item(cid, label, root, name, names, titles=None, tid="", files=None):
    folder = os.path.join(root, PORTS_DIR, name)
    if files is None:
        files = port_save_files(folder)
        if tid:
            files = {k: v for k, v in files.items() if k.upper().startswith(f"GAMES/{tid}/")}
    if not files:
        return None
    if titles is None:
        titles = port_titles(os.path.join(root, PORTS_DIR))
    title, img = titles.get(f"{name}#{tid}" if tid else name,
                            titles.get(name, (nice_title(name), None)) if not tid else (f"{nice_title(name)} ({tid})", None))
    rel = f"{PORTS_DIR}/{name}"
    tops = sorted({f.split("/")[0] if "/" in f else f for f in files})
    detail = ", ".join(tops[:3]) + (f" e mais {len(tops) - 3}" if len(tops) > 3 else "")
    return {
        "id": _id(cid, folder, tid), "ref": f"{cid}:{rel}" + (f"#{tid}" if tid else ""), "kind": "port",
        "system": PORTS_DIR, "system_name": names.get(PORTS_DIR, "Ports"), "game": title,
        "code": name + (f"#{tid}" if tid else ""),
        "detail": f"{len(files)} arquivo(s) em {detail}", "card": cid, "card_label": label,
        "rel": rel, "path": folder, "files": len(files), "size": sum(st.st_size for st in files.values()),
        "mtime": int(max(st.st_mtime for st in files.values())), "has_rom": True, "rom": "",
        "image": img, "pfiles": sorted(files),
    }


def scan_ports(card_roots, names) -> list:
    items = []
    for cid, label, root in card_roots:
        pdir = os.path.join(root, PORTS_DIR)
        if not os.path.isdir(pdir):
            continue
        titles = port_titles(pdir)
        try:
            folders = sorted(e.name for e in os.scandir(pdir) if e.is_dir())
        except OSError:
            continue
        for name in folders:
            if name.startswith(".") or name.lower() in PORT_SKIP:
                continue
            tids = _port_games(os.path.join(pdir, name))
            if not tids:
                it = _port_item(cid, label, root, name, names, titles)
                if it:
                    items.append(it)
                continue
            files = port_save_files(os.path.join(pdir, name))
            for tid in tids:
                sub = {k: v for k, v in files.items() if k.upper().startswith(f"GAMES/{tid}/")}
                it = _port_item(cid, label, root, name, names, titles, tid, sub)
                if it:
                    items.append(it)
    return items


def scan(cards=None, ra_saves=RA_SAVES, ports=False) -> list:
    names = system_names()
    croots = roots(cards)
    items = []
    for cid, label, root in croots:
        try:
            systems = sorted(e.name for e in os.scandir(root) if e.is_dir())
        except OSError:
            continue
        for system in systems:
            if system.lower() in SKIP_DIRS or system.startswith("."):
                continue
            base = os.path.join(root, system)
            for folder, dirs, files in os.walk(base):
                depth = folder[len(base):].count(os.sep)
                dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith(".")
                           and depth < MAX_DEPTH]
                saves = [f for f in files if os.path.splitext(f)[1].lower() in SAVE_EXT and not f.startswith(".")]
                if not saves:
                    continue
                roms = _folder_roms(folder)
                for f in saves:
                    it = _file_item(cid, label, root, folder, f, roms, base, names)
                    if it:
                        items.append(it)
    for cid, label, root, rel in psp_dirs(croots):
        for name in sorted(os.listdir(os.path.join(root, rel))):
            if os.path.isdir(os.path.join(root, rel, name)):
                it = _psp_item(cid, label, root, rel, name, names)
                if it:
                    items.append(it)
    if ports:
        items += scan_ports(croots, names)
    if ra_saves and os.path.isdir(ra_saves[2]):
        for f in sorted(os.listdir(ra_saves[2])):
            p = os.path.join(ra_saves[2], f)
            if os.path.isfile(p) and os.path.splitext(f)[1].lower() in SAVE_EXT and os.path.getsize(p) \
                    and not f.startswith("."):
                st = os.stat(p)
                items.append({"id": _id(ra_saves[0], p), "ref": f"{ra_saves[0]}:{f}", "kind": "file",
                              "system": "retroarch", "system_name": "RetroArch",
                              "game": nice_title(os.path.splitext(f)[0]), "detail": f,
                              "card": ra_saves[0], "card_label": ra_saves[1], "rel": f, "path": p, "files": 1,
                              "size": st.st_size, "mtime": int(st.st_mtime), "has_rom": False, "rom": "",
                              "image": None})
    items.sort(key=lambda i: (i["game"].lower(), i["system_name"], -i["mtime"]))
    return items


def item_from(ref: str, cards=None, ra_saves=RA_SAVES):
    """One save by its "card:relative path" (no scan of the whole card)."""
    cid, _, rel = str(ref).partition(":")
    rel = rel.replace("\\", "/")
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        return None
    names = system_names()
    if ra_saves and cid == ra_saves[0]:
        found = [i for i in scan(cards=[], ra_saves=ra_saves) if i["ref"] == ref]
        return found[0] if found else None
    for c, label, root in roots(cards):
        if c != cid:
            continue
        prel, _, tid = rel.partition("#")
        if os.path.dirname(prel) == PORTS_DIR and os.path.isdir(os.path.join(root, prel)):
            if tid and not TITLE_ID.fullmatch(tid):
                return None
            return _port_item(c, label, root, os.path.basename(prel), names, tid=tid.upper())
        p = os.path.join(root, rel)
        if os.path.isdir(p):
            parent = os.path.dirname(rel)
            if os.path.basename(parent).upper() != "SAVEDATA":
                return None
            return _psp_item(c, label, root, parent, os.path.basename(rel), names)
        if os.path.isfile(p) and os.path.splitext(p)[1].lower() in SAVE_EXT:
            folder = os.path.dirname(p)
            base = os.path.join(root, rel.split("/")[0])
            return _file_item(c, label, root, folder, os.path.basename(p), _folder_roms(folder), base, names)
    return None


def key_of(item: dict) -> str:
    """The same save wherever it is (either card, the PC folder): "psp/<save folder>" or "<system>/<file>"."""
    if item["kind"] == "psp":
        return "psp/" + (item.get("code") or os.path.basename(item["rel"].rstrip("/")))
    if item["kind"] == "port":
        return "port/" + (item.get("code") or os.path.basename(item["rel"].rstrip("/")))
    return f"{item.get('system', '')}/{os.path.basename(item['rel'])}"


def content_hash(pairs) -> str:
    """sha1 over (name, bytes) of a save's files, sorted by name: equal saves, equal hash."""
    h = hashlib.sha1()
    for name, data in sorted(pairs):
        h.update(name.encode("utf-8", "surrogateescape") + b"\0" + hashlib.sha1(data).digest())
    return h.hexdigest()


def item_hash(item: dict) -> str:
    pairs = []
    for path, name in _item_files(item):
        try:
            with open(path, "rb") as f:
                pairs.append((name, f.read()))
        except OSError:
            pass
    return content_hash(pairs)


def public(item: dict, with_hash: bool = True) -> dict:
    """What the page gets (no absolute paths)."""
    out = {k: v for k, v in item.items() if k not in ("path", "image", "pfiles")}
    out["image"] = bool(item.get("image"))
    out["key"] = key_of(item)
    if with_hash:
        out["hash"] = item_hash(item)
    return out


# -- pack -----------------------------------------------------------------------------------------
def _item_files(item: dict) -> list:
    """[(absolute path, name inside the item)]"""
    if item["kind"] == "psp":
        return [(os.path.join(item["path"], f), f) for f in sorted(os.listdir(item["path"]))
                if os.path.isfile(os.path.join(item["path"], f))]
    if item["kind"] == "port":
        return [(os.path.join(item["path"], *f.split("/")), f) for f in item["pfiles"]]
    return [(item["path"], os.path.basename(item["path"]))]


def console_id(path: str = "/etc/machine-id") -> dict:
    """Which console the saves came from: {"id": short and stable, "name": shown to people}.
    The PC app files every backup under it, so saves of two consoles stay apart."""
    import hashlib
    raw = ""
    for p in (os.environ.get("SCREENBRIDGE_MACHINE_ID", ""), path, "/var/lib/dbus/machine-id"):
        if p and os.path.isfile(p):
            try:
                with open(p) as f:
                    raw = f.read().strip()
            except OSError:
                continue
            if raw:
                break
    node = os.uname().nodename if hasattr(os, "uname") else ""
    name = os.environ.get("SCREENBRIDGE_CONSOLE_NAME", "").strip() or node or "Console"
    return {"id": hashlib.sha256((raw or node).encode()).hexdigest()[:12] if (raw or node) else "", "name": name[:60]}


def pack(items: list, out, host: str = "", console: dict = None) -> int:
    """Write a zip of the items to the binary stream `out`; returns how many."""
    manifest = {"screenbridge_saves": 1, "created": int(time.time()), "host": host,
                "console": console or {}, "items": []}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for it in items:
            arc_dir = f"{it['card']}/{it['rel']}" if it["kind"] in ("psp", "port") else f"{it['card']}/{os.path.dirname(it['rel'])}"
            files = []
            for path, name in _item_files(it):
                st = os.stat(path)
                arc = (arc_dir.rstrip("/") + "/" + name).lstrip("/")
                zi = zipfile.ZipInfo(arc, time.localtime(max(st.st_mtime, 315532800))[:6])
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.external_attr = 0o644 << 16
                with open(path, "rb") as f:
                    zf.writestr(zi, f.read())
                files.append({"arc": arc, "name": name, "mtime": int(st.st_mtime), "size": st.st_size})
            meta = {k: it[k] for k in ("kind", "system", "system_name", "game", "detail", "card", "rel", "rom", "code",
                                       "mtime", "card_label") if k in it}
            manifest["items"].append(dict(meta, files=files, key=key_of(it), hash=item_hash(it)))
        zf.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=1))
    return len(items)


# -- plan / apply ------------------------------------------------------------------------------------
def _safe_name(name: str) -> bool:
    return bool(name) and "/" not in name and "\\" not in name and name not in (".", "..") and "\0" not in name


def _find_rom(system: str, save_stem: str, card_roots, prefer_card=""):
    """Folder holding the ROM this save belongs to (saves live next to the ROM)."""
    hits = []
    for cid, label, root in card_roots:
        systems = [system] if system else []
        if not systems:
            try:
                systems = [e.name for e in os.scandir(root) if e.is_dir() and e.name.lower() not in SKIP_DIRS]
            except OSError:
                continue
        for sysname in systems:
            base = os.path.join(root, sysname)
            if not os.path.isdir(base):
                continue
            for folder, dirs, files in os.walk(base):
                depth = folder[len(base):].count(os.sep)
                dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith(".") and depth < MAX_DEPTH]
                roms = _roms_by_stem(folder)
                stem = _rom_for(save_stem, roms)
                if stem:
                    hits.append((cid != prefer_card, cid, label, root, folder, roms[stem], sysname))
    hits.sort(key=lambda h: h[0])
    return hits[0][1:] if hits else None


def _original_place(entry, card_roots):
    """Where the save was when it was copied (from the zip's manifest), if that
    card and folder are here."""
    if not entry.get("card") or not entry.get("rel"):
        return None
    for cid, label, root in card_roots:
        if cid != entry["card"]:
            continue
        rel = entry["rel"].replace("\\", "/")
        if rel.startswith("/") or ".." in rel.split("/"):
            return None
        folder = os.path.join(root, os.path.dirname(rel))
        return (cid, label, root, folder) if os.path.isdir(folder) else None
    return None


def _psp_target(card_roots):
    """PPSSPP's SAVEDATA on Arch-R: <first card with a psp folder>/psp/PSP/SAVEDATA."""
    for cid, label, root in card_roots:
        if os.path.isdir(os.path.join(root, "psp")):
            return cid, label, root, "psp/PSP/SAVEDATA"
    return None


def _port_target(entry, card_roots):
    """The port's folder on the console: the card it came from first, else any card that has it."""
    name = entry.get("rel", "").replace("\\", "/").rstrip("/").split("/")[-1]
    if not _safe_name(name):
        return None
    hits = [(cid != entry.get("card"), cid, label, root) for cid, label, root in card_roots
            if os.path.isdir(os.path.join(root, PORTS_DIR, name))]
    if not hits:
        return None
    _, cid, label, root = sorted(hits, key=lambda h: h[0])[0]
    return cid, label, root, os.path.join(root, PORTS_DIR, name)


def _entries_from_upload(path: str, name: str) -> list:
    """What was sent, as entries: {"kind", "system", "game", "detail", "card", "rel", "files": [(arc|None, name, mtime)]}."""
    lname = name.lower()
    if not zipfile.is_zipfile(path):
        ext = os.path.splitext(lname)[1]
        if ext not in SAVE_EXT or not _safe_name(name):
            raise SavesError("Mande o .zip baixado do ScreenBridge, um arquivo de save (.srm, .sav, .dsv…) "
                             "ou um .zip com pastas de save do PSP.")
        stem = os.path.splitext(name)[0]
        return [{"kind": "file", "system": "", "game": nice_title(stem), "detail": name, "card": "", "rel": "",
                 "files": [(None, name, int(os.path.getmtime(path)))]}]
    with zipfile.ZipFile(path) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > MAX_UPLOAD_ITEMS * 8:
            raise SavesError("Arquivo grande demais.")
        if sum(i.file_size for i in infos) > 512 * 1024 * 1024:
            raise SavesError("Arquivo grande demais (mais de 512 MB descompactado).")
        names = {i.filename for i in infos}
        if MANIFEST in names:
            try:
                man = json.loads(zf.read(MANIFEST))
            except ValueError:
                raise SavesError("O manifest.json do zip está estragado.")
            out = []
            for it in (man.get("items") or [])[:MAX_UPLOAD_ITEMS]:
                ok_name = safe_rel if it.get("kind") == "port" else _safe_name
                files = [(f["arc"], f["name"], int(f.get("mtime") or 0)) for f in it.get("files") or []
                         if f.get("arc") in names and ok_name(f.get("name", ""))]
                if files and it.get("kind") in ("file", "psp", "port"):
                    out.append({"kind": it["kind"], "system": str(it.get("system", "")),
                                "game": str(it.get("game", "")), "detail": str(it.get("detail", "")),
                                "card": str(it.get("card", "")), "rel": str(it.get("rel", "")), "files": files})
            return out
        # no manifest: PSP folders (with PARAM.SFO) and loose save files
        out, psp = [], {}
        sfo_dirs = {n.replace("\\", "/").rsplit("/", 1)[0].lower() for n in names
                    if "/" in n.replace("\\", "/") and n.lower().endswith("/param.sfo")}
        for i in infos:
            parts = [p for p in i.filename.replace("\\", "/").split("/") if p]
            if len(parts) >= 2 and "/".join(parts[:-1]).lower() in sfo_dirs:
                psp.setdefault("/".join(parts[:-1]), []).append(i)
            elif os.path.splitext(parts[-1])[1].lower() in SAVE_EXT and _safe_name(parts[-1]):
                stem = os.path.splitext(parts[-1])[0]
                mt = int(time.mktime(i.date_time + (0, 0, -1)))
                system = parts[-2] if len(parts) >= 2 else ""
                out.append({"kind": "file", "system": system, "game": nice_title(stem), "detail": parts[-1],
                            "card": "", "rel": "", "files": [(i.filename, parts[-1], mt)]})
        for folder, members in psp.items():
            dname = folder.split("/")[-1]
            sfo = {}
            for m in members:
                if m.filename.lower().endswith("param.sfo"):
                    sfo = parse_sfo(zf.read(m))
            files = [(m.filename, m.filename.split("/")[-1], int(time.mktime(m.date_time + (0, 0, -1))))
                     for m in members if _safe_name(m.filename.split("/")[-1])]
            if _safe_name(dname):
                out.append({"kind": "psp", "system": "psp", "game": sfo.get("TITLE") or dname[:9],
                            "detail": sfo.get("SAVEDATA_TITLE") or dname, "card": "", "rel": dname, "files": files})
        return out[:MAX_UPLOAD_ITEMS]


def plan(path: str, name: str, cards=None) -> list:
    """For each save sent: where it would go and what is there now.
    action: "new" | "newer" (sent one is newer) | "older" (console's is newer) |
            "same" | "no_game" (the game is not on the console: nowhere to put it)."""
    croots = roots(cards)
    names = system_names()
    out = []
    for n, e in enumerate(_entries_from_upload(path, name)):
        row = {"n": n, "kind": e["kind"], "game": e["game"] or e["detail"], "detail": e["detail"],
               "system_name": names.get(e["system"], e["system"] or ""), "files": len(e["files"]),
               "mtime": max(f[2] for f in e["files"]) if e["files"] else 0}
        target = None
        if e["kind"] == "port":
            t = _port_target(e, croots)
            if t:
                target = {"dir": t[3], "card_label": t[1], "shown": f"{t[1]}: {os.path.relpath(t[3], t[2])}"}
                row["system_name"] = names.get(PORTS_DIR, "Ports")
        elif e["kind"] == "psp":
            t = _psp_target(croots)
            if t:
                dname = e["rel"].replace("\\", "/").rstrip("/").split("/")[-1]
                if _safe_name(dname):
                    target = {"dir": os.path.join(t[2], t[3], dname), "card_label": t[1],
                              "shown": f"{t[1]}: {t[3]}/{dname}"}
                    row["system_name"] = names.get("psp", "PSP")
        else:
            fname = e["files"][0][1]
            orig = _original_place(e, croots)
            if orig:
                cid, label, root, folder = orig
                target = {"dir": folder, "card_label": label,
                          "shown": f"{label}: {os.path.relpath(os.path.join(folder, fname), root)}"}
                row["system_name"] = names.get(e["system"], e["system"])
            hit = None if target else _find_rom(e["system"], os.path.splitext(fname)[0], croots, e["card"])
            if not target and not hit and e["system"]:
                hit = _find_rom("", os.path.splitext(fname)[0], croots, e["card"])
            if hit:
                cid, label, root, folder, rom, sysname = hit
                sub = next((os.path.join(folder, d) for d in SAVE_SUBDIRS
                            if fname.lower().endswith(".dsv") and os.path.isdir(os.path.join(folder, d))), None)
                folder = sub or folder
                target = {"dir": folder, "card_label": label,
                          "shown": f"{label}: {os.path.relpath(os.path.join(folder, fname), root)}"}
                row["system_name"] = names.get(sysname, sysname)
                row["game"] = nice_title(os.path.splitext(rom)[0])
        if not target:
            row.update(action="no_game", target="",
                       why="O jogo não está no console. Copie o jogo antes e mande o save de novo."
                       if e["kind"] != "port" else "Esse port não está no console. Instale o port antes e mande o save de novo.")
            out.append(row)
            continue
        row["target"] = target["shown"]
        cur = 0
        same = True
        for arc, fname, mt in e["files"]:
            p = os.path.join(target["dir"], fname)
            if os.path.isfile(p):
                cur = max(cur, int(os.path.getmtime(p)))
            else:
                same = False
        row["console_mtime"] = cur
        if not cur:
            row["action"] = "new"
        elif same and _same_content(path, e, target["dir"]):
            row["action"] = "same"
        elif row["mtime"] >= cur:
            row["action"] = "newer"
        else:
            row["action"] = "older"
        row["_dir"] = target["dir"]
        out.append(row)
    # two copies of one save going to the same place (e.g. PSP saves of both cards): the newest wins
    best = {}
    for row in out:
        if row.get("target"):
            k = row["target"]
            if k not in best or row["mtime"] > best[k]["mtime"]:
                best[k] = row
    for row in out:
        if row.get("target") and best[row["target"]] is not row:
            row.update(action="dup", why="Outra cópia do mesmo save; vai a mais nova.")
    return out


def _same_content(path, entry, folder) -> bool:
    try:
        for arc, fname, _ in entry["files"]:
            with open(os.path.join(folder, fname), "rb") as f:
                mine = f.read()
            if arc is None:
                with open(path, "rb") as f:
                    theirs = f.read()
            else:
                with zipfile.ZipFile(path) as zf:
                    theirs = zf.read(arc)
            if mine != theirs:
                return False
        return True
    except OSError:
        return False


def backup_dir(base: str) -> str:
    d = os.path.join(base, time.strftime("%Y-%m-%d_%H-%M-%S"))
    os.makedirs(d, exist_ok=True)
    try:  # keep the newest KEEP_BACKUPS
        old = sorted(x for x in os.listdir(base) if os.path.isdir(os.path.join(base, x)))
        for x in old[:-KEEP_BACKUPS]:
            shutil.rmtree(os.path.join(base, x), ignore_errors=True)
    except OSError:
        pass
    return d


def apply(path: str, name: str, picks, backups: str, cards=None) -> dict:
    require_idle()
    rows = plan(path, name, cards)
    entries = _entries_from_upload(path, name)
    picks = {int(p) for p in picks}
    done, skipped, bdir = [], [], None
    zf = zipfile.ZipFile(path) if zipfile.is_zipfile(path) else None
    try:
        for row in rows:
            if row["n"] not in picks:
                continue
            if row["action"] in ("no_game", "same", "dup"):
                skipped.append({"game": row["game"], "why": row.get("why") or "já é igual ao do console"})
                continue
            folder = row["_dir"]
            os.makedirs(folder, exist_ok=True)
            for arc, fname, mt in entries[row["n"]]["files"]:
                dest = os.path.join(folder, *fname.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                if os.path.isfile(dest):  # keep what was there
                    if bdir is None:
                        bdir = backup_dir(backups)
                    rel = os.path.relpath(dest, "/")
                    os.makedirs(os.path.join(bdir, os.path.dirname(rel)), exist_ok=True)
                    shutil.copy2(dest, os.path.join(bdir, rel))
                data = zf.read(arc) if arc is not None else Path(path).read_bytes()
                fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dest), prefix=".sb-")
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, dest)
                if mt:
                    os.utime(dest, (mt, mt))
            done.append({"game": row["game"], "target": row["target"]})
    finally:
        if zf:
            zf.close()
    try:
        os.sync()
    except AttributeError:
        pass
    return {"ok": True, "done": done, "skipped": skipped, "backup": bdir or ""}


# -- command line (what the server runs) ------------------------------------------------------------
def _low_priority():
    try:
        os.nice(19)
    except OSError:
        pass
    # idle I/O class: the card serves the game and the picture first (ioprio_set, no extra process)
    nr = {"aarch64": 30, "armv7l": 314, "armv8l": 314, "x86_64": 251}.get(os.uname().machine if hasattr(os, "uname") else "")
    if nr and sys.platform.startswith("linux"):
        try:
            import ctypes
            ctypes.CDLL(None, use_errno=True).syscall(nr, 1, 0, 3 << 13)  # IOPRIO_WHO_PROCESS, self, IDLE
        except Exception:  # noqa: BLE001
            pass


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(__doc__)
        return 2
    cmd, args = argv[0], argv[1:]
    _low_priority()
    out = sys.stdout
    try:
        if cmd == "playing":
            json.dump(playing(), out)
        elif cmd == "list":
            p = playing()
            json.dump({"playing": p["playing"], "game": p["game"], "console": console_id(),
                       "items": [public(i) for i in scan(ports="--ports" in args)] if not p["playing"] else []},
                      out, ensure_ascii=False)
        elif cmd == "pack":
            require_idle()
            if args and args[0] == "--all":
                items = scan(ports="--ports" in args)
            else:  # by "card:path" (fast: no scan) or by id
                items = [i for i in (item_from(a) for a in args if ":" in a) if i]
                ids = {a for a in args if ":" not in a}
                if ids:
                    items += [i for i in scan() if i["id"] in ids]
            if not items:
                raise SavesError("Nenhum save escolhido.")
            buf = io.BytesIO()
            pack(items, buf, host=os.uname().nodename if hasattr(os, "uname") else "", console=console_id())
            sys.stdout.buffer.write(buf.getvalue())
        elif cmd == "image":
            item = item_from((args or [""])[0])
            if not item or not item.get("image"):
                raise SavesError("sem imagem")
            sys.stdout.buffer.write(Path(item["image"]).read_bytes())
        elif cmd == "plan":
            require_idle()
            rows = plan(args[0], args[1])
            json.dump({"ok": True, "rows": [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]},
                      out, ensure_ascii=False)
        elif cmd == "apply":
            from . import config as config_mod
            res = apply(args[0], args[1], [a for a in args[2:] if a.isdigit()],
                        str(config_mod.PROJECT_ROOT / "save-backups"))
            json.dump(res, out, ensure_ascii=False)
        else:
            raise SavesError(f"comando desconhecido: {cmd}")
    except SavesError as e:
        sys.stderr.write(str(e) + "\n")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
