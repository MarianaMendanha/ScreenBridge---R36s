"""Find out which stick and button move/click the emulator's stylus.

Two ways, both reading the console's own gamepad (evdev, no grab):

* **Automatic** (`resolve_auto`): looks at the pad's hardware. Right stick
  (ABS_RX/RY, else ABS_Z/RZ) and R2 if the pad has it, else R3. It cannot read
  the emulator's own binding, so it is a good guess, not a certainty.
* **Detect** (`StylusLearner` / `LearnSession`): the player moves the stylus
  stick, lets it go, then presses the stylus click button. The axes that moved
  furthest from centre and the first new button press are the answer.

When the gamepad merge is running, the physical pad is grabbed; its events
then come out of the clone (same name), which is read instead. Nothing here
grabs or writes to any device, so the game keeps working while it runs.
"""

from __future__ import annotations

import os
import select
import threading
import time

from . import uinput as ui

STICK_PAIRS = [(ui.ABS_RX, ui.ABS_RY), (ui.ABS_Z, ui.ABS_RZ), (ui.ABS_X, ui.ABS_Y)]
MOVED, CENTRE = 0.7, 0.3  # fraction of the half-range

BUTTON_LABELS = {
    ui.BTN_TR2: "R2", ui.BTN_TL2: "L2", ui.BTN_TR: "R1", ui.BTN_TL: "L1",
    ui.BTN_THUMBR: "R3", ui.BTN_THUMBL: "L3", ui.BTN_SELECT: "Select", ui.BTN_START: "Start",
    ui.BTN_SOUTH: "botão sul (A/B)", ui.BTN_EAST: "botão leste (A/B)",
    ui.BTN_NORTH: "botão norte (X/Y)", ui.BTN_WEST: "botão oeste (X/Y)",
}
STICK_LABELS = {(ui.ABS_RX, ui.ABS_RY): "Analógico direito", (ui.ABS_Z, ui.ABS_RZ): "Analógico direito",
                (ui.ABS_X, ui.ABS_Y): "Analógico esquerdo"}
_CODE_NAMES: dict[tuple, str] = {}
for _n, _c in ui.NAMES.items():
    _CODE_NAMES.setdefault((_n.split("_")[0] + "_", _c), _n)


def code_name(code: int, kind: str) -> str:
    """Config name for an evdev code of a kind ("BTN_" -> "BTN_TR2"), or hex when unnamed."""
    return _CODE_NAMES.get((kind, code), hex(code))


def describe(axes: str, button: str) -> str:
    """Human label: 'Analógico direito + R2'."""
    try:
        pair = tuple(ui.code_from_name(a) for a in axes.split(","))
        btn = ui.code_from_name(button)
    except ValueError:
        return f"{axes} + {button}"
    stick = STICK_LABELS.get(pair, "Analógico " + "/".join(code_name(c, "ABS_") for c in pair))
    return f"{stick} + {BUTTON_LABELS.get(btn, code_name(btn, 'BTN_'))}"


def _centred(ai) -> bool:
    value, mn, mx = ai[0], ai[1], ai[2]
    half = (mx - mn) / 2
    return half > 0 and abs(value - (mn + mx) / 2) <= 0.35 * half


def stylus_pads(devs: list[dict]) -> list[dict]:
    """Gamepads that have at least one centred stick (ScreenBridge's own devices excluded)."""
    out = []
    for d in devs:
        if d["name"].startswith("ScreenBridge") or not ui.is_gamepad(d):
            continue
        if any(all(c in d["abs"] and _centred(d["abs"][c]) for c in p) for p in STICK_PAIRS):
            out.append(d)
    return out


def resolve_auto(devs: list[dict]):
    """(device, (ax, ay), button) chosen from the hardware, or None."""
    pads = stylus_pads(devs)
    if not pads:
        return None
    d = pads[0]
    pair = next(p for p in STICK_PAIRS if all(c in d["abs"] and _centred(d["abs"][c]) for c in p))
    for b in (ui.BTN_TR2, ui.BTN_THUMBR, ui.BTN_TR):
        if b in d["keys"]:
            return d, pair, b
    return d, pair, ui.BTN_THUMBR


