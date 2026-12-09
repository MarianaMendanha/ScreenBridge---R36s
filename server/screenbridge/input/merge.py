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
"""

from __future__ import annotations

import logging
import os
import threading
import time

from .stick import StickMapper, to_axis
from .uinput import EV_ABS, EV_KEY, EV_SYN, INPUT_EVENT, code_from_name, is_gamepad, list_devices

log = logging.getLogger("screenbridge.input.merge")

TICK_MS = 10.0
SYN_REPORT = 0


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
        if self.button not in d["keys"]:
            log.warning("%s has no button %s: the stylus tap will be ignored", d["name"], self.button)
        self.fd = os.open(d["path"], os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC)  # no grab, ever
        self.thread = threading.Thread(target=self._run, name="stylus-inject", daemon=True)
        self.thread.start()
        from .learn import code_name, describe
        self.info["stylus"] = describe(f"{code_name(self.ax, 'ABS_')},{code_name(self.ay, 'ABS_')}",
                                       code_name(self.button, "BTN_"))
        log.info("stylus via %s (%s): %s", d["path"], d["name"], self.info["stylus"])

    # -- API called from the network thread ----------------------------------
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

    # -- worker ----------------------------------------------------------------
    def _emit(self, events) -> None:
        buf = b"".join(INPUT_EVENT.pack(0, 0, t, c, v) for t, c, v in events)
        buf += INPUT_EVENT.pack(0, 0, EV_SYN, SYN_REPORT, 0)
        try:
            os.write(self.fd, buf)
        except OSError as e:
            log.warning("stylus inject failed: %s", e)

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
            if self.button_down or self.driving:  # never leave the stick deflected or the button held
                self.button_down = self.driving = False
                self._emit([(EV_ABS, self.ax, self.rest[self.ax]), (EV_ABS, self.ay, self.rest[self.ay]),
                            (EV_KEY, self.button, 0)])
            os.close(self.fd)
            self.fd = -1
