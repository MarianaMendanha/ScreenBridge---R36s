"""EXPERIMENTAL gamepad merge — lets the mouse/finger drive the L3 stylus cursor.

Problem: emulators like DraStic move the touchscreen cursor with the analog
stick of *player 1*. A second (virtual) gamepad would be player 2 and be
ignored. Solution used here:

  physical pad --(EVIOCGRAB)--> ScreenBridge --+--> virtual clone pad --> emulator
  remote mouse/touch --------------------------+

* The clone copies name, IDs, buttons and axis ranges of the real pad, so
  SDL/RetroArch mappings keep matching.
* All physical events are forwarded unchanged (sub-millisecond, no queue).
* While the remote is moving, the configured stick axes are driven by the
  remote; as soon as it stops, the physical stick values are restored.

Caveats (see docs/TROUBLESHOOTING.md): the emulator must open the *clone*,
so enable this before launching the game (restart EmulationStation once).
If ScreenBridge exits, the kernel releases the grab automatically, but the
emulator would then still be bound to the (now gone) clone until restarted.
Disabled by default.
"""

from __future__ import annotations

import logging
import os
import select
import threading
import time

from .stick import StickMapper, to_axis
from .uinput import (
    EV_ABS, EV_KEY, EV_SYN, EVIOCGRAB, INPUT_EVENT, UInputDevice, code_from_name, is_gamepad, list_devices,
)

import fcntl

log = logging.getLogger("screenbridge.input.merge")


def ui_abs_rx_ry():
    from .uinput import ABS_RX, ABS_RY
    return ABS_RX, ABS_RY
TICK_MS = 10.0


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
        self.remote_button: bool | None = None
        self.phys_fd = -1
        self.clone: UInputDevice | None = None
        self.info: dict = {}
        self.phys_vals: dict[int, int] = {}
        self.driving = False
        self._stop = False
        self._wake_r, self._wake_w = os.pipe()
        os.set_blocking(self._wake_w, False)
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
        self.info = {"name": d["name"], "path": d["path"]}
        absd = {code: (ai[1], ai[2], ai[3], ai[4]) for code, ai in d["abs"].items()}
        keys = set(d["keys"]) | {self.button}
        self.clone = UInputDevice(d["name"], keys=sorted(keys), abs_axes=absd, rels=sorted(d["rels"]),
                                  vendor=d["vendor"], product=d["product"], version=d["version"],
                                  bustype=d["bustype"])
        self.ranges = {c: (ai[1], ai[2]) for c, ai in d["abs"].items()}
        self.phys_vals = {c: ai[0] for c, ai in d["abs"].items()}
        self.phys_fd = os.open(d["path"], os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            fcntl.ioctl(self.phys_fd, EVIOCGRAB, 1)
        except OSError:
            os.close(self.phys_fd)
            self.clone.close()
            raise
        self.thread = threading.Thread(target=self._run, name="gamepad-merge", daemon=True)
        self.thread.start()
        from .learn import describe, code_name
        self.info["stylus"] = describe(f"{code_name(self.ax, 'ABS_')},{code_name(self.ay, 'ABS_')}", code_name(self.button, "BTN_"))
        log.info("gamepad merge active on %s (%s): %s", d["path"], d["name"], self.info["stylus"])

    # -- API called from the network thread ----------------------------------
    def stick_motion(self, dx: float, dy: float) -> None:
        with self.lock:
            self.mapper.add_motion(dx, dy, time.monotonic() * 1000.0)
        self._wake()

    def stylus(self, pressed: bool) -> None:
        with self.lock:
            self.remote_button = pressed
        self._wake()

    def _wake(self) -> None:
        try:
            os.write(self._wake_w, b"x")
        except (BlockingIOError, OSError):
            pass

    def release(self) -> None:
        self.stylus(False)

    # -- worker ----------------------------------------------------------------
    def _run(self) -> None:
        last = time.monotonic() * 1000.0
        evsize = INPUT_EVENT.size
        while not self._stop:
            r, _, _ = select.select([self.phys_fd, self._wake_r], [], [], TICK_MS / 1000.0)
            if self._wake_r in r:
                os.read(self._wake_r, 4096)
            if self.phys_fd in r:
                try:
                    data = os.read(self.phys_fd, evsize * 64)
                except BlockingIOError:
                    data = b""
                except OSError:
                    log.error("physical gamepad disappeared")
                    break
                out = []
                for off in range(0, len(data) - evsize + 1, evsize):
                    _s, _us, t, c, v = INPUT_EVENT.unpack_from(data, off)
                    if t == EV_ABS and c in (self.ax, self.ay):
                        self.phys_vals[c] = v
                        if self.driving:
                            continue
                    if t == EV_SYN:
                        if out:
                            self.clone.emit(out)
                            out = []
                        continue
                    out.append((t, c, v))
                if out:
                    self.clone.emit(out)
            now = time.monotonic() * 1000.0
            if now - last >= TICK_MS:
                self._tick(now - last, now)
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
            ev += [(EV_ABS, self.ax, self.phys_vals[self.ax]), (EV_ABS, self.ay, self.phys_vals[self.ay])]
        if btn is not None:
            ev.append((EV_KEY, self.button, 1 if btn else 0))
        if ev:
            self.clone.emit(ev)

    def close(self) -> None:
        self._stop = True
        self._wake()
        if self.thread:
            self.thread.join(timeout=1)
        if self.phys_fd >= 0:
            try:
                fcntl.ioctl(self.phys_fd, EVIOCGRAB, 0)
            except OSError:
                pass
            os.close(self.phys_fd)
            self.phys_fd = -1
        if self.clone:
            self.clone.close()
