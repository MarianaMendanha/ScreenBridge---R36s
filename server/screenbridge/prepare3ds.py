"""Melhorias > Pokémon de 3DS / Animal Crossing com amigos: Pocket Native 0.7.5 (the version with
3DS local wireless over the network) next to the ports the console already has.

prepare():
  1. downloads the official Pocket Native 0.7.5 handheld build from its GitHub release and
     checks its SHA-256 (nothing else is downloaded, never a game);
  2. unpacks it into /storage/pocket-native (its own folder: the ports are not touched);
  3. on ArchR, lets it draw with the Mali GPU (liblowhole.so, see data/melhorias/shim/) and stay
     a window under the launcher (engine/run patched; run.original kept);
  4. turns local wireless on;
  5. builds, with Pocket Native's own tool, each wanted game the console's ports already carry
     (games/<title id>/game.3ds; hard-linked, so no copy of the ROM), and copies the port's save
     into it once.
undo() moves Pocket Native's saves to a dated folder beside it and removes the folder it made.
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

PN_VERSION = "0.7.5"
PN_URL = ("https://github.com/whovian64/pocket-native/releases/download/v0.7.5/"
          "pocket-native-handheld-0.7.5-aarch64.zip")
PN_SIZE = 35112425
PN_SHA256 = "14a610d716b0715a8cc83f6c03976ceeba80160dcc9fc4d31c11d0a29871c9f1"

PORTS = ("/storage/roms/ports", "/roms/ports", "/storage/games-external/ports")




# 0.7.5 on the Mali-G31 builds shaders in parts and joins them when drawing: what is not
# joined yet is left out and the game flickers (Animal Crossing, 26/12/2026). The shim makes
# it link whole programs and prepare them all before play (its "Preparing shaders" screen,
# about 45-60 min the first time), as 0.6.5 did; the old marks that say they are prepared go.
# With frames skipped (0.7.5's default on small handhelds) the late passes of a frame (object
# shadows, doors, speech bubbles, the clock) come and go. Animal Crossing runs at 94-99% with none
# skipped once its shaders are whole, so its launcher turns skipping off.
NO_FRAMESKIP = ("export ZAKURO_FRAMESKIP=${ZAKURO_FRAMESKIP:-0}"
                "  # no skipped frames: shadows, doors, bubbles and the clock flickered")


def _cache_dir() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path(os.environ.get("HOME") or "/storage") / ".cache")


def forget_prepared(app: Path, tid: str) -> None:
    """Pocket Native prepares this game's shaders again at its next start."""
    _unlink(app / "saves" / tid / "shaders-built.txt")
    for mark in (_cache_dir() / "zakuro" / "gles").glob("*.precached"):
        _unlink(mark)


_EMPTY_HASH = "cbf29ce484222325"  # 0.7.5's extra key field when it is empty (FNV-1a basis)


def carry_shaders(port_data: Path, pn_data: Path) -> int:
    """The shaders the old port (0.6.x) already met, into Pocket Native 0.7.5's list for that
    game, so it knows them from the start. 0.6.x keys have one field fewer. Returns how many."""
    old = port_data / "shaders.txt"
    if not old.is_file():
        return 0
    new = pn_data / "shaders.txt"
    pn_data.mkdir(parents=True, exist_ok=True)
    lines = new.read_text(encoding="utf-8").splitlines() if new.is_file() else []
    if not lines:
        lines = ["zakuro-gles 5"]
    if lines[0].split()[:1] != ["zakuro-gles"]:
        return 0

    def norm(line: str) -> str:
        key, _, rest = line.partition(" ")
        return key.rsplit(":", 1)[0] + " " + rest

    have = {norm(x) for x in lines[1:] if x.strip()}
    added = []
    old_lines = old.read_text(encoding="utf-8", errors="replace").splitlines()
    if not old_lines or old_lines[0] != lines[0]:
        return 0
    for line in old_lines[1:]:
        key, _, rest = line.partition(" ")
        if not rest or len(key.split(":")) != 26 or key + " " + rest in have:
            continue
        have.add(key + " " + rest)
        added.append(f"{key}:{_EMPTY_HASH} {rest}")
    if added:
        new.write_text("\n".join(lines + added) + "\n", encoding="utf-8")
    vsrc, vdst = port_data / "shaders.txt.vertex", pn_data / "shaders.txt.vertex"
    if vsrc.is_dir():
        vdst.mkdir(exist_ok=True)
        for f in vsrc.iterdir():
            if f.is_file() and not (vdst / f.name).exists():
                shutil.copyfile(f, vdst / f.name)
    return len(added)

