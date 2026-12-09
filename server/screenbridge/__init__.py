"""ScreenBridge — low-latency screen mirroring and remote touch for RK3326 handhelds."""

from pathlib import Path as _Path

try:
    __version__ = (_Path(__file__).resolve().parents[2] / "VERSION").read_text().strip()
except OSError:
    __version__ = "0.2.10"
