"""The console's games that take more than one player (menu › Jogos multiplayer).

Finds every game on the cards (ROMs and Ports) and says how many players it
takes, from, in order of precedence:

  1. the user's own choice, made in the menu (config/games.json);
  2. the scraped <players> in the system's gamelist.xml (and a port's gameinfo.xml);
  3. the libretro database shipped in data/players.tsv.gz, by the ROM's name;
  4. data/multiplayer_extra.json, our own list (ports, PlayStation, arcade).

    python3 -m screenbridge.library            # list what the menu would show
    python3 -m screenbridge.library --all      # every game, with its source

Only reads the cards (the gamelists are never written). A scan of a few
thousand files takes well under a second; the result is kept in
~/.cache/screenbridge/games.json so the menu shows the list at once and rescans behind it.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from xml.etree import ElementTree

from .config import PROJECT_ROOT

DATA = Path(__file__).resolve().parent / "data"
DB_FILE = DATA / "players.tsv.gz"
EXTRA_FILE = DATA / "multiplayer_extra.json"
CONFIG_DIR = PROJECT_ROOT / "config"
OVERRIDES_FILE = CONFIG_DIR / "games.json"
# Rebuilt at will, so outside the install folder (updates replace config/ except the user's files).
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "screenbridge"
CACHE_FILE = CACHE_DIR / "games.json"
CACHE_VERSION = 2   # 2: 3DS ports with local wireless count as 2 players

# Card roots, as ArchR's runemu.sh knows them (second card: /storage/games-external).
ROOTS = ("/storage/roms", "/storage/games-external/roms", "/storage/games-external")
SYSTEMS_CFG = ("/storage/.config/archr/systems.cfg", "/usr/share/archr/systems.cfg",
               "/etc/emulationstation/es_systems.cfg")

# Systems whose second player is another console (link cable / wireless), not a second pad.
LINK = {"gb", "gbh", "gbc", "gbch", "gba", "gbah", "gamegear", "ggh", "ngp", "ngpc", "atarilynx",
        "wonderswan", "wonderswancolor", "nds", "psp", "pokemini"}
# Folders that are not game systems (compared in lower case). fsck's LOST+FOUND on a repaired
# card can hold 100k+ recovered files: never read it.
SKIP_SYSTEMS = {"bios", "tools", "music", "mplayer", "moonlight", "screenshots", "savestates", "portmaster",
                "lost+found", "found.000", "system volume information", "$recycle.bin", "themes",
                "launchimages", "backup", "backups", "saves", "states", "media", "images", "videos"}
MAX_PER_SYSTEM = 5000
MEDIA_DIRS = {"media", "images", "videos", "manuals", "downloaded_images", "snap", "boxart", "wheel"}
NOT_GAMES = {".txt", ".xml", ".png", ".jpg", ".jpeg", ".mp4", ".pdf", ".srm", ".sav", ".state", ".auto",
             ".cfg", ".json", ".ini", ".log", ".dat", ".md", ".nfo", ".db", ".bak", ".rtc", ".ips", ".bps",
             ".ups", ".cht", ".lpl", ".opt", ".rmp", ".mcd", ".ldci", ".zip.tmp", ".so", ".py", ".gz"}
DISC_TRACKS = {".bin", ".img", ".iso", ".wav", ".raw", ".sub"}
DISC_SHEETS = {".cue", ".gdi", ".ccd", ".m3u"}
MAX_DEPTH = 3
MAX_GAMES = 20000

_BRACKETS = re.compile(r"\([^)]*\)|\[[^\]]*\]")
# "021 Contra", "0003 Mortal Kombat 3", "12 - Golden Axe": a collection's numbering, not the title.
_NUMBERED = re.compile(r"^\s*\d{1,4}\s*(?:[-._)]\s*)?(?=\D)")
_ZERO_NUMBERED = re.compile(r"^\s*0\d{0,3}\s*(?:[-._)]\s*)?(?=\D)")
_NOT_ALNUM = re.compile(r"[^0-9a-z]+")


def norm_name(name: str) -> str:
    """Key for matching a ROM to the database: "Super Bomberman 2 (USA) [!].sfc" and
    "Super Bomberman 2 (Europe)" both give "superbomberman2"; "Legend of Zelda, The" too."""
    name = _BRACKETS.sub(" ", name).strip().lower()
    name = re.sub(r",\s*the\b", "", name)
    if name.startswith("the "):
        name = name[4:]
    import unicodedata
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return _NOT_ALNUM.sub("", name.replace("&", "and"))


def name_keys(name: str) -> list:
    """Keys to look a game up by: as named, then without a collection's leading number
    ("021 Contra" -> also "contra"; "1942" stays as is)."""
    keys = [norm_name(name)]
    bare = _NUMBERED.sub("", name, count=1)
    if bare != name and norm_name(bare):
        keys.append(norm_name(bare))
    return [k for k in keys if k]


def clean_name(stem: str) -> str:
    """Title from a file name when there is no gamelist: "Contra (USA)" -> "Contra",
    "021 Contra" -> "Contra" (a number with a leading zero is a collection's numbering)."""
    out = _ZERO_NUMBERED.sub("", stem, count=1) or stem
    out = _BRACKETS.sub("", out).replace("_", " ").strip(" .-")
    return re.sub(r"\s{2,}", " ", out) or stem


def parse_players(text) -> int:
    """'2', '1-4', '1 - 2', '2+', '4 Players' -> the largest number (0 = unknown)."""
    nums = [int(n) for n in re.findall(r"\d+", str(text or "")) if 0 < int(n) <= 16]
    return max(nums) if nums else 0


# -- databases ---------------------------------------------------------------------
_db_lock = threading.Lock()
_db: dict | None = None


def load_db(path: Path = DB_FILE) -> dict:
    """{system folder: {norm name: players}} from data/players.tsv.gz (read once)."""
    global _db
    with _db_lock:
        if _db is not None and path == DB_FILE:
            return _db
        out: dict[str, dict[str, int]] = {}
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                cur: list[dict] = []
                for line in f:
                    line = line.rstrip("\n")
                    if not line or line[0] == "#":
                        continue
                    if line[0] == "[":
                        shared: dict[str, int] = {}  # one table for all the folders of this system
                        cur = [shared]
                        for s in line[1:-1].split():
                            out[s] = shared
                        continue
                    name, _, n = line.partition("\t")
                    for d in cur:
                        d[name] = int(n)
        except OSError:
            pass
        if path == DB_FILE:
            _db = out
        return out


def load_extra(path: Path = EXTRA_FILE) -> dict:
    """{system: {norm name: players}} from our own list (keys normalized here)."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for system, games in raw.items():
        if system.startswith("_") or not isinstance(games, dict):
            continue
        names = {norm_name(k): int(v) for k, v in games.items()}
        for one in system.split():  # "arcade fbn mame": the same list for several folders
            out.setdefault(one, {}).update(names)
    return out


def tip_for(name: str, path: Path = EXTRA_FILE) -> str:
    """A short how-to for joining a game together ("_tips" in our list), or ""."""
    try:
        tips = json.loads(path.read_text(encoding="utf-8")).get("_tips") or {}
    except (OSError, ValueError, AttributeError):
        return ""
    want = norm_name(name or "")
    return next((t for k, t in tips.items() if want and norm_name(k) == want), "")


def load_overrides(path: Path = OVERRIDES_FILE) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data.get("games", {}) if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _int(v) -> int:
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


def lobby_min(game: dict) -> int:
    """How many players the lobby waits for: 2 by default (it is the screen for playing
    together), or the game's own "min_players" in config/games.json; never more than the
    game takes, never less than 1."""
    top = _int(game.get("players")) or 2
    want = _int(game.get("min_players")) or 2
    return max(1, min(want, top))


def save_override(path_key: str, players: int | None = None, hidden: bool | None = None,
                  file: Path = OVERRIDES_FILE, pause: bool | None = None) -> dict:
    """Remember the user's choice for one game (players 0 = back to automatic)."""
    games = load_overrides(file)
    cur = dict(games.get(path_key) or {})
    if players is not None:
        if players > 0:
            cur["players"] = int(players)
        else:
            cur.pop("players", None)
    if hidden is not None:
        if hidden:
            cur["hidden"] = True
        else:
            cur.pop("hidden", None)
    if pause is not None:   # "Pausar o ScreenBridge" while this game runs (gamepause.py)
        if pause:
            cur["pause"] = True
        else:
            cur.pop("pause", None)
    if cur:
        games[path_key] = cur
    else:
        games.pop(path_key, None)
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix(".tmp")
    tmp.write_text(json.dumps({"games": games}, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, file)
    return games


def pause_paths(file: Path = OVERRIDES_FILE) -> set[str]:
    """The games whose run pauses ScreenBridge's picture and sound (config/games.json "pause")."""
    return {k for k, v in load_overrides(file).items() if isinstance(v, dict) and v.get("pause")}


# -- systems.cfg: which extensions each system's folder takes ----------------------
def load_extensions(paths=SYSTEMS_CFG) -> dict:
    """{folder name: {".ext", ...}} from ArchR's systems catalog (ES format)."""
    for p in paths:
        try:
            root = ElementTree.parse(p).getroot()
        except (OSError, ElementTree.ParseError):
            continue
        out = {}
        for sysel in root.iter("system"):
            path = (sysel.findtext("path") or "").rstrip("/")
            exts = (sysel.findtext("extension") or "").lower().split()
            if path and exts:
                out[os.path.basename(path)] = {e if e.startswith(".") else "." + e for e in exts}
        if out:
            return out
    return {}


# -- gamelist.xml / gameinfo.xml -----------------------------------------------------
def read_gamelist(system_dir: str, file: str | None = None) -> dict:
    """{absolute rom path: {name, players, image}}; a broken file gives {}."""
    file = file or os.path.join(system_dir, "gamelist.xml")
    try:
        if os.path.getsize(file) > 8 << 20:
            return {}
        root = ElementTree.parse(file).getroot()
    except (OSError, ElementTree.ParseError):
        return {}
    out = {}
    for g in root.iter("game"):
        rel = (g.findtext("path") or "").strip()
        if not rel:
            continue
        path = os.path.normpath(os.path.join(system_dir, rel))
        image = (g.findtext("thumbnail") or g.findtext("image") or "").strip()
        out[path] = {"name": (g.findtext("name") or "").strip(),
                     "players": parse_players(g.findtext("players")),
                     "image": os.path.normpath(os.path.join(system_dir, image)) if image else ""}
    return out


def find_image(system_dir: str, stem: str) -> str:
    """The cover ArchR's launcher would show (archr-index MediaLookup.image)."""
    for d in ("media/images", "media/covers", "media/boxart", "media/thumbnails", "images"):
        sufs = (".png", ".jpg", ".jpeg") + (("-image.png", "-image.jpg", "-image.jpeg") if d == "images" else ())
        for s in sufs:
            p = os.path.join(system_dir, d, stem + s)
            if os.path.isfile(p):
                return p
    return ""


# -- scan ------------------------------------------------------------------------------
def _files(system: str, system_dir: str, exts: set | None):
    """Game files under one system folder (ports: the launch scripts at the top)."""
    depth_max = 0 if system == "ports" else MAX_DEPTH
    stack = [(system_dir, 0)]
    while stack:
        d, depth = stack.pop()
        try:
            entries = sorted(os.scandir(d), key=lambda e: e.name.lower())
        except OSError:
            continue
        names = {e.name.lower() for e in entries}
        has_sheet = any(os.path.splitext(n)[1] in DISC_SHEETS for n in names)
        for e in entries:
            if e.name.startswith("."):
                continue
            try:
                is_dir = e.is_dir()
            except OSError:
                continue
            ext = os.path.splitext(e.name)[1].lower()
            if is_dir:
                if depth < depth_max and e.name not in MEDIA_DIRS and e.name not in SKIP_SYSTEMS:
                    stack.append((e.path, depth + 1))
                continue
            if system == "ports":
                if ext == ".sh" and e.name != "ScreenBridge.sh":
                    yield e.path
                continue
            if exts is not None:
                if ext not in exts:
                    continue
            elif ext in NOT_GAMES or not ext:
                continue
            if has_sheet and ext in DISC_TRACKS:
                continue  # tracks of a .cue/.gdi/.m3u: the sheet is the game
            yield e.path


def scan(roots=ROOTS, db: dict | None = None, extra: dict | None = None, overrides: dict | None = None,
         extensions: dict | None = None) -> list[dict]:
    """Every game on the cards: [{path, system, name, players, source, image, hidden}].

    players 0 = unknown; source = "voce" | "gamelist" | "libretro" | "lista" | "".
    """
    db = load_db() if db is None else db
    extra = load_extra() if extra is None else extra
    overrides = load_overrides() if overrides is None else overrides
    extensions = load_extensions() if extensions is None else extensions
    games, seen, ports_seen = [], set(), set()
    for root in roots:
        try:
            systems = sorted(os.scandir(root), key=lambda e: e.name)
        except OSError:
            continue
        for s in systems:
            if s.name.lower() in SKIP_SYSTEMS or s.name.startswith(".") or not s.is_dir():
                continue
            # With ArchR's catalog, only its systems' folders (not themes/, backups/, psx-data/...).
            if extensions and s.name not in extensions and s.name != "ports":
                continue
            real = os.path.realpath(s.path)
            if real in seen:  # /storage/games-external and its roms/ can be the same folder
                continue
            seen.add(real)
            system = s.name
            gl = read_gamelist(s.path)
            if system == "ports":
                try:
                    for sub in os.scandir(s.path):
                        if sub.is_dir() and sub.name != "PortMaster":
                            info = os.path.join(sub.path, "gameinfo.xml")
                            if os.path.isfile(info):
                                for k, v in read_gamelist(s.path, info).items():
                                    gl.setdefault(k, v)
                except OSError:
                    pass
            sys_db, sys_extra = db.get(system, {}), extra.get(system, {})
            count = 0
            for path in _files(system, s.path, extensions.get(system) if system != "ports" else None):
                count += 1
                if count > MAX_PER_SYSTEM:
                    break
                stem = os.path.splitext(os.path.basename(path))[0]
                entry = gl.get(path) or {}
                name = entry.get("name") or clean_name(stem)
                keys = name_keys(stem) + [k for k in name_keys(name) if k not in name_keys(stem)]
                if system == "ports":  # the same port on both cards: list it once
                    if keys and keys[0] in ports_seen:
                        continue
                    ports_seen.update(keys[:1])
                players, source = entry.get("players", 0), "gamelist"
                if not players:
                    players, source = next(((t[k], src) for t, src in ((sys_db, "libretro"), (sys_extra, "lista"))
                                            for k in keys if t.get(k)), (0, ""))
                wireless = system == "ports" and _melhorias_3ds(path)
                if wireless and not players:   # 3DS with local wireless: each one on their console
                    players, source = 2, "melhorias"
                ov = overrides.get(path) or {}
                if ov.get("players"):
                    players, source = int(ov["players"]), "voce"
                image = entry.get("image") or ""
                if not image or not os.path.isfile(image):
                    image = find_image(s.path, stem)
                games.append({"path": path, "system": system, "name": name, "players": players,
                              "min_players": _int(ov.get("min_players")),
                              "source": source, "image": image, "hidden": bool(ov.get("hidden")),
                              "pause": bool(ov.get("pause")),
                              "link": system in LINK or wireless})
                if len(games) >= MAX_GAMES:
                    return games
    return games


def _melhorias_3ds(path: str) -> bool:
    """A port shortcut ScreenBridge's Melhorias pointed at Pocket Native 0.7.5 (local wireless)."""
    visit = os.path.join(os.path.dirname(path), ".pocket-native", "visitar", os.path.basename(path))
    if os.path.isfile(visit):          # Animal Crossing: "Visitar ilha dos amigos"
        return True
    try:
        with open(path, "rb") as f:
            return b"ScreenBridge Melhorias" in f.read(400)
    except OSError:
        return False


def multiplayer(games: list[dict], show_all: bool = False) -> list[dict]:
    """What the menu lists: 2+ players and not hidden (all games with show_all),
    most players first, then by name."""
    out = games if show_all else [g for g in games if g["players"] >= 2 and not g["hidden"]]
    return sorted(out, key=lambda g: (-g["players"] if not show_all else 0, g["name"].lower(), g["system"]))


def fingerprint(roots=ROOTS) -> str:
    """Changes when a game or a gamelist is added or removed (folder mtimes, no file reads)."""
    parts = []
    for root in roots:
        try:
            for s in os.scandir(root):
                if s.is_dir():
                    st = s.stat()
                    parts.append(f"{s.path}:{st.st_mtime_ns}")
                    gl = os.path.join(s.path, "gamelist.xml")
                    if os.path.exists(gl):
                        parts.append(f"{gl}:{os.stat(gl).st_mtime_ns}")
        except OSError:
            continue
    try:
        parts.append(f"ov:{OVERRIDES_FILE.stat().st_mtime_ns}")
    except OSError:
        pass
    return str(hash("|".join(sorted(parts))) & 0xFFFFFFFFFFFF)


def load_cache(file: Path = CACHE_FILE) -> tuple[str, list]:
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        if data.get("v") == CACHE_VERSION:
            return data.get("fp", ""), data.get("games", [])
    except (OSError, ValueError, AttributeError):
        pass
    return "", []


def save_cache(fp: str, games: list, file: Path = CACHE_FILE) -> None:
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        tmp = file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"v": CACHE_VERSION, "fp": fp, "t": int(time.time()), "games": games},
                                  ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, file)
    except OSError:
        pass