def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _unlink(path) -> None:
    """Path.unlink(missing_ok=True) for Python 3.7 (the console may have it)."""
    try:
        path.unlink()
    except FileNotFoundError:
        pass

def _ports_root(ports=PORTS) -> Path:
    return Path(next((p for p in ports if os.path.isdir(p)), ports[0]))


# beside the ports, hidden from the menu: on the same partition as the games, so they are
# hard-linked, not copied (on ArchR /storage/roms is its own partition)
def _base() -> Path:
    """Where Pocket Native 0.7.5 lives: SB_PN_DIR, or the folder named in ports/.pocket-native-dir
    (a console whose games card has no room keeps it on /storage), or ports/.pocket-native."""
    if os.environ.get("SB_PN_DIR"):
        return Path(os.environ["SB_PN_DIR"])
    default = _ports_root() / ".pocket-native"
    try:
        named = (_ports_root() / ".pocket-native-dir").read_text(encoding="utf-8").strip()
        if named and (Path(named) / "Pocket Native").is_dir():
            return Path(named)
    except OSError:
        pass
    return default


BASE = _base()
MARK = "# ScreenBridge Melhorias: Pocket Native 0.7.5 com modo sem fio"
SHIM_SRC = Path(__file__).resolve().parent / "data" / "melhorias" / "shim" / "liblowhole.so"
PORT_GLOB = "*/games/{tid}/game.3ds"
FREE_NEEDED = 400 << 20        # unpacked app (~120 MB) + builds; the ROMs are hard links

POKEMON = ("0004000000055D00", "0004000000055E00", "0004000000164800", "0004000000175E00",
           "00040000001B5000", "00040000001B5100", "000400000011C400", "000400000011C500")
NEW_LEAF = ("0004000000086400",)
# Animal Crossing keeps two copies (26/12/2026): 0.7.5 visits friends but flickers (shadows,
# bubbles, the clock come and go: a 0.7.x bug, not shaders or a speedup), 0.6.5 has no
# wireless but draws every frame whole. The port's own shortcut stays on its 0.6.5 and
# ScreenBridge's "Visitar ilha dos amigos" opens 0.7.5 (.pocket-native/visitar/<the shortcut>);
# both copy the newer save over the other first.
TWO_COPIES = NEW_LEAF
VISIT = " (visitar amigos)"
SYNC_SRC = Path(__file__).resolve().parent / "data" / "melhorias" / "sync-save.sh"


class PrepareError(Exception):
    pass


def app_dir(base: Path = BASE) -> Path:
    return base / "Pocket Native"


def find_sources(tids, ports=PORTS) -> dict:
    """{title id: game.3ds inside a port} for the wanted games this console has."""
    out = {}
    for tid in tids:
        for root in ports:
            hits = sorted(glob.glob(os.path.join(root, PORT_GLOB.format(tid=tid))))
            if hits:
                out[tid] = Path(hits[0])
                break
    return out