class StylusLearner:
    """Pure state machine fed with evdev events: 'stick' -> 'button' -> 'done'."""

    def __init__(self, devs: list[dict]):
        self.ranges: dict[tuple, tuple] = {}   # (dev, code) -> (min, max) of centred stick axes
        self.triggers: dict[tuple, tuple] = {}  # analog triggers (rest at one end)
        for i, d in enumerate(devs):
            for p in STICK_PAIRS:
                if all(c in d["abs"] and _centred(d["abs"][c]) for c in p):
                    for c in p:
                        self.ranges[(i, c)] = (d["abs"][c][1], d["abs"][c][2])
            for c, ai in d["abs"].items():
                if c in (ui.ABS_Z, ui.ABS_RZ) and (i, c) not in self.ranges and ai[2] > ai[1]:
                    self.triggers[(i, c)] = (ai[1], ai[2], ai[0])
        self.state = "stick" if self.ranges else "error"
        self.message = "" if self.ranges else "Nenhum analógico encontrado no console."
        self.cur: dict[tuple, float] = {}
        self.pair: tuple | None = None  # (dev, (ax, ay))
        self.result: dict | None = None

    def _norm(self, key, v) -> float:
        mn, mx = self.ranges[key]
        half = (mx - mn) / 2
        return abs(v - (mn + mx) / 2) / half

    def feed(self, dev: int, t: int, code: int, value: int) -> str:
        if self.state == "stick" and t == ui.EV_ABS and (dev, code) in self.ranges:
            self.cur[(dev, code)] = n = self._norm((dev, code), value)
            if n >= MOVED and self.pair is None:
                self.pair = (dev, next(p for p in STICK_PAIRS if code in p))
            if self.pair and all(self.cur.get((self.pair[0], c), 0.0) < CENTRE for c in self.pair[1]):
                self.state = "button"
        elif self.state == "button":
            if t == ui.EV_KEY and value == 1:
                axes = ",".join(code_name(c, "ABS_") for c in self.pair[1])
                button = code_name(code, "BTN_")
                self.result = {"stick_axes": axes, "stylus_button": button, "label": describe(axes, button)}
                self.state = "done"
            elif t == ui.EV_ABS and (dev, code) in self.triggers:
                mn, mx, rest = self.triggers[(dev, code)]
                if abs(value - rest) >= MOVED * (mx - mn):
                    self.state = "error"
                    self.message = "Esse botão é analógico (gatilho). Escolha um botão comum para o clique."
        return self.state


class LearnSession:
    """Runs a StylusLearner on the live devices in a background thread."""

    STEPS = {
        "stick": "Mexa até o fim o analógico que move a stylus e solte.",
        "button": "Agora aperte o botão que clica com a stylus.",
        "done": "Pronto!", "timeout": "Tempo esgotado. Tente de novo.",
        "cancelled": "Cancelado.", "error": "",
    }

    def __init__(self, timeout: float = 30.0, devices: list[dict] | None = None, on_done=None):
        self.timeout = timeout
        self.on_done = on_done  # called once from the worker thread with status() at the end
        self.extra: dict = {}   # merged into status() (e.g. {"applied": True})
        self.devs = stylus_pads(ui.list_devices() if devices is None else devices)
        self.learner = StylusLearner(self.devs)
        self._cancel = False
        self.thread: threading.Thread | None = None
        self.started = time.monotonic()

    @property
    def state(self) -> str:
        return self.learner.state

    def status(self) -> dict:
        st = self.learner.state
        return {"state": st, "message": self.learner.message or self.STEPS.get(st, ""),
                "result": self.learner.result,
                "remaining": max(0, round(self.started + self.timeout - time.monotonic())), **self.extra}

    def start(self) -> "LearnSession":
        if self.learner.state == "stick":
            self.thread = threading.Thread(target=self._run, name="stylus-learn", daemon=True)
            self.thread.start()
        return self

    def cancel(self) -> None:
        self._cancel = True

    def wait(self, timeout: float | None = None) -> dict:
        if self.thread:
            self.thread.join(timeout)
        return self.status()

    def _run(self) -> None:
        fds = {}
        for i, d in enumerate(self.devs):
            try:
                fds[os.open(d["path"], os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)] = i
            except OSError:
                continue
        size = ui.INPUT_EVENT.size
        try:
            while self.learner.state in ("stick", "button"):
                if self._cancel:
                    self.learner.state = "cancelled"
                    break
                if time.monotonic() - self.started > self.timeout:
                    self.learner.state = "timeout"
                    break
                r, _, _ = select.select(list(fds), [], [], 0.1)
                for fd in r:
                    try:
                        data = os.read(fd, size * 64)
                    except OSError:
                        continue
                    for off in range(0, len(data) - size + 1, size):
                        _s, _u, t, c, v = ui.INPUT_EVENT.unpack_from(data, off)
                        if self.learner.feed(fds[fd], t, c, v) not in ("stick", "button"):
                            break
        finally:
            for fd in fds:
                os.close(fd)
        if self.on_done:
            self.on_done(self.status())
