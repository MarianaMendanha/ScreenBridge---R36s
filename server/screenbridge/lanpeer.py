"""Prints the address of the friend's console a LAN game should talk to (one friend: the one
seen most recently whose console has a plain address: the cable or Tailscale). Nothing when
there is none, so the game keeps its own broadcast.

    python3 -m screenbridge.lanpeer [friends.json]
"""

from __future__ import annotations

import ipaddress
import json
import sys
from pathlib import Path

from . import config as config_mod

FRIENDS = config_mod.PROJECT_ROOT / "config" / "friends.json"


def pick(path: Path = FRIENDS) -> str:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    best, seen = "", -1
    for f in (d.get("friends") or {}).values():
        try:
            a = str(ipaddress.ip_address((f.get("host") or "").strip()))
        except ValueError:
            continue
        s = int(f.get("seen_at") or 0)
        if s > seen:
            best, seen = a, s
    return best


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    a = pick(Path(argv[0])) if argv else pick()
    if a:
        print(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
