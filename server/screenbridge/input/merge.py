"""Stylus from the PC/iPad through the console's own gamepad (DraStic and similar).

Emulators like DraStic move the touchscreen cursor with the analog stick of
*player 1* and tap with a button. We write those stick and button events
straight into the physical pad's evdev node: the kernel delivers injected
events to every program reading the pad, exactly like real ones
(input_inject_event).

Why not grab the pad and expose a virtual clone (what versions <= 0.2.1 did)?
The game opens the *first* pad with that name, which is the physical one, and
a grabbed device sends nothing to anyone else: every button stopped working in
every game. Injecting needs no grab and no extra device, so the console's
controls always keep working, even if ScreenBridge stops or crashes.

* While the remote is moving, the stick axes carry the remote's deflection;
  when it stops, the stick goes back to its resting value.
* Only codes the pad really has are accepted by the kernel (others are dropped).

The same injection carries the remote controller (on-screen buttons on the
iPad/phone, keyboard or a gamepad on the PC): pad_button() and pad_stick()
press the console's own buttons and move its sticks, so the menu and every
game see a real press.
"""

from __future__ import annotations

import logging
import os
import threading
import time

from .stick import StickMapper, to_axis
from .uinput import (ABS_HAT0X, ABS_HAT0Y, ABS_RX, ABS_RY, ABS_X, ABS_Y, BTN_DPAD_UP, BTN_EAST, BTN_MODE,
                     BTN_NORTH, BTN_SELECT, BTN_SOUTH, BTN_START, BTN_THUMBL, BTN_THUMBR, BTN_TL, BTN_TL2, BTN_TR,
                     BTN_TR2, BTN_WEST, EV_ABS, EV_KEY, EV_SYN, INPUT_EVENT, code_from_name, is_gamepad,
                     list_devices)

log = logging.getLogger("screenbridge.input.merge")

TICK_MS = 10.0
SYN_REPORT = 0

# Remote controller -> console pad. Face buttons by their place, as printed
# on the R36S (Nintendo layout: A right, B bottom, X top, Y left), which is
# also how the console's SDL mapping names them.
PAD_BUTTONS = {
    "a": BTN_EAST, "b": BTN_SOUTH, "x": BTN_NORTH, "y": BTN_WEST,
    "l1": BTN_TL, "r1": BTN_TR, "l2": BTN_TL2, "r2": BTN_TR2,
    "select": BTN_SELECT, "start": BTN_START, "fn": BTN_MODE, "l3": BTN_THUMBL, "r3": BTN_THUMBR,
    "up": BTN_DPAD_UP, "down": BTN_DPAD_UP + 1, "left": BTN_DPAD_UP + 2, "right": BTN_DPAD_UP + 3,
}
DPAD = ("up", "down", "left", "right")
PAD_STICKS = {"left": (ABS_X, ABS_Y), "right": (ABS_RX, ABS_RY)}


def ui_abs_rx_ry():
    from .uinput import ABS_RX, ABS_RY
    return ABS_RX, ABS_RY


