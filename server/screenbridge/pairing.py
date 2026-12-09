"""PIN to watch the console: optional, off until turned on in the console menu.

When it is on, a PC/iPad has to type the console's PIN once; it then gets a
device key (kept in the browser) and is not asked again. The PIN is shown in
the console's ScreenBridge menu: whoever holds the console can read it, others
on the network cannot. Changing the PIN forgets every paired device.

State in config/pairing.json (owner-only): {"enabled", "pin", "devices": {sha256(key): {...}}}.
The server and the console menu are separate processes: both use this file,
and the server reloads it when it changes.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from pathlib import Path

PIN_DIGITS = 4
MAX_DEVICES = 32
FREE_TRIES = 5          # wrong PINs before a pause
FIRST_PAUSE = 30.0      # seconds; doubles at every further wrong PIN, up to MAX_PAUSE
MAX_PAUSE = 15 * 60.0


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def new_pin() -> str:
    return "".join(secrets.choice("0123456789") for _ in range(PIN_DIGITS))


class Pairing:
    def __init__(self, path, clock=time.monotonic):
        self.path = Path(path)
        self.clock = clock
        self.data = {"enabled": False, "pin": "", "devices": {}}
        self.mtime = None
        self.fails = 0
        self.locked_until = 0.0
        self.reload()

    # -- file ----------------------------------------------------------------------
    def reload(self) -> bool:
        """Read the file again if it changed; True when it did."""
        try:
            mtime = self.path.stat().st_mtime_ns
        except OSError:
            mtime = None
        if mtime == self.mtime:
            return False
        self.mtime = mtime
        data = {"enabled": False, "pin": "", "devices": {}}
        if mtime is not None:
            try:
                raw = json.loads(self.path.read_text())
                if isinstance(raw, dict):
                    data["enabled"] = bool(raw.get("enabled"))
                    pin = str(raw.get("pin") or "")
                    data["pin"] = pin if pin.isdigit() and len(pin) == PIN_DIGITS else ""
                    devs = raw.get("devices")
                    data["devices"] = {k: v for k, v in devs.items() if isinstance(v, dict)} \
                        if isinstance(devs, dict) else {}
            except (OSError, ValueError):
                pass
        if data["enabled"] and not data["pin"]:
            data["enabled"] = False  # never "on" without a PIN anyone could type
        self.data = data
        return True

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self.data, f, indent=1)
        os.replace(str(tmp), str(self.path))
        try:
            self.mtime = self.path.stat().st_mtime_ns
        except OSError:
            self.mtime = None

    # -- state -----------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return self.data["enabled"]

    @property
    def pin(self) -> str:
        return self.data["pin"]

    @property
    def devices(self) -> int:
        return len(self.data["devices"])

    def set_enabled(self, on: bool):
        self.reload()
        if on and not self.data["pin"]:
            self.data["pin"] = new_pin()
        self.data["enabled"] = bool(on)
        self._save()

    def change_pin(self):
        """New PIN; every paired device has to type it again."""
        self.reload()
        self.data["pin"] = new_pin()
        self.data["devices"] = {}
        self.fails, self.locked_until = 0, 0.0
        self._save()

    # -- checks ------------------------------------------------------------------------
    def allowed(self, key: str | None) -> bool:
        if not self.enabled:
            return True
        return bool(key) and _hash(key) in self.data["devices"]

    def wait_s(self) -> int:
        """Seconds before another PIN may be tried (0 = now)."""
        return max(0, int(self.locked_until - self.clock() + 0.999))

    def pair(self, pin: str, name: str = "") -> tuple:
        """("ok", key) | ("wrong", tries_left) | ("wait", seconds) | ("off", None)."""
        self.reload()
        if not self.enabled:
            return "off", None
        wait = self.wait_s()
        if wait:
            return "wait", wait
        if not secrets.compare_digest(str(pin or "").strip().encode(), self.pin.encode()):
            self.fails += 1
            over = self.fails - FREE_TRIES
            if over >= 0:
                self.locked_until = self.clock() + min(MAX_PAUSE, FIRST_PAUSE * (2 ** over))
                return "wait", self.wait_s()
            return "wrong", FREE_TRIES - self.fails
        self.fails, self.locked_until = 0, 0.0
        return "ok", self.add_device(name)

    def add_device(self, name: str = "") -> str:
        """A new device key (the PIN was typed, or a paired device changed the settings)."""
        self.reload()
        key = secrets.token_urlsafe(24)
        devs = self.data["devices"]
        devs[_hash(key)] = {"name": str(name or "")[:40], "t": int(time.time())}
        while len(devs) > MAX_DEVICES:  # oldest out
            devs.pop(min(devs, key=lambda k: devs[k].get("t", 0)))
        self._save()
        return key
