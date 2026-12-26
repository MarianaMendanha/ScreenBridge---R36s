"""Pocket Native's 3DS local wireless finds the other consoles by address (wireless_peers in
config/settings.toml). Run by its engine/run just before a game (the line prepare3ds adds), this
puts there the consoles of every ScreenBridge friend, plus any address the person typed by hand,
so Passersby in the game lists the friends with no IP to type.

Friends met only through the friends server (no address to send to) get a local stand-in
address (127.0.0.11, .12...), and screenbridge.pnrelay carries their packets over the hub.

    python3 -m screenbridge.pnpeers <settings.toml>
"""

from __future__ import annotations

import ipaddress
import json
import re
import sys
from pathlib import Path

from . import config as config_mod
from .prepare3ds import set_settings

FRIENDS = config_mod.PROJECT_ROOT / "config" / "friends.json"


def _addr(host: str) -> str:
    """The friend's address if it is a plain IP (cloud-only friends have none to send to)."""
    host = (host or "").strip()
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return ""


def friend_hosts(path: Path = FRIENDS) -> list:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for f in (d.get("friends") or {}).values():
        a = _addr(f.get("host", ""))
        if a and a not in out:
            out.append(a)
    return out


def cloud_only(path: Path = FRIENDS) -> list:
    """Friends with no plain address but known to the friends server: [(id, stand-in)]."""
    from .pnrelay import stand_in
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    ids = sorted(fid for fid, f in (d.get("friends") or {}).items()
                 if f.get("cloud") and not _addr(f.get("host", "")))
    return [(fid, stand_in(i + 1)) for i, fid in enumerate(ids[:8])]


def current_peers(text: str) -> list:
    m = re.search(r"^\s*wireless_peers\s*=\s*(\[.*?\])\s*$", text, re.M)
    if not m:
        return []
    try:
        return [str(x) for x in json.loads(m.group(1))]
    except ValueError:
        return []


def update(settings: Path, friends: Path = FRIENDS) -> list:
    """Hand-typed peers are kept (remembered in screenbridge-peers.json the first time);
    friends' consoles are added. Returns the list written."""
    settings = Path(settings)
    text = settings.read_text(encoding="utf-8") if settings.exists() else ""
    memo = settings.with_name("screenbridge-peers.json")
    try:
        m = json.loads(memo.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        m = {"manual": current_peers(text), "added": []}
    now = current_peers(text)
    # anything in the file now that we did not add was typed by the person
    manual = [p for p in now if p not in m.get("added", [])] or m.get("manual", [])
    relayed = cloud_only(friends)
    added = [h for h in friend_hosts(friends) + [a for _, a in relayed] if h not in manual]
    peers = manual + added
    if peers != now or "local_wireless = true" not in text:
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(set_settings(text, {"wireless_peers": peers}), encoding="utf-8")
    memo.write_text(json.dumps({"manual": manual, "added": added}), encoding="utf-8")
    return peers


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(__doc__)
        return 2
    try:
        print("wireless_peers:", ", ".join(update(Path(argv[0]))) or "(nenhum)")
    except Exception as e:  # noqa: BLE001  never stop the game from opening
        print("pnpeers:", e)
    try:
        from . import pnrelay
        pairs = cloud_only()
        if pairs and sys.platform.startswith("linux"):
            pnrelay.start(pairs)
            print("pnrelay:", ", ".join(f"{a}" for _, a in pairs))
    except Exception as e:  # noqa: BLE001
        print("pnrelay:", e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
