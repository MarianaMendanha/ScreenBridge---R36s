"""Routes remote input messages to the active backend.

Message format (JSON, client -> server):
  {"t":"input","kind":"touch",    "action":"down|move|up", "x":0..1, "y":0..1}
  {"t":"input","kind":"absmouse", "action":"down|move|up", "x":..,"y":.., "button":0|1|2}
  {"t":"input","kind":"mouse",    "dx":..,"dy":..}  (fractions of screen width/height)
  {"t":"input","kind":"mouse",    "action":"down|up", "button":0|1|2}
  {"t":"input","kind":"stick",    "dx":..,"dy":..}  (fractions; drives L3 cursor)
  {"t":"input","kind":"stick",    "action":"down|up"}  (stylus button)
  {"t":"input","kind":"pad", "button":"a|b|x|y|l1|r1|l2|r2|select|start|fn|l3|r3|up|down|left|right",
                             "action":"down|up"}        (console buttons: on-screen pad, keyboard, gamepad)
  {"t":"input","kind":"pad", "stick":"left|right", "x":-1..1, "y":-1..1}  (0, 0 = let go)

x/y are normalised to the *captured framebuffer* (clients undo their view
rotation before sending). Each client's held buttons/touches are released
when it disconnects, so nothing can stay "stuck".
"""

from __future__ import annotations

import logging
import sys

log = logging.getLogger("screenbridge.input")

PAD_NAMES = frozenset(("a", "b", "x", "y", "l1", "r1", "l2", "r2", "select", "start", "fn", "l3", "r3",
                       "up", "down", "left", "right"))


def rotate_point(x: float, y: float, rotation: int) -> tuple[float, float]:
    rotation %= 360
    if rotation == 90:
        return 1.0 - y, x
    if rotation == 180:
        return 1.0 - x, 1.0 - y
    if rotation == 270:
        return y, 1.0 - x
    return x, y


def _clamp01(v) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if v != v else min(1.0, max(0.0, v))  # also rejects NaN


def _clamp_delta(v) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if v != v else min(1.0, max(-1.0, v))


class UinputBackend:
    name = "uinput"

    def __init__(self, cfg):
        from .devices import VirtualAbsMouse, VirtualMouse, VirtualTouchscreen
        w, h = (int(v) for v in cfg.get("input", "display_size").lower().split("x"))
        wanted = set(cfg.getlist("input", "devices"))
        self.touchdev = self.absdev = self.mousedev = self.merge = None
        self.errors = {}
        self.mouse_mode = "mouse" in wanted
        # Many games/emulators (SDL, RetroArch) only read relative mice and
        # ignore an absolute pointer. "Mouse absoluto" therefore also drives a
        # relative mouse to the same spot (see absmouse()).
        if "absmouse" in wanted:
            wanted.add("mouse")
        self.rel_pos = None  # where the relative mouse cursor is (pixels), None = unknown
        for name, ctor in (("touch", lambda: VirtualTouchscreen(w, h)), ("absmouse", lambda: VirtualAbsMouse(w, h)),
                           ("mouse", VirtualMouse)):
            if name in wanted:
                try:
                    setattr(self, {"touch": "touchdev", "absmouse": "absdev", "mouse": "mousedev"}[name], ctor())
                except OSError as e:
                    self.errors[name] = str(e)
                    log.warning("could not create virtual %s: %s", name, e)
        self.size = (w, h)
        # the remote's buttons (and the stylus) are written into the console's own pad
        if cfg.getbool("input", "gamepad_merge") or cfg.getbool("input", "buttons"):
            from .merge import GamepadMerge
            try:
                self.merge = GamepadMerge(cfg.get("input", "gamepad_device"), cfg.getlist("input", "stick_axes"),
                                          cfg.get("input", "stylus_button"), cfg.getfloat("input", "stick_gain"))
                self.merge.start()
            except Exception as e:  # noqa: BLE001
                self.merge = None
                self.errors["stick"] = str(e)
                log.warning("gamepad merge unavailable: %s", e)

    def modes(self):
        m = []
        if self.touchdev:
            m.append("touch")
        if self.absdev:
            m.append("absmouse")
        if self.mousedev and self.mouse_mode:
            m.append("mouse")
        if self.merge:
            m.append("stick")
            if self.merge.pad_buttons():
                m.append("pad")
        return m

    def touch(self, action, x, y):
        if self.touchdev:
            self.touchdev.event(action, x, y)

    def absmouse(self, action, x, y, button=0):
        """Put the pointer at (x, y) on both the absolute and the relative mouse.

        The relative cursor is first pushed into the top-left corner (apps clamp
        it to the screen) whenever its position is unknown or a button goes
        down, then moved by whole pixels; the absolute event comes last, so an
        app reading both devices also ends exactly on the spot.
        """
        if self.mousedev:
            w, h = self.size
            tx, ty = round(x * (w - 1)), round(y * (h - 1))
            if self.rel_pos is None or action == "down":
                self.mousedev.move(-4 * w, -4 * h)
                self.rel_pos = (0, 0)
            self.mousedev.move(tx - self.rel_pos[0], ty - self.rel_pos[1])
            self.rel_pos = (tx, ty)
            if action in ("down", "up"):
                self.mousedev.button(button, action == "down")
        if self.absdev:
            self.absdev.event(action, x, y, button)

    def mouse_move(self, dx, dy):
        self.rel_pos = None  # moved relatively: the next absolute move re-homes first
        if self.mousedev:
            self.mousedev.move(dx * self.size[0], dy * self.size[1])

    def mouse_button(self, button, pressed):
        if self.mousedev:
            self.mousedev.button(button, pressed)

    def stick_motion(self, dx, dy):
        if self.merge:
            self.merge.stick_motion(dx, dy)

    def stylus(self, pressed):
        if self.merge:
            self.merge.stylus(pressed)

    def pad_button(self, name, pressed):
        if self.merge:
            self.merge.pad_button(name, pressed)

    def pad_stick(self, name, x, y):
        if self.merge:
            self.merge.pad_stick(name, x, y)

    def release_all(self):
        if self.touchdev and self.touchdev.down:
            self.touchdev.event("up", 0, 0)
        for d in (self.absdev, self.mousedev):
            if d:
                d.release_all()
        if self.merge:
            self.merge.release()

    def describe(self):
        d = {"backend": self.name, "size": list(self.size), "errors": self.errors}
        if self.merge:
            d["gamepad"] = self.merge.info
        return d

    def close(self):
        for d in (self.touchdev, self.absdev, self.mousedev, self.merge):
            if d:
                d.close()


