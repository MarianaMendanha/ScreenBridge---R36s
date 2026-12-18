"""Read menu actions straight from the console's evdev devices (Linux).

Works with any pad driver that uses standard Linux codes (all RK3326 firmwares
do): D-pad buttons or hat, left stick, A/B, Select/Start, and keyboards
(gptokeyb, USB keyboards). Held directions auto-repeat.
"""

from __future__ import annotations

import os
import select
import time

from ..input import uinput as ui

KEY_ESC, KEY_BACKSPACE, KEY_ENTER, KEY_SPACE = 1, 14, 28, 57
KEY_UP, KEY_LEFT, KEY_RIGHT, KEY_DOWN = 103, 105, 106, 108
KEY_PAGEUP, KEY_PAGEDOWN = 104, 109
BTN_DPAD_UP, BTN_DPAD_DOWN, BTN_DPAD_LEFT, BTN_DPAD_RIGHT = 0x220, 0x221, 0x222, 0x223

BUTTONS = {
    BTN_DPAD_UP: "up", BTN_DPAD_DOWN: "down", BTN_DPAD_LEFT: "left", BTN_DPAD_RIGHT: "right",
    KEY_UP: "up", KEY_DOWN: "down", KEY_LEFT: "left", KEY_RIGHT: "right",
    ui.BTN_EAST: "ok",       # A: confirmar
    ui.BTN_SOUTH: "back",    # B: voltar
    ui.BTN_NORTH: "x",       # X (top on the R36S)
    ui.BTN_WEST: "y",        # Y (left on the R36S)
    KEY_ENTER: "ok", KEY_SPACE: "ok",
    ui.BTN_START: "start",   # START: the game's options in Jogos multiplayer
    ui.BTN_SELECT: "quit", KEY_ESC: "quit", ui.BTN_MODE: "quit",  # SELECT: sair do port
    KEY_BACKSPACE: "back",
    ui.BTN_TL: "tab_prev", ui.BTN_TR: "tab_next", KEY_PAGEUP: "tab_prev", KEY_PAGEDOWN: "tab_next",
}
REPEAT_DELAY, REPEAT_RATE = 0.4, 0.12


class Gamepads:
    def __init__(self):
        self.fds: dict[int, dict] = {}
        self.held: dict[str, float] = {}
        if not os.path.isdir("/dev/input"):
            return
        for d in ui.list_devices():
            if d["name"].startswith("ScreenBridge"):
                continue
            if ui.EV_KEY in d["ev"] and (ui.is_gamepad(d) or KEY_ENTER in d["keys"]):
                try:
                    fd = os.open(d["path"], os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
                except OSError:
                    continue
                self.fds[fd] = d
        self.axis_state: dict[tuple, str | None] = {}

    def _press(self, action: str, out: list) -> None:
        out.append(action)
        if action in ("up", "down", "left", "right"):
            self.held[action] = time.monotonic() + REPEAT_DELAY

    def _release(self, action: str) -> None:
        self.held.pop(action, None)

    def _axis(self, fd, code, value, out):
        info = self.fds[fd]["abs"].get(code)
        if not info:
            return
        mn, mx = info[1], info[2]
        if code in (ui.ABS_HAT0X, ui.ABS_HAT0Y):
            norm = value
        else:
            mid, half = (mn + mx) / 2, max(1, (mx - mn) / 2)
            norm = (value - mid) / half
            norm = -1 if norm < -0.6 else 1 if norm > 0.6 else 0
        horiz = code in (ui.ABS_X, ui.ABS_HAT0X)
        action = None if norm == 0 else (("left" if norm < 0 else "right") if horiz else ("up" if norm < 0 else "down"))
        prev = self.axis_state.get((fd, code))
        if action != prev:
            if prev:
                self._release(prev)
            if action:
                self._press(action, out)
            self.axis_state[(fd, code)] = action

    def poll(self, timeout: float = 0.0) -> list[str]:
        out: list[str] = []
        if self.fds:
            r, _, _ = select.select(list(self.fds), [], [], timeout)
            size = ui.INPUT_EVENT.size
            for fd in r:
                try:
                    data = os.read(fd, size * 64)
                except OSError:
                    continue
                for off in range(0, len(data) - size + 1, size):
                    _s, _u, t, c, v = ui.INPUT_EVENT.unpack_from(data, off)
                    if t == ui.EV_KEY and c in BUTTONS:
                        if v == 1:
                            self._press(BUTTONS[c], out)
                        elif v == 0:
                            self._release(BUTTONS[c])
                    elif t == ui.EV_ABS and c in (ui.ABS_X, ui.ABS_Y, ui.ABS_HAT0X, ui.ABS_HAT0Y):
                        self._axis(fd, c, v, out)
        elif timeout:
            time.sleep(timeout)
        now = time.monotonic()
        for action, due in list(self.held.items()):
            if now >= due:
                out.append(action)
                self.held[action] = now + REPEAT_RATE
        return out

    def close(self):
        for fd in self.fds:
            os.close(fd)
        self.fds.clear()
