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
  Pad messages may carry "player": 1..4 (missing = 1). Player 1 is the
  console's own pad (input/merge.py); players 2..4 are extra virtual pads
  (devices.VirtualPad), created when a page says it will use them:
  {"t":"players", "use":[1,2], "label":"Teclado"}   (client -> server)
  {"t":"players", "remove":2}                       (that pad is not wanted any more)

x/y are normalised to the *captured framebuffer* (clients undo their view
rotation before sending). Each client's held buttons/touches are released
when it disconnects, so nothing can stay "stuck"; only its own: another
player's buttons stay down.
"""

from __future__ import annotations

import logging
import sys

log = logging.getLogger("screenbridge.input")

MAX_PLAYERS = 4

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


def _player(v, limit: int) -> int:
    """1..limit; 0 = not a player this console has."""
    if v is None:
        return 1
    try:
        n = int(v)
    except (TypeError, ValueError):
        return 0
    return n if 1 <= n <= limit else 0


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
        self.max_players = max(1, min(MAX_PLAYERS, cfg.getint("input", "players")))
        self.vpads: dict = {}  # player (2..4) -> devices.VirtualPad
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
        if self.max_players > 1:
            m.append("players")
        return m

    # -- extra players (2..4): their own virtual pads ---------------------------------
    def ensure_player(self, player: int) -> bool:
        """The pad for this player exists (created now if needed). Player 1 is the console's."""
        if player == 1:
            return self.merge is not None
        if not 2 <= player <= self.max_players:
            return False
        if player not in self.vpads:
            from .devices import VirtualPad
            try:
                self.vpads[player] = VirtualPad(player)
                self.errors.pop(f"p{player}", None)
                log.info("player %d: virtual pad created", player)
            except OSError as e:
                self.errors[f"p{player}"] = str(e)
                log.warning("could not create the pad of player %d: %s", player, e)
                return False
        return True

    def remove_player(self, player: int) -> None:
        pad = self.vpads.pop(player, None)
        if pad:
            pad.close()
            log.info("player %d: virtual pad removed", player)

    def players(self) -> list:
        return sorted(self.vpads)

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

    def pad_button(self, name, pressed, player=1):
        if player == 1:
            if self.merge:
                self.merge.pad_button(name, pressed)
        elif self.ensure_player(player):
            self.vpads[player].button(name, pressed)

    def pad_stick(self, name, x, y, player=1):
        if player == 1:
            if self.merge:
                self.merge.pad_stick(name, x, y)
        elif self.ensure_player(player):
            self.vpads[player].stick(name, x, y)

    def release_pointer(self):
        """Touch, mice and the stylus let go (not the players' buttons)."""
        if self.touchdev and self.touchdev.down:
            self.touchdev.event("up", 0, 0)
        for d in (self.absdev, self.mousedev):
            if d:
                d.release_all()
        if self.merge:
            self.merge.stylus(False)

    def release_all(self):
        self.release_pointer()
        if self.merge:
            self.merge.release()
        for pad in self.vpads.values():
            pad.release_all()

    def describe(self):
        d = {"backend": self.name, "size": list(self.size), "errors": self.errors}
        if self.merge:
            d["gamepad"] = self.merge.info
        return d

    def close(self):
        for player in list(self.vpads):
            self.remove_player(player)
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
        self.held: dict[str, set] = {}     # client id -> what it holds ("touch", ("pad", 2, "a"), …)
        self.claims: dict[str, dict] = {}  # client id -> {"use": {players}, "label": str}
        self.max_players = getattr(self.backend, "max_players", 1) if "players" in self.backend.modes() else 1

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
        return {"modes": self.backend.modes(), **self.backend.describe(), "max_players": self.max_players}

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
            player = _player(msg.get("player"), self.max_players)
            if not player:
                return
            name = msg.get("button")
            if name in PAD_NAMES and action in ("down", "up"):
                self.backend.pad_button(name, action == "down", player)
                (held.add if action == "down" else held.discard)(("pad", player, name))
            elif msg.get("stick") in ("left", "right"):
                s = msg["stick"]
                x, y = _clamp_delta(msg.get("x")), _clamp_delta(msg.get("y"))
                self.backend.pad_stick(s, x, y, player)
                (held.add if (x or y) else held.discard)(("stick", player, s))
        elif kind == "stick":
            if "dx" in msg or "dy" in msg:
                self.backend.stick_motion(*_rot_delta(_clamp_delta(msg.get("dx")), _clamp_delta(msg.get("dy")),
                                                      self.rotation))
            if action in ("down", "up"):
                self.backend.stylus(action == "down")
                (held.add if action == "down" else held.discard)("stick")

    # -- players ---------------------------------------------------------------------
    def players_msg(self, client_id: str, msg: dict, label: str = "") -> dict:
        """A page says which players it uses (its keyboard, controllers, on-screen pad)."""
        top = self.max_players
        if isinstance(msg.get("use"), list):
            use = {p for p in (_player(v, top) for v in msg["use"][:8]) if p}
            self.claims[client_id] = {"use": use, "label": str(msg.get("label") or label or "")[:40]}
            for p in sorted(use):
                if p > 1:  # created now, before the game opens: the launcher hands the game the pads it sees
                    self.backend.ensure_player(p)
        remove = _player(msg.get("remove"), top) if "remove" in msg else 0
        if remove > 1 and not any(remove in c["use"] for cid, c in self.claims.items() if cid != client_id):
            self._release_player(remove)
            self.backend.remove_player(remove)
            if client_id in self.claims:
                self.claims[client_id]["use"].discard(remove)
        return self.players_state()

    def players_state(self) -> dict:
        who: dict = {}
        for cid, c in self.claims.items():
            for p in c["use"]:
                who.setdefault(str(p), []).append(c["label"] or "Navegador")
        active = getattr(self.backend, "players", lambda: [])() or []
        return {"t": "players", "max": self.max_players, "pads": [1] + list(active), "who": who,
                "errors": {k: v for k, v in self.capabilities().get("errors", {}).items() if k.startswith("p")}}

    def _release_player(self, player: int) -> None:
        for cid, items in self.held.items():
            for item in [i for i in items if isinstance(i, tuple) and i[1] == player]:
                self._release_item(item)
                items.discard(item)

    def _release_item(self, item) -> None:
        what, player, name = item
        if what == "pad":
            self.backend.pad_button(name, False, player)
        else:
            self.backend.pad_stick(name, 0.0, 0.0, player)

    def release_held(self, client_id: str) -> None:
        """Let go of this client's pad buttons and sticks, keeping its players (a guest
        whose game just closed: nothing it held may stay pressed in the menus)."""
        items = self.held.get(client_id, set())
        others = set().union(*(v for k, v in self.held.items() if k != client_id)) if self.held else set()
        for item in [i for i in items if isinstance(i, tuple)]:
            if item not in others:
                self._release_item(item)
            items.discard(item)

    def claimed(self) -> dict:
        """player -> client ids that said they play it."""
        out: dict = {}
        for cid, c in self.claims.items():
            for p in c["use"]:
                out.setdefault(p, set()).add(cid)
        return out

    def release_client(self, client_id: str) -> bool:
        """Let go of what this client held (nobody else's). True if its players changed."""
        items = self.held.pop(client_id, set())
        others = set().union(*self.held.values()) if self.held else set()
        pointer = False
        for item in items:
            if isinstance(item, tuple):
                if item not in others:  # two pages on the same player pressing the same button
                    self._release_item(item)
            else:
                pointer = True
        if pointer:
            self.backend.release_pointer()
        return self.claims.pop(client_id, None) is not None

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