# -- engine/run: the ArchR lines (same as tested on two R36S, Dec 2026) ----------------------
NOX = '''# ArchR (ScreenBridge): no real libX11, so SDL/EGL do not try X11 (as the 0.6.5 ports' run.sh)
nox=/storage/.config/pocket-native-nox11
mkdir -p "$nox"
if [ ! -L "$nox/libX11-xcb.so.1" ]; then
    printf 'not an elf\\n' > "$nox/libX11.so.6"
    ln -sfn libX11.so.6 "$nox/libX11.so"
    ln -sfn libX11.so.6 "$nox/libX11-xcb.so.1"
fi
export LD_LIBRARY_PATH="$nox${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export ZAKURO_FAST=1 ZAKURO_KMS=${ZAKURO_KMS:-1} ZAKURO_ROOT="$root"'''
RUN_EDITS = (
    ('export ZAKURO_FAST=1 ZAKURO_KMS=1 ZAKURO_ROOT="$root"', NOX),
    ('es=$(pgrep -f "^/usr/bin/emulationstation/emulationstation( |$)" || true)',
     '[ -d /storage/screenbridge/server ] && (cd /storage/screenbridge/server && timeout 5 python3 -m '
     'screenbridge.pnpeers "$root/config/settings.toml") 2>/dev/null  # ScreenBridge: friends in Passersby\n'
     '[ -f "{shim}" ] && [ "$PN_SHIM" != 0 ] && export LD_PRELOAD="{shim}"${{LD_PRELOAD:+:$LD_PRELOAD}}'
     '  # ArchR (ScreenBridge): Mali below 8 GiB\n'
     'es=$(pgrep -f "^/usr/bin/archr-launcher( |$)" || pgrep -f "^/usr/bin/emulationstation/emulationstation( |$)"'
     ' || true)  # ArchR'),
    ('if systemctl is-active -q sway.service 2>/dev/null && command -v chvt >/dev/null; then',
     'if {{ [ -n "$PN_VT" ] || ! pgrep -f "^/usr/bin/archr-launcher( |$)" >/dev/null; }} && '
     'systemctl is-active -q sway.service 2>/dev/null && command -v chvt >/dev/null; then'
     '  # ArchR (ScreenBridge): stays a Wayland window under the launcher'),
)


def patch_run(text: str, shim: str) -> str:
    """The three ArchR edits; raises if this run script is not the one they were made for."""
    for old, new in RUN_EDITS:
        if text.count(old) != 1:
            raise PrepareError("o Pocket Native mudou e esta preparação não serve para ele.")
        text = text.replace(old, new.format(shim=shim) if "{shim}" in new or "{{" in new else new)
    return text


def set_settings(text: str, values: dict) -> str:
    """settings.toml: top-level `key = value` lines set or added (before the first [table])."""
    lines = text.splitlines()
    first_table = next((i for i, l in enumerate(lines) if l.startswith("[")), len(lines))
    for key, val in values.items():
        v = json.dumps(val) if not isinstance(val, bool) else ("true" if val else "false")
        pat = re.compile(r"^\s*" + re.escape(key) + r"\s*=")
        idx = next((i for i, l in enumerate(lines[:first_table]) if pat.match(l)), None)
        if idx is None:
            lines.insert(first_table, f"{key} = {v}")
            first_table += 1
        else:
            lines[idx] = f"{key} = {v}"
    return "\n".join(lines) + "\n"


def _free(path: Path) -> int:
    p = path
    while not p.exists():
        p = p.parent
    return shutil.disk_usage(str(p)).free


BUILD_ROOM = 150 << 20    # what one game's build leaves on the card, about


def _can_link(d: Path) -> bool:
    """Hard links work here (ext4 yes; the FAT/exFAT roms card no: the game is copied)."""
    a, b = d / ".sb-linktest", d / ".sb-linktest2"
    try:
        a.write_bytes(b"")
        os.link(a, b)
        return True
    except OSError:
        return False
    finally:
        _unlink(a)
        _unlink(b)