class NullBackend:
    name = "none"

    def __init__(self, reason=""):
        self.reason = reason

    def modes(self):
        return []

    def describe(self):
        return {"backend": self.name, "reason": self.reason}

    def __getattr__(self, item):  # every input call is a no-op
        return lambda *a, **k: None


class InputManager:
    def __init__(self, cfg, pointer=None):
        self.rotation = cfg.getint("input", "input_rotation")
        self.backend = self._create(cfg, pointer)
        self.owner_touch = None  # client id holding a touch/button
        self.held: dict[str, set] = {}

    def _create(self, cfg, pointer):
        if not cfg.getbool("input", "enabled"):
            return NullBackend("disabled in config")
        b = cfg.get("input", "backend").lower()
        if b == "auto":
            if sys.platform.startswith("linux") and cfg.get("capture", "backend") != "synthetic":
                b = "uinput"
            else:
                b = "simulated"
        if b == "uinput":
            from .uinput import uinput_available
            ok, why = uinput_available()
            if not ok:
                log.warning("uinput unavailable: %s", why)
                return NullBackend(why)
            return UinputBackend(cfg)
        if b == "simulated":
            from .simulated import PointerState, SimulatedBackend
            return SimulatedBackend(pointer or PointerState())
        return NullBackend(f"backend '{b}'")

    def capabilities(self) -> dict:
        return {"modes": self.backend.modes(), **self.backend.describe()}

    def handle(self, client_id: str, msg: dict) -> None:
        kind = msg.get("kind")
        action = msg.get("action", "move")
        held = self.held.setdefault(client_id, set())
        if kind in ("touch", "absmouse"):
            x, y = rotate_point(_clamp01(msg.get("x")), _clamp01(msg.get("y")), self.rotation)
            if action not in ("down", "move", "up"):
                return
            if kind == "touch":
                self.backend.touch(action, x, y)
            else:
                self.backend.absmouse(action, x, y, int(msg.get("button", 0) or 0))
            if action == "down":
                held.add(kind)
            elif action == "up":
                held.discard(kind)
        elif kind == "mouse":
            if "dx" in msg or "dy" in msg:
                self.backend.mouse_move(*_rot_delta(_clamp_delta(msg.get("dx")), _clamp_delta(msg.get("dy")),
                                                    self.rotation))
            if action in ("down", "up"):
                self.backend.mouse_button(int(msg.get("button", 0) or 0), action == "down")
                (held.add if action == "down" else held.discard)("mouse")
        elif kind == "pad":
            name = msg.get("button")
            if name in PAD_NAMES and action in ("down", "up"):
                self.backend.pad_button(name, action == "down")
                (held.add if action == "down" else held.discard)("pad:" + name)
            elif msg.get("stick") in ("left", "right"):
                s = msg["stick"]
                x, y = _clamp_delta(msg.get("x")), _clamp_delta(msg.get("y"))
                self.backend.pad_stick(s, x, y)
                (held.add if (x or y) else held.discard)("pad:stick:" + s)
        elif kind == "stick":
            if "dx" in msg or "dy" in msg:
                self.backend.stick_motion(*_rot_delta(_clamp_delta(msg.get("dx")), _clamp_delta(msg.get("dy")),
                                                      self.rotation))
            if action in ("down", "up"):
                self.backend.stylus(action == "down")
                (held.add if action == "down" else held.discard)("stick")

    def release_client(self, client_id: str) -> None:
        if self.held.pop(client_id, None):
            self.backend.release_all()

    def close(self) -> None:
        self.backend.release_all()
        self.backend.close()


def _rot_delta(dx: float, dy: float, rotation: int) -> tuple[float, float]:
    rotation %= 360
    if rotation == 90:
        return -dy, dx
    if rotation == 180:
        return -dx, -dy
    if rotation == 270:
        return dy, -dx
    return dx, dy
