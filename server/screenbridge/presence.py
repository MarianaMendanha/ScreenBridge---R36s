"""'Mostrar o que estou jogando': what this console plays, for its friends on the hub.

Off unless the owner turned it on (friends.json, me.show_game). While a game runs, the menu
is not there to talk to the hub, so ScreenBridge's server does it: once a minute, the game's
name and system (never its path, never its ROM). When the game ends, it says so once.
Works for any game ArchR starts (EmulationStation or ScreenBridge): runemu.sh is in both."""
from __future__ import annotations

import os
import threading
import time

from . import library

EVERY = 60.0


def current_run(read=None) -> dict | None:
    """{"name", "system", "path"} of the game runemu.sh is running, or None (path: the ROM or
    port script, for the server's own use only: it never leaves the console)."""
    read = read or library._read_processes
    for _pid, raw in read():
        args = library._proc_args(raw)
        for i, a in enumerate(args[:3]):
            if os.path.basename(a) != "runemu.sh" or i + 1 >= len(args):
                continue
            rom = args[i + 1]
            if os.path.basename(rom).lower() == "screenbridge.sh":
                break
            system = next((x[2:] for x in args[i + 2:] if x.startswith("-P")), "") or \
                os.path.basename(os.path.dirname(rom))
            name = library.clean_name(os.path.splitext(os.path.basename(rom))[0])
            if name:
                return {"name": name, "system": system, "path": rom}
    return None


def current_game(read=None) -> dict | None:
    """{"name", "system"} of the game runemu.sh is running, or None."""
    run = current_run(read)
    return {"name": run["name"], "system": run["system"]} if run else None


class Presence(threading.Thread):
    def __init__(self, friends, cloud, probe=current_game, clock=time.monotonic, sleep=time.sleep):
        super().__init__(daemon=True, name="presence")
        self.friends, self.cloud, self.probe = friends, cloud, probe
        self.clock, self.sleep = clock, sleep
        self.told = None  # what the hub last heard from here

    def on(self) -> bool:
        try:
            return bool(self.friends.reload()["me"].get("show_game"))
        except (OSError, KeyError):
            return False

    def tick(self) -> None:
        cl = self.cloud()
        if not cl:
            return
        game = self.probe() if self.on() else None
        if game:
            cl.heartbeat(game)
            self.told = game
        elif self.told:  # the game ended (or the owner turned it off): clear it once
            cl.heartbeat("")
            self.told = None

    def run(self):
        while True:
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - offline: try again next time
                pass
            self.sleep(EVERY)