def games_status(tids=POKEMON, base: Path = BASE, ports=PORTS) -> dict:
    """For the Melhorias list: each game this console has, whether 0.7.5 already has it, and
    the room preparing it would take (a copy when the port is on another partition)."""
    sources = find_sources(tids, ports)
    app = app_dir(base)
    free = _free(base)
    install = 0 if app.exists() else FREE_NEEDED
    try:
        dev = os.stat(base if base.exists() else base.parent).st_dev
    except OSError:
        dev = None
    links = _can_link(base if base.exists() else base.parent)   # FAT/exFAT cards: always a copy
    rows = []
    for tid, src in sources.items():
        done = (app / "games" / tid / "title.so").exists() or (app / "games" / tid / "built.txt").exists()
        need = 0
        if not done:
            need = BUILD_ROOM
            try:
                if not links or dev is None or os.stat(src).st_dev != dev:
                    need += src.stat().st_size + (100 << 20)
            except OSError:
                pass
        rows.append({"tid": tid, "done": done, "need": need})
    for tid in tids:                   # ready in 0.7.5 with no port of its own left (its ROM moved)
        if tid not in sources and ((app / "games" / tid / "title.so").exists()
                                   or (app / "games" / tid / "built.txt").exists()):
            rows.append({"tid": tid, "done": True, "need": 0})
    return {"rows": rows, "free": free, "install": install}


def _unzip(zpath: Path, into: Path) -> None:
    if shutil.which("unzip"):
        r = subprocess.run(["unzip", "-q", "-o", str(zpath), "-d", str(into)], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT)
        if r.returncode == 0:
            return
    with zipfile.ZipFile(zpath) as z:   # keeps the exec bits zipfile itself drops
        for info in z.infolist():
            out = z.extract(info, into)
            mode = (info.external_attr >> 16) & 0o777
            if mode:
                os.chmod(out, mode)


def manifest_path(base: Path = BASE) -> Path:
    return base / "screenbridge.json"