def refresh(force: bool = False, roots=None, cache_file: Path | None = None, scan_fn=None) -> tuple[list, bool]:
    """(games, rescanned): the cached list when nothing changed on the cards, else a new scan."""
    roots = ROOTS if roots is None else roots
    cache_file = cache_file or CACHE_FILE
    fp = fingerprint(roots)
    old_fp, games = load_cache(cache_file)
    if games and old_fp == fp and not force:
        return games, False
    games = (scan_fn or scan)()
    save_cache(fp, games, cache_file)
    return games, True


# -- launching (ArchR) ------------------------------------------------------------------
RUNEMU = "/usr/bin/runemu.sh"


def controllers_arg(pads) -> str:
    """runemu.sh's --controllers: the launcher's own format (archr-ui controller_arguments),
    first 4 pads in SDL order: " -p1index 0 -p1guid <guid>  -p2index 1 ..."."""
    return "".join(f" -p{p}index {i} -p{p}guid {g} " for p, (i, g) in enumerate(list(pads)[:4], 1))


def launch_args(game: dict, pads=()) -> list[str]:
    """Arguments for runemu.sh, as other launchers pass them (no core: the system's default)."""
    args = [RUNEMU, game["path"], f"-P{game['system']}"]
    ctl = controllers_arg(pads)
    if ctl:
        args.append(f"--controllers={ctl}")
    return args


