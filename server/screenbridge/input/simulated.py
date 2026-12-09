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

    def __init__(self, pointer: PointerState):
        self.p = pointer
        self.mouse_x, self.mouse_y = 0.5, 0.5
        self.pad_down: set = set()   # console buttons held by the remote controller
        self.pad_sticks: dict = {}

    def modes(self):
        return ["touch", "absmouse", "mouse", "stick", "pad"]

    def pad_button(self, name, pressed):
        (self.pad_down.add if pressed else self.pad_down.discard)(name)

    def pad_stick(self, name, x, y):
        if x or y:
            self.pad_sticks[name] = (x, y)
        else:
            self.pad_sticks.pop(name, None)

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

    def describe(self):
        return {"backend": self.name}

    def close(self):
        pass