def read_manifest(base: Path = BASE) -> dict:
    try:
        return json.loads(manifest_path(base).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def prepare(tids, name: str = "", progress=lambda stage, frac: None, base: Path = BASE,
            ports=PORTS, opener=None) -> dict:
    """Install (once) and build the wanted games. Returns {"built": [...], "skipped": {...}}."""
    from . import updater
    last = [None]
    shown = progress

    def progress(stage, frac):     # once per stage and whole percent (the download calls per chunk)
        k = (stage, int(frac * 100))
        if k != last[0]:
            last[0] = k
            shown(stage, frac)
    sources = find_sources(tids, ports)
    if not sources:
        raise PrepareError("você não tem nenhum desses jogos no console.")
    app = app_dir(base)
    made = not app.exists()
    if made:
        if FREE_NEEDED and _free(base) < FREE_NEEDED:
            raise PrepareError("falta espaço no cartão (precisa de uns 400 MB livres).")
        base.mkdir(parents=True, exist_ok=True)
        zpath = base / ".pocket-native.zip"
        progress("Baixando o Pocket Native", 0.0)
        info = {"url": PN_URL, "size": PN_SIZE, "sha256": PN_SHA256}
        updater.download(info, zpath, lambda d, t: progress("Baixando o Pocket Native", 0.4 * d / max(1, t)),
                         opener=opener)
        progress("Instalando", 0.42)
        try:
            _unzip(zpath, base)
        finally:
            _unlink(zpath)
        man = {"version": PN_VERSION, "made": True, "games": [], "at": time.time()}
    else:
        man = read_manifest(base) or {"version": PN_VERSION, "made": False, "games": []}
    engine = app / "engine"
    run = engine / "run"
    shim_dst = base / "shim" / "liblowhole.so"     # every time: an update brings a newer one
    shim_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SHIM_SRC, shim_dst)
    if not (engine / "run.original").exists():
        orig = run.read_text(encoding="utf-8")
        patched = patch_run(orig, str(shim_dst))
        (engine / "run.original").write_text(orig, encoding="utf-8")
        run.write_text(patched, encoding="utf-8")
        os.chmod(run, 0o755)
    for tool in ("pocket-native", "run", "tools/3dsrecomp"):
        p = engine / tool
        if p.exists():
            os.chmod(p, 0o755)
    cfg = app / "config" / "settings.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    old = cfg.read_text(encoding="utf-8") if cfg.exists() else ""
    vals = {"local_wireless": True, "wireless_port": 24880}
    if name:
        vals["name"] = name[:10]
    cfg.write_text(set_settings(old, vals), encoding="utf-8")
    built, skipped = [], {}
    todo = [t for t in sources if not (app / "games" / t / "title.so").exists()
            and not (app / "games" / t / "built.txt").exists()]
    for k, tid in enumerate(todo):
        frac0 = 0.45 + 0.5 * k / max(1, len(todo))
        progress(f"Preparando jogo {k + 1} de {len(todo)}", frac0)
        src = base / "fontes" / f"{tid}.3ds"
        src.parent.mkdir(parents=True, exist_ok=True)
        if not src.exists():
            try:
                os.link(sources[tid], src)      # same partition: no copy, the port keeps its file
            except OSError:
                need = sources[tid].stat().st_size + (100 << 20)
                if _free(src.parent) < need:
                    skipped[tid] = "falta espaço para uma cópia do jogo"
                    continue
                shutil.copyfile(sources[tid], src)
        r = subprocess.run(["nice", str(engine / "tools" / "3dsrecomp"), "add", str(app), str(src), "move",
                            "--titles", str(engine / "titles")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if r.returncode != 0:
            skipped[tid] = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or ["falhou"]
            _unlink(src)
            continue
        built.append(tid)
        # the port's save, once (Pocket Native keeps its own from then on)
        port_user = sources[tid].parent / "data" / "user"
        pn_user = app / "saves" / tid / "user"
        if port_user.is_dir() and not pn_user.exists():
            shutil.copytree(port_user, pn_user)
        carry_shaders(sources[tid].parent / "data", app / "saves" / tid)
    root = Path(ports[0]) if ports is not PORTS else _ports_root(ports)
    launchers = set(man.get("launchers", []))
    repointed = dict(man.get("repointed", {}))
    whole = set(man.get("whole_shaders", []))
    for tid in set(built) | set(t for t in sources if t not in todo):
        if tid not in whole:
            forget_prepared(app, tid)
            whole.add(tid)
        extra = NO_FRAMESKIP + "\n" if tid in NEW_LEAF else ""
        body = f'#!/bin/bash\n{MARK}\n{extra}exec bash "{app}/engine/run" {tid}\n'
        # one entry per game: the port's own shortcut (its name) now opens 0.7.5; the old
        # one is kept beside the app and comes back on undo. A port's shortcut names its
        # folder ("PokemonX3DS/run.sh") or says pocket-native.
        port = tid in sources and sources[tid].parent.parent.parent.name
        olds = [sh for sh in sorted(root.glob("*.sh"))
                if MARK not in _text(sh) and tid in _text(sh)
                and ("pocket-native" in _text(sh).lower() or (port and f"{port}/" in _text(sh)))]
        for sh in olds:
            keep = base / "atalhos-originais" / sh.name
            keep.parent.mkdir(parents=True, exist_ok=True)
            if not keep.exists():
                shutil.copy2(sh, keep)
            repointed[str(sh)] = str(keep)
        if tid in TWO_COPIES and tid in sources:
            sync = base / "sync-save.sh"
            shutil.copyfile(SYNC_SRC, sync)
            mine = [Path(x) for x in set(repointed) if tid in _text(Path(x))]
            for sh in mine:
                keep = Path(repointed[str(sh)])
                if not keep.is_file():
                    continue
                pair = (f'bash "{sync}" "{sources[tid].parent / "data" / "user"}" '
                        f'"{app / "saves" / tid / "user"}"\n')
                orig = re.sub(r"^#!.*\n", "", _text(keep))
                solo = f"#!/bin/bash\n{MARK} (0.6.5 sem piscar; o mesmo save do Visitar ilha dos amigos)\n{pair}{orig}"
                visit = base / "visitar" / sh.name     # ScreenBridge's "Visitar ilha dos amigos"
                visit.parent.mkdir(parents=True, exist_ok=True)
                _unlink(sh.with_name(sh.stem + VISIT + ".sh"))   # not a second entry in Ports
                vbody = f"#!/bin/bash\n{MARK}\n{pair}{extra}exec bash \"{app}/engine/run\" {tid}\n"
                for path, text in ((sh, solo), (visit, vbody)):
                    if _text(path) != text:
                        path.write_text(text, encoding="utf-8")
                        os.chmod(path, 0o755)
                launchers.add(str(visit))
            if mine:
                visits = {str(base / "visitar" / x.name) for x in mine}
                for x in list(launchers):   # a "(com amigos)" one from 0.2.50 goes
                    if x not in visits and x not in repointed and tid in _text(Path(x)) \
                            and MARK in _text(Path(x)):
                        _unlink(Path(x))
                        launchers.discard(x)
                continue
        for sh in olds:
            sh.write_text(body, encoding="utf-8")
            os.chmod(sh, 0o755)
        mine = [Path(x) for x in launchers | set(repointed) if tid in _text(Path(x))]
        if olds or any(str(x) in repointed for x in mine):
            for x in mine:              # a "(com amigos)" one from 0.2.50 goes: one entry per game
                if str(x) not in repointed and MARK in _text(x):
                    _unlink(x)
                    launchers.discard(str(x))
                elif str(x) in repointed and MARK in _text(x) and _text(x) != body:
                    x.write_text(body, encoding="utf-8")    # an update brings the current launcher
            continue
        try:
            nm = (app / "games" / tid / "name.txt").read_text(encoding="utf-8").strip().splitlines()[0]
        except (OSError, IndexError):
            nm = tid
        nm = re.sub(r'[\\/:*?"<>|]', "", nm)[:60] or tid
        sh = next((x for x in mine if MARK in _text(x)), root / f"{nm}.sh")
        if not sh.exists() or MARK in _text(sh):
            sh.write_text(body, encoding="utf-8")
            os.chmod(sh, 0o755)
            launchers.add(str(sh))
    man["whole_shaders"] = sorted(whole)
    man["repointed"] = repointed
    man["launchers"] = sorted(launchers)
    man["games"] = sorted(set(man.get("games", [])) | set(built) | set(t for t in sources if t not in todo))
    manifest_path(base).write_text(json.dumps(man, indent=1), encoding="utf-8")
    progress("Pronto", 1.0)
    return {"built": built, "skipped": skipped, "games": man["games"]}


def undo(base: Path = BASE) -> Path | None:
    """Pocket Native's saves go to a dated folder beside it (never deleted); the folder this
    preparation made is removed. Returns where the saves went (None if there were none)."""
    man = read_manifest(base)
    app = app_dir(base)
    kept = None
    saves = app / "saves"
    if saves.is_dir() and any(saves.iterdir()):
        kept = base.parent / f"pocket-native-saves-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copytree(saves, kept)
    for sh in man.get("launchers", []):
        try:
            if MARK in Path(sh).read_text(encoding="utf-8", errors="replace"):
                Path(sh).unlink()
        except OSError:
            pass
    for sh, keep in man.get("repointed", {}).items():   # the ports' own shortcuts come back
        try:
            if Path(keep).is_file() and (not Path(sh).exists() or MARK in _text(Path(sh))):
                shutil.copy2(keep, sh)
        except OSError:
            pass
    if man.get("made"):
        shutil.rmtree(base, ignore_errors=True)
    else:
        run = app / "engine" / "run"
        orig = app / "engine" / "run.original"
        if orig.exists():
            os.replace(orig, run)
        _unlink(manifest_path(base))
    return kept
