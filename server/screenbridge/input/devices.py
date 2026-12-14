"""Virtual input devices exposed to emulators through uinput.

These are *additional* devices: the console's physical controls are never
touched by them (the stylus mode only adds events to the real pad, never grabs it).
"""

from __future__ import annotations

from .stick import to_axis
from .uinput import (
    ABS_HAT0X, ABS_HAT0Y, ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_SLOT, ABS_MT_TRACKING_ID, ABS_RX, ABS_RY,
    ABS_RZ, ABS_X, ABS_Y, ABS_Z, BTN_EAST, BTN_LEFT, BTN_MIDDLE, BTN_MODE, BTN_NORTH, BTN_RIGHT, BTN_SELECT,
    BTN_SOUTH, BTN_START, BTN_THUMBL, BTN_THUMBR, BTN_TL, BTN_TOOL_FINGER, BTN_TOUCH, BTN_TR, BTN_WEST, BUS_USB,
    EV_ABS, EV_KEY, EV_REL, INPUT_PROP_DIRECT, REL_WHEEL, REL_X, REL_Y, UInputDevice,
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


# -- extra players ---------------------------------------------------------------
# P2..P4 are separate pads (P1 stays the console's own pad, input/merge.py).
# They present themselves as a wired Xbox 360 pad, exactly as the kernel's xpad
# driver reports one: ArchR already ships the RetroArch autoconfig
# ("Microsoft X-Box 360 pad.cfg") and SDL/PortMaster know its mapping, so
# nothing has to be installed on the console. Tested on the R36S (Arch-R
# 3.1.x, 2026-12-14): the launcher hands it to the game as player 2, RetroArch
# shows "Xbox 360 Controller" on port 2, its hotkeys stay on player 1, and a
# pad that appears with the game already open is picked up.
XBOX360 = {"name": "Microsoft X-Box 360 pad", "vendor": 0x045E, "product": 0x028E, "version": 0x0114}

# xpad's quirk: the left face button is BTN_X (= BTN_NORTH) and the top one BTN_Y (= BTN_WEST).
# Buttons go by their place on the R36S (A right, B bottom, X top, Y left), like a real Xbox pad would.
XPAD_BUTTONS = {
    "a": BTN_EAST, "b": BTN_SOUTH, "x": BTN_WEST, "y": BTN_NORTH,
    "l1": BTN_TL, "r1": BTN_TR, "select": BTN_SELECT, "start": BTN_START, "fn": BTN_MODE,
    "l3": BTN_THUMBL, "r3": BTN_THUMBR,
}
XPAD_TRIGGERS = {"l2": ABS_Z, "r2": ABS_RZ}
XPAD_STICKS = {"left": (ABS_X, ABS_Y), "right": (ABS_RX, ABS_RY)}
XPAD_DPAD = ("up", "down", "left", "right")
STICK_RANGE = (-32768, 32767)


def is_virtual_xpad(d: dict) -> bool:
    """One of our extra players (a real Xbox 360 pad has a USB phys path)."""
    return (d.get("vendor"), d.get("product")) == (XBOX360["vendor"], XBOX360["product"]) and not d.get("phys")


class VirtualPad:
    """An extra player's gamepad. Remembers what it holds so it can let go of everything."""

    def __init__(self, player: int, device=None):
        self.player = player
        self.dev = device or UInputDevice(
            XBOX360["name"],
            keys=sorted(XPAD_BUTTONS.values()),
            abs_axes={ABS_X: (*STICK_RANGE, 16, 128), ABS_Y: (*STICK_RANGE, 16, 128),
                      ABS_RX: (*STICK_RANGE, 16, 128), ABS_RY: (*STICK_RANGE, 16, 128),
                      ABS_Z: (0, 255), ABS_RZ: (0, 255), ABS_HAT0X: (-1, 1), ABS_HAT0Y: (-1, 1)},
            vendor=XBOX360["vendor"], product=XBOX360["product"], version=XBOX360["version"], bustype=BUS_USB,
        )
        self.down: set[str] = set()
        self.moved: set[str] = set()

    def button(self, name: str, pressed: bool) -> None:
        if pressed == (name in self.down):
            return
        if name in XPAD_BUTTONS:
            ev = [(EV_KEY, XPAD_BUTTONS[name], 1 if pressed else 0)]
        elif name in XPAD_TRIGGERS:
            ev = [(EV_ABS, XPAD_TRIGGERS[name], 255 if pressed else 0)]
        elif name in XPAD_DPAD:
            ev = None
        else:
            return
        (self.down.add if pressed else self.down.discard)(name)
        if ev is None:  # d-pad = hat: opposite directions cancel out
            hx = ("right" in self.down) - ("left" in self.down)
            hy = ("down" in self.down) - ("up" in self.down)
            ev = [(EV_ABS, ABS_HAT0X, hx), (EV_ABS, ABS_HAT0Y, hy)]
        self.dev.emit(ev)

    def stick(self, name: str, x: float, y: float) -> None:
        if name not in XPAD_STICKS:
            return
        if not (x or y) and name not in self.moved:
            return
        (self.moved.add if (x or y) else self.moved.discard)(name)
        ax, ay = XPAD_STICKS[name]
        self.dev.emit([(EV_ABS, ax, to_axis(x, *STICK_RANGE)), (EV_ABS, ay, to_axis(y, *STICK_RANGE))])

    def release_all(self) -> None:
        for n in list(self.down):
            self.button(n, False)
        for s in list(self.moved):
            self.stick(s, 0.0, 0.0)

    def close(self) -> None:
        try:
            self.release_all()
        finally:
            self.dev.close()
