"""'Pausar o ScreenBridge' while chosen games run (X/START Ajustes on a game: config/games.json "pause").

Heavy games (Silksong, ...) want every bit of the console's CPU. While one of the games the owner
marked runs, the server stops capturing and encoding the screen and the sound for everybody (the
viewers are told why); the controls (P2..P4 pads, buttons, touch) keep working. When the game ends,
the picture comes back by itself. Works for any game ArchR starts (EmulationStation or ScreenBridge):
runemu.sh is in both (presence.current_run).
"""
from __future__ import annotations

import os
import threading
import time

from . import library, presence

EVERY = 3.0   # seconds between looks at the running game


def _same(a: str, b: str) -> bool:
    if a == b:
        return True
    try:
        return os.path.realpath(a) == os.path.realpath(b)
    except OSError:
        return False


def paused_game(run: dict | None, paths) -> str | None:
    """The running game's name when it is one of `paths`, else None."""
    if not run or not run.get("path"):
        return None
    rom = run["path"]
    for p in paths:
        # the same port can sit on either card (/roms and /storage/roms): match the file too
        if _same(rom, p) or (os.path.basename(rom) == os.path.basename(p)
                             and os.path.basename(os.path.dirname(rom)) == os.path.basename(os.path.dirname(p))):
            return run.get("name") or os.path.basename(rom)
    return None


class GamePause(threading.Thread):
    """Calls on_change(name) when a marked game starts and on_change(None) when it ends."""

    def __init__(self, on_change, probe=presence.current_run, paths=library.pause_paths,
                 sleep=time.sleep, every: float = EVERY):
        super().__init__(daemon=True, name="gamepause")
        self.on_change, self.probe, self.paths = on_change, probe, paths
        self.sleep, self.every = sleep, every
        self.current: str | None = None

    def tick(self) -> None:
        marked = self.paths()
        now = paused_game(self.probe(), marked) if marked else None
        if now != self.current:
            self.current = now
            self.on_change(now)

    def run(self):
        while True:
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - a bad games.json or /proc hiccup: look again soon
                pass
            self.sleep(self.every)
