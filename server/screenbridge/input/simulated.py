"""Simulated input backend for development: no devices, just state that the
synthetic capture source draws (so touch mapping can be verified visually)."""

from __future__ import annotations

import threading
import time

from .stick import StickMapper


class PointerState:
    def __init__(self):
        self.lock = threading.Lock()
        self.x, self.y, self.down = 0.5, 0.75, False
        self.stick = StickMapper()
        self._last_tick = time.monotonic() * 1000.0

    def set(self, x: float, y: float, down: bool | None = None) -> None:
        with self.lock:
            self.x, self.y = x, y
            if down is not None:
                self.down = down

    def position(self):
        # Integrate the simulated stick like an emulator's stylus cursor would.
        with self.lock:
            now = time.monotonic() * 1000.0
            dx, dy = self.stick.tick(now - self._last_tick, now)
            speed = 0.012  # screen fraction per 10 ms at full deflection
            k = (now - self._last_tick) / 10.0
            self.x = min(1.0, max(0.0, self.x + dx * speed * k))
            self.y = min(1.0, max(0.0, self.y + dy * speed * k))
            self._last_tick = now
            return self.x, self.y, self.down


class SimulatedBackend:
    name = "simulated"

    max_players = 4

    def __init__(self, pointer: PointerState):
        self.p = pointer
        self.mouse_x, self.mouse_y = 0.5, 0.5
        self.pad_down: set = set()   # console buttons held by the remote controller (player 1)
        self.pad_sticks: dict = {}
        self.extra: dict = {}        # player 2..4 -> {"down": set, "sticks": dict}

    def modes(self):
        return ["touch", "absmouse", "mouse", "stick", "pad", "players"]

    def ensure_player(self, player):
        if 2 <= player <= self.max_players:
            self.extra.setdefault(player, {"down": set(), "sticks": {}})
            return True
        return player == 1

    def remove_player(self, player):
        self.extra.pop(player, None)

    def players(self):
        return sorted(self.extra)

    def _state(self, player):
        if player == 1:
            return self.pad_down, self.pad_sticks
        self.ensure_player(player)
        st = self.extra[player]
        return st["down"], st["sticks"]

    def pad_button(self, name, pressed, player=1):
        down, _ = self._state(player)
        (down.add if pressed else down.discard)(name)

    def pad_stick(self, name, x, y, player=1):
        _, sticks = self._state(player)
        if x or y:
            sticks[name] = (x, y)
        else:
            sticks.pop(name, None)

    def release_pointer(self):
        with self.p.lock:
            self.p.down = False

    def touch(self, action, x, y):
        self.p.set(x, y, {"down": True, "up": False}.get(action))

    def absmouse(self, action, x, y, button=0):
        self.p.set(x, y, {"down": True, "up": False}.get(action))

    def mouse_move(self, dx, dy):
        with self.p.lock:
            self.p.x = min(1.0, max(0.0, self.p.x + dx))
            self.p.y = min(1.0, max(0.0, self.p.y + dy))

    def mouse_button(self, button, pressed):
        with self.p.lock:
            self.p.down = pressed

    def stick_motion(self, dx, dy):
        with self.p.lock:
            self.p.stick.add_motion(dx, dy, time.monotonic() * 1000.0)

    def stylus(self, pressed):
        with self.p.lock:
            self.p.down = pressed

    def release_all(self):
        with self.p.lock:
            self.p.down = False
        self.pad_down.clear()
        self.pad_sticks.clear()
        for st in self.extra.values():
            st["down"].clear()
            st["sticks"].clear()

    def describe(self):
        return {"backend": self.name}

    def close(self):
        pass