def can_launch() -> bool:
    return os.access(RUNEMU, os.X_OK)


def _proc_args(raw: bytes) -> list[str]:
    return [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]


def game_kind(raw: bytes) -> str | None:
    """What this process is, when it has to go so only one game stays.

    emulator: RetroArch. launcher: runemu.sh on a ROM. menu: the ScreenBridge menu
    or the shell that comes back to it. The ScreenBridge port itself is neither:
    closing it would drop the session that is about to open the menu."""
    args = _proc_args(raw)
    if not args:
        return None
    base = os.path.basename(args[0])
    if base in ("retroarch", "retroarch32"):
        return "emulator"
    if any("screenbridge.console_ui" in a for a in args):
        return "menu"
    if any(os.path.basename(a) == "runemu.sh" for a in args[:3]):
        if any(os.path.basename(a).lower() == "screenbridge.sh" for a in args):
            return None
        return "launcher"
    return None


def _read_processes() -> list[tuple[int, bytes]]:
    try:
        pids = os.listdir("/proc")
    except OSError:
        return []
    out = []
    for pid in pids:
        if not pid.isdigit():
            continue
        try:
            raw = open(f"/proc/{pid}/cmdline", "rb").read()
        except OSError:
            continue
        out.append((int(pid), raw))
    return out


