"""Virtual input devices exposed to emulators through uinput.

These are *additional* devices: the console's physical controls are never
touched by them (the stylus mode only adds events to the real pad, never grabs it).
"""

from __future__ import annotations

from .uinput import (
    ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_SLOT, ABS_MT_TRACKING_ID, ABS_X, ABS_Y, BTN_LEFT, BTN_MIDDLE,
    BTN_RIGHT, BTN_TOOL_FINGER, BTN_TOUCH, EV_ABS, EV_KEY, EV_REL, INPUT_PROP_DIRECT, REL_WHEEL, REL_X, REL_Y,
    UInputDevice,
)

BUTTON_CODES = {0: BTN_LEFT, 1: BTN_MIDDLE, 2: BTN_RIGHT}


class VirtualTouchscreen:
    """Single-touch + MT(type B, 1 slot) touchscreen. udev classifies it as
    ID_INPUT_TOUCHSCREEN; SDL2 and RetroArch (udev driver) can read it."""

    def __init__(self, width: int, height: int):
        self.w, self.h = width, height
        self.dev = UInputDevice(
            "ScreenBridge Touchscreen",
            keys=(BTN_TOUCH, BTN_TOOL_FINGER),
            abs_axes={
                ABS_X: (0, width - 1), ABS_Y: (0, height - 1),
                ABS_MT_SLOT: (0, 0), ABS_MT_TRACKING_ID: (0, 65535),
                ABS_MT_POSITION_X: (0, width - 1), ABS_MT_POSITION_Y: (0, height - 1),
            },
            props=(INPUT_PROP_DIRECT,), product=0x5401,
        )
        self.down = False
        self.track = 0

    def _xy(self, x: float, y: float):
        return round(x * (self.w - 1)), round(y * (self.h - 1))

    def event(self, action: str, x: float, y: float) -> None:
        px, py = self._xy(x, y)
        if action == "down":
            if self.down:
                self.event("up", x, y)
            self.track = (self.track + 1) % 65535
            self.dev.emit([(EV_ABS, ABS_MT_SLOT, 0), (EV_ABS, ABS_MT_TRACKING_ID, self.track),
                           (EV_ABS, ABS_MT_POSITION_X, px), (EV_ABS, ABS_MT_POSITION_Y, py),
                           (EV_ABS, ABS_X, px), (EV_ABS, ABS_Y, py),
                           (EV_KEY, BTN_TOUCH, 1), (EV_KEY, BTN_TOOL_FINGER, 1)])
            self.down = True
        elif action == "move" and self.down:
            self.dev.emit([(EV_ABS, ABS_MT_SLOT, 0), (EV_ABS, ABS_MT_POSITION_X, px), (EV_ABS, ABS_MT_POSITION_Y, py),
                           (EV_ABS, ABS_X, px), (EV_ABS, ABS_Y, py)])
        elif action == "up" and self.down:
            self.dev.emit([(EV_ABS, ABS_MT_SLOT, 0), (EV_ABS, ABS_MT_TRACKING_ID, -1),
                           (EV_KEY, BTN_TOUCH, 0), (EV_KEY, BTN_TOOL_FINGER, 0)])
            self.down = False

    def close(self):
        self.dev.close()


class VirtualAbsMouse:
    """Absolute pointer (like a VM 'tablet' mouse). udev: ID_INPUT_MOUSE.
    The cursor jumps exactly where the user clicked/tapped."""

    def __init__(self, width: int, height: int):
        self.w, self.h = width, height
        self.dev = UInputDevice("ScreenBridge Pointer", keys=(BTN_LEFT, BTN_RIGHT, BTN_MIDDLE),
                                abs_axes={ABS_X: (0, width - 1), ABS_Y: (0, height - 1)}, product=0x5402)
        self.held: set[int] = set()

    def event(self, action: str, x: float, y: float, button: int = 0) -> None:
        px, py = round(x * (self.w - 1)), round(y * (self.h - 1))
        ev = [(EV_ABS, ABS_X, px), (EV_ABS, ABS_Y, py)]
        code = BUTTON_CODES.get(button, BTN_LEFT)
        if action == "down" and code not in self.held:
            ev.append((EV_KEY, code, 1))
            self.held.add(code)
        elif action == "up" and code in self.held:
            ev.append((EV_KEY, code, 0))
            self.held.discard(code)
        self.dev.emit(ev)

    def release_all(self):
        if self.held:
            self.dev.emit([(EV_KEY, c, 0) for c in self.held])
            self.held.clear()

    def close(self):
        self.dev.close()


class VirtualMouse:
    """Classic relative mouse."""

    def __init__(self):
        self.dev = UInputDevice("ScreenBridge Mouse", keys=(BTN_LEFT, BTN_RIGHT, BTN_MIDDLE),
                                rels=(REL_X, REL_Y, REL_WHEEL), product=0x5403)
        self.held: set[int] = set()
        self._fx = self._fy = 0.0

    def move(self, dx: float, dy: float) -> None:
        self._fx += dx
        self._fy += dy
        ix, iy = int(self._fx), int(self._fy)
        self._fx -= ix
        self._fy -= iy
        ev = []
        if ix:
            ev.append((EV_REL, REL_X, ix))
        if iy:
            ev.append((EV_REL, REL_Y, iy))
        if ev:
            self.dev.emit(ev)

    def button(self, button: int, pressed: bool) -> None:
        code = BUTTON_CODES.get(button, BTN_LEFT)
        if pressed and code not in self.held:
            self.held.add(code)
            self.dev.emit([(EV_KEY, code, 1)])
        elif not pressed and code in self.held:
            self.held.discard(code)
            self.dev.emit([(EV_KEY, code, 0)])

    def wheel(self, steps: int) -> None:
        if steps:
            self.dev.emit([(EV_REL, REL_WHEEL, int(steps))])

    def release_all(self):
        for c in list(self.held):
            self.dev.emit([(EV_KEY, c, 0)])
        self.held.clear()

    def close(self):
        self.dev.close()
