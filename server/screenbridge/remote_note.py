"""A sign on the console's own screen while someone works on it from afar (tests over SSH,
button presses sent by a helper): the owner always knows the console is being touched.

    python3 -m screenbridge.remote_note on "Testes do Claude rodando no console"
    python3 -m screenbridge.remote_note off

"on" writes a small file the ScreenBridge menu looks at once a second and shows as a pill at
the top; with a RetroArch game open, the game's on-screen message says it too (once at the
start and once at the end). No process stays running."""
from __future__ import annotations

import os
import sys

NOTE = "/tmp/screenbridge-remote-note"
DEFAULT = "Testes do Claude rodando no console"


STALE = 15 * 60   # a sign nobody refreshed for this long is left over (a helper that died)


def read(path: str = NOTE) -> str:
    try:
        import time
        if time.time() - os.path.getmtime(path) > STALE:
            return ""
        with open(path, encoding="utf-8") as f:
            return f.read(120).strip()
    except OSError:
        return ""


def _game_open() -> bool:
    try:
        for pid in os.listdir("/proc"):
            if pid.isdigit():
                try:
                    with open(f"/proc/{pid}/comm") as f:
                        if f.read().strip() == "retroarch":
                            return True
                except OSError:
                    continue
    except OSError:
        pass
    return False


def on(text: str = DEFAULT, path: str = NOTE) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write((text or DEFAULT)[:120])
    if _game_open():
        from .netplay import ra_message
        ra_message(text or DEFAULT)


def off(path: str = NOTE) -> None:
    text = read(path)
    try:
        os.remove(path)
    except OSError:
        pass
    if text and _game_open():
        from .netplay import ra_message
        ra_message(text.split(" rodando")[0] + ": terminado")


def main(argv=None) -> int:
    a = list(sys.argv[1:] if argv is None else argv)
    if a[:1] == ["on"]:
        on(" ".join(a[1:]) or DEFAULT)
    elif a[:1] == ["off"]:
        off()
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