def _keep_pids() -> set[int]:
    """This process and the port script that started it stay. Everything else may close."""
    keep = {os.getpid()}
    pid = os.getppid()
    seen: set[int] = set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        keep.add(pid)
        try:
            stat = open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace").read()
            pid = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            break
    return keep


def _stop_and_kill(pids: list[int]) -> None:
    """Freeze them first, so a launcher cannot open the menu again while it dies."""
    import signal
    for pid in pids:
        try:
            os.kill(pid, signal.SIGSTOP)
        except OSError:
            pass
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def close_other_games(processes=None, kill=None, keep=None) -> list[int]:
    """One game on the screen. The previous emulator, and a menu left behind by a
    crash, are closed before the next one opens."""
    if processes is None:
        processes = _read_processes()
    if keep is None:
        keep = _keep_pids()
    victims = [pid for pid, raw in processes if pid not in keep and game_kind(raw)]
    if victims and kill is not None:
        kill(victims)
    elif victims:
        _stop_and_kill(victims)
    return victims


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    games = scan()
    shown = games if "--all" in argv else multiplayer(games)
    for g in shown:
        tag = "link" if g["link"] else "local"
        print(f"{g['players'] or '?'}P {tag:5} {g['system']:12} {g['name']}  [{g['source'] or '-'}]")
    print(f"{len(shown)} de {len(games)} jogos", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
