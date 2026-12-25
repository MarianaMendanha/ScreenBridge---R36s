"""Keeps a friend's buttons coming through the hub while the game runs.

The menu closes itself (exec) when the game opens, and a relay thread inside it would
end there: P2 would stop at the lobby. So the menu hands each hub session to this small
process, which lives on until the friend leaves or the session ends.

    python3 -m screenbridge.hubrelay SESSION KEY PORT
"""
from __future__ import annotations

import json
import sys


def run(session: str, key: str, port: int) -> int:
    from . import config as config_mod
    from .cloud import Cloud, WSConn, local_addresses, relay_to_local
    url = config_mod.hub_url(config_mod.load())
    if not url:
        print("hubrelay: sem servidor de amigos", file=sys.stderr)
        return 1
    cl = Cloud(url, config_mod.PROJECT_ROOT / "config" / "cloud.json")
    hub_ws = cl.socket(session)
    local = WSConn(f"ws://127.0.0.1:{int(port)}/ws?play={key}")
    offer = json.dumps({"t": "direct", "addrs": local_addresses(), "port": int(port), "key": key})

    def tell(here=True, nick=""):
        # the friend's console tries these first: straight from here it also gets the picture
        if here:
            try:
                hub_ws.send_text(offer)
            except OSError:
                pass
    tell()
    relay_to_local(hub_ws, local, on_peer=tell)
    return 0


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 3:
        print(__doc__.strip().splitlines()[-1].strip(), file=sys.stderr)
        return 2
    try:
        return run(argv[0], argv[1], int(argv[2]))
    except Exception as e:  # noqa: BLE001 - the friend's side shows the drop
        print(f"hubrelay: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
