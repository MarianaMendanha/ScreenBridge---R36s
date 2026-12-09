"""Wi-Fi power saving off while someone is watching (lower, steadier latency).

With power saving on, the Wi-Fi chip naps between beacons and holds packets
for tens to hundreds of milliseconds: the picture arrives in bursts and touches
land late. We turn it off only while a PC/iPad is watching and put back exactly
what was there before (nothing is saved: a reboot also restores it).
Uses `iw`, falling back to `iwconfig`; without either it does nothing.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading

log = logging.getLogger("screenbridge.wifi")


def wireless_ifaces(sys_net: str = "/sys/class/net") -> list[str]:
    try:
        return sorted(n for n in os.listdir(sys_net) if os.path.isdir(os.path.join(sys_net, n, "wireless")))
    except OSError:
        return []


def _run(args) -> str:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=3)
        return r.stdout + r.stderr if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def get_power_save(iface: str):
    """True/False, or None when it cannot be read."""
    if shutil.which("iw"):
        out = _run(["iw", "dev", iface, "get", "power_save"]).lower()
        if "power save:" in out:
            return "on" in out.split("power save:", 1)[1].split()[:1]
    if shutil.which("iwconfig"):
        out = _run(["iwconfig", iface]).lower()
        if "power management:" in out:
            return out.split("power management:", 1)[1].startswith("on")
    return None


def set_power_save(iface: str, on: bool) -> bool:
    """Switch it and check that it took effect."""
    word = "on" if on else "off"
    if shutil.which("iw"):
        _run(["iw", "dev", iface, "set", "power_save", word])
        if get_power_save(iface) is on:
            return True
    if shutil.which("iwconfig"):
        _run(["iwconfig", iface, "power", word])
        return get_power_save(iface) is on
    return False


class PowerSaveGuard:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self.changed: list[str] = []  # interfaces we switched off (to switch back on)
        self.lock = threading.Lock()

    def watching(self) -> None:
        """Someone started watching: power saving off (once)."""
        if not self.enabled:
            return
        with self.lock:
            if self.changed:
                return
            for iface in wireless_ifaces():
                if get_power_save(iface) and set_power_save(iface, False):
                    self.changed.append(iface)
                    log.info("%s: Wi-Fi power saving off while streaming", iface)

    def idle(self) -> None:
        """Nobody watching any more: restore what we changed."""
        with self.lock:
            for iface in self.changed:
                set_power_save(iface, True)
                log.info("%s: Wi-Fi power saving restored", iface)
            self.changed = []
