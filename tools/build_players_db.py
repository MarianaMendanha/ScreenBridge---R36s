"""Build server/screenbridge/data/players.tsv.gz (how many players each game takes).

    git clone --depth 1 --filter=blob:none --sparse https://github.com/libretro/libretro-database
    (cd libretro-database && git sparse-checkout set metadat/maxusers)
    python3 tools/build_players_db.py libretro-database

Source: libretro-database, metadat/maxusers (CC BY-SA 4.0, (c) the libretro
team and contributors). The output keeps that licence; see docs/USAGE.md.

Output, gzip text: comment lines start with "#", a "[system]" line opens each
system (ArchR folder names, several when one dat serves more than one), then
one "name<TAB>players" line per game. Names are normalized as
screenbridge.library.norm_name does, so a ROM's file name is looked up as is.
"""

from __future__ import annotations

import gzip
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
from screenbridge.library import norm_name  # noqa: E402

# libretro dat -> ArchR system folders that hold those games.
SYSTEMS = {
    "Atari - 2600": "atari2600",
    "Atari - 5200": "atari5200",
    "Atari - 7800": "atari7800",
    "Atari - Jaguar": "atarijaguar",
    "Atari - Lynx": "atarilynx",
    "Bandai - WonderSwan": "wonderswan",
    "Bandai - WonderSwan Color": "wonderswancolor",
    "Coleco - ColecoVision": "colecovision",
    "Fairchild - Channel F": "channelf",
    "GCE - Vectrex": "vectrex",
    "Magnavox - Odyssey 2": "odyssey2 videopac",
    "Mattel - Intellivision": "intellivision",
    "Microsoft - MSX": "msx",
    "Microsoft - MSX2": "msx2",
    "NEC - PC Engine - TurboGrafx 16": "pcengine tg16",
    "NEC - PC Engine SuperGrafx": "supergrafx",
    "Nintendo - Family Computer Disk System": "fds",
    "Nintendo - Game Boy": "gb gbh",
    "Nintendo - Game Boy Color": "gbc gbch",
    "Nintendo - Game Boy Advance": "gba gbah",
    "Nintendo - Nintendo 64": "n64",
    "Nintendo - Nintendo Entertainment System": "nes nesh famicom",
    "Nintendo - Satellaview": "satellaview",
    "Nintendo - Sufami Turbo": "sufami",
    "Nintendo - Super Nintendo Entertainment System": "snes snesh sfc snesmsu1",
    "SNK - Neo Geo Pocket": "ngp",
    "SNK - Neo Geo Pocket Color": "ngpc",
    "Sega - 32X": "sega32x",
    "Sega - Game Gear": "gamegear ggh",
    "Sega - Master System - Mark III": "mastersystem",
    "Sega - Mega Drive - Genesis": "megadrive genesis megadriveh genh",
    "Sega - SG-1000": "sg",
    "Epoch - Super Cassette Vision": "scv",
    "Sinclair - ZX Spectrum +3": "zxspectrum",
}

GAME = re.compile(r'game \(\s*comment "((?:[^"\\]|\\.)*)"\s*users (\d+)', re.S)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    db = Path(argv[1])
    src = db / "metadat" / "maxusers"
    try:
        rev = subprocess.run(["git", "-C", str(db), "rev-parse", "--short=12", "HEAD"],
                             capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        rev = "?"
    out = ["# ScreenBridge players database, built by tools/build_players_db.py",
           f"# From libretro-database metadat/maxusers @ {rev}",
           "# Licence: CC BY-SA 4.0 (c) the libretro team and contributors"]
    total = 0
    for dat, folders in sorted(SYSTEMS.items()):
        path = src / f"{dat}.dat"
        if not path.is_file():
            print(f"missing: {path}", file=sys.stderr)
            continue
        games: dict[str, int] = {}
        for name, users in GAME.findall(path.read_text(encoding="utf-8", errors="replace")):
            key = norm_name(name)
            if key:  # regional variants share a name: keep the largest count
                games[key] = max(games.get(key, 0), int(users))
        out.append(f"[{folders}]")
        out += [f"{k}\t{v}" for k, v in sorted(games.items())]
        total += len(games)
    dest = ROOT / "server" / "screenbridge" / "data" / "players.tsv.gz"
    dest.parent.mkdir(exist_ok=True)
    with gzip.GzipFile(dest, "wb", mtime=0) as f:  # reproducible bytes
        f.write(("\n".join(out) + "\n").encode())
    print(f"{dest.relative_to(ROOT)}: {total} games, {dest.stat().st_size // 1024} KiB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