class GamepadMerge:
    def __init__(self, device: str = "auto", axes=("ABS_RX", "ABS_RY"), button: str = "BTN_THUMBR", gain: float = 40.0):
        self.device_cfg = device
        axes = [a.strip() for a in axes]
        # "auto": picked from the pad's hardware in start() (see input/learn.py)
        self.auto_axes = not axes or axes[0].lower() == "auto"
        self.auto_button = button.strip().lower() == "auto"
        self.ax, self.ay = (ui_abs_rx_ry() if self.auto_axes else (code_from_name(a) for a in axes))
        self.button = 0 if self.auto_button else code_from_name(button)
        self.mapper = StickMapper(gain=gain)
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.remote_button: bool | None = None
        self.button_down = False
        self.fd = -1
        self.info: dict = {}
        self.rest: dict[int, int] = {}
        self.ranges: dict[int, tuple] = {}
        self.driving = False
        self._stop = False
        self.thread: threading.Thread | None = None
        self.write_lock = threading.Lock()
        self.pad_keys: dict[str, int] = {}     # remote button name -> key code the pad has
        self.pad_hat = False                   # d-pad is ABS_HAT0X/Y instead of keys
        self.pad_sticks: dict[str, tuple] = {}
        self.pad_down: set[str] = set()
        self.pad_moved: set[str] = set()

    def _find(self) -> dict:
        devs = [d for d in list_devices() if not d["name"].startswith("ScreenBridge")]
        if self.device_cfg != "auto":
            devs = [d for d in devs if d["path"] == self.device_cfg or d["name"] == self.device_cfg]
            if not devs:
                raise RuntimeError(f"gamepad '{self.device_cfg}' not found")
        if self.auto_axes or self.auto_button:
            from .learn import resolve_auto
            found = resolve_auto(devs)
            if not found:
                raise RuntimeError("no gamepad with an analog stick found")
            d, pair, button = found
            if self.auto_axes:
                self.ax, self.ay = pair
            if self.auto_button:
                self.button = button
            return d
        if self.device_cfg != "auto":
            return devs[0]
        for d in devs:
            if is_gamepad(d) and self.ax in d["abs"] and self.ay in d["abs"]:
                return d
        raise RuntimeError("no gamepad with the configured stick axes found")

    def start(self) -> None:
        d = self._find()
        if self.ax not in d["abs"] or self.ay not in d["abs"]:
            raise RuntimeError(f"{d['name']} has no such stick axes")
        self.info = {"name": d["name"], "path": d["path"], "method": "inject"}
        for c in (self.ax, self.ay):
            value, lo, hi = d["abs"][c][0], d["abs"][c][1], d["abs"][c][2]
            centre = (lo + hi) // 2
            self.ranges[c] = (lo, hi)
            # resting value: the current one if the stick is near the middle, else the middle
            self.rest[c] = value if abs(value - centre) <= (hi - lo) // 4 else centre
        self._setup_pad(d)
        if self.button not in d["keys"]:
            log.warning("%s has no button %s: the stylus tap will be ignored", d["name"], self.button)
        self.fd = os.open(d["path"], os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC)  # no grab, ever
        self.thread = threading.Thread(target=self._run, name="stylus-inject", daemon=True)
        self.thread.start()
        from .learn import code_name, describe
        self.info["stylus"] = describe(f"{code_name(self.ax, 'ABS_')},{code_name(self.ay, 'ABS_')}",
                                       code_name(self.button, "BTN_"))
        log.info("stylus via %s (%s): %s", d["path"], d["name"], self.info["stylus"])

    def _setup_pad(self, d: dict) -> None:
        self.pad_keys = {n: c for n, c in PAD_BUTTONS.items() if c in d["keys"]}
        if not all(n in self.pad_keys for n in DPAD) and ABS_HAT0X in d["abs"] and ABS_HAT0Y in d["abs"]:
            self.pad_hat = True
            for n in DPAD:
                self.pad_keys.pop(n, None)
        for name, (ax, ay) in PAD_STICKS.items():
            if ax in d["abs"] and ay in d["abs"]:
                self.pad_sticks[name] = (ax, ay)
                for c in (ax, ay):
                    if c not in self.rest:
                        value, lo, hi = d["abs"][c][0], d["abs"][c][1], d["abs"][c][2]
                        self.ranges[c] = (lo, hi)
                        centre = (lo + hi) // 2
                        self.rest[c] = value if abs(value - centre) <= (hi - lo) // 4 else centre
        self.info["pad"] = sorted(self.pad_buttons()) + sorted("stick:" + s for s in self.pad_sticks)

    def pad_buttons(self) -> list[str]:
        return list(self.pad_keys) + (list(DPAD) if self.pad_hat else [])

    # -- API called from the network thread ----------------------------------
    def pad_button(self, name: str, pressed: bool) -> None:
        """Press or release one of the console's buttons ("a", "start", "up"…)."""
        if name in self.pad_keys:
            code = self.pad_keys[name]
            if pressed == (name in self.pad_down):
                return
            (self.pad_down.add if pressed else self.pad_down.discard)(name)
            self._emit([(EV_KEY, code, 1 if pressed else 0)])
        elif self.pad_hat and name in DPAD:
            (self.pad_down.add if pressed else self.pad_down.discard)(name)
            hx = (1 if "right" in self.pad_down else 0) - (1 if "left" in self.pad_down else 0)
            hy = (1 if "down" in self.pad_down else 0) - (1 if "up" in self.pad_down else 0)
            self._emit([(EV_ABS, ABS_HAT0X, hx), (EV_ABS, ABS_HAT0Y, hy)])

    def pad_stick(self, name: str, x: float, y: float) -> None:
        """Hold a stick at (x, y), each -1..1; (0, 0) gives it back to the player."""
        if name not in self.pad_sticks:
            return
        ax, ay = self.pad_sticks[name]
        if not x and not y:
            if name not in self.pad_moved:
                return
            self.pad_moved.discard(name)
            self._emit([(EV_ABS, ax, self.rest[ax]), (EV_ABS, ay, self.rest[ay])])
            return
        self.pad_moved.add(name)
        self._emit([(EV_ABS, ax, to_axis(x, *self.ranges[ax])), (EV_ABS, ay, to_axis(y, *self.ranges[ay]))])

    def pad_release(self) -> None:
        for n in list(self.pad_down):
            self.pad_button(n, False)
        for s in list(self.pad_moved):
            self.pad_stick(s, 0.0, 0.0)

    def stick_motion(self, dx: float, dy: float) -> None:
        with self.lock:
            self.mapper.add_motion(dx, dy, time.monotonic() * 1000.0)
        self.wake.set()

    def stylus(self, pressed: bool) -> None:
        with self.lock:
            self.remote_button = pressed
        self.wake.set()

    def release(self) -> None:
        self.stylus(False)
        self.pad_release()

    # -- worker ----------------------------------------------------------------
    def _emit(self, events) -> None:
        buf = b"".join(INPUT_EVENT.pack(0, 0, t, c, v) for t, c, v in events)
        buf += INPUT_EVENT.pack(0, 0, EV_SYN, SYN_REPORT, 0)
        if self.fd < 0:
            return
        try:
            with self.write_lock:  # stylus thread and network thread: never interleave two reports
                os.write(self.fd, buf)
        except OSError as e:
            log.warning("gamepad inject failed: %s", e)

    def _run(self) -> None:
        last = time.monotonic() * 1000.0
        while not self._stop:
            # sleep until there is remote input; tick every 10 ms while driving
            self.wake.wait(None if not (self.driving or self.mapper.active(time.monotonic() * 1000.0))
                           else TICK_MS / 1000.0)
            self.wake.clear()
            if self._stop:
                break
            now = time.monotonic() * 1000.0
            dt = now - last
            self._tick(TICK_MS if dt > 100 else max(dt, 1.0), now)
            last = now

    def _tick(self, dt: float, now: float) -> None:
        with self.lock:
            dx, dy = self.mapper.tick(dt, now)
            active = self.mapper.active(now)
            btn, self.remote_button = self.remote_button, None
        ev = []
        if active or dx or dy:
            self.driving = True
            ev += [(EV_ABS, self.ax, to_axis(dx, *self.ranges[self.ax])),
                   (EV_ABS, self.ay, to_axis(dy, *self.ranges[self.ay]))]
        elif self.driving:
            self.driving = False  # hand the stick back to the player
            ev += [(EV_ABS, self.ax, self.rest[self.ax]), (EV_ABS, self.ay, self.rest[self.ay])]
        if btn is not None and btn != self.button_down:
            self.button_down = btn
            ev.append((EV_KEY, self.button, 1 if btn else 0))
        if ev:
            self._emit(ev)

    def close(self) -> None:
        self._stop = True
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=1)
        if self.fd >= 0:
            self.pad_release()
            if self.button_down or self.driving:  # never leave the stick deflected or the button held
                self.button_down = self.driving = False
                self._emit([(EV_ABS, self.ax, self.rest[self.ax]), (EV_ABS, self.ay, self.rest[self.ay]),
                            (EV_KEY, self.button, 0)])
            os.close(self.fd)
            self.fd = -1
