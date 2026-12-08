"""Convert pointer motion (mouse / finger drag) into analog-stick deflection.

Emulators that drive a stylus cursor with the analog stick (e.g. the L3
cursor used on handhelds) integrate *velocity*, so absolute positions can't
be sent; we turn motion speed into deflection instead. Pure logic: unit tested.
"""

from __future__ import annotations


class StickMapper:
    def __init__(self, gain: float = 40.0, deadzone: float = 0.15, smoothing: float = 0.5, release_ms: float = 60.0):
        self.gain = gain            # deflection per (screen fraction moved per 10 ms)
        self.deadzone = deadzone    # emulator deadzone we must jump over
        self.smoothing = smoothing  # 0 = none, closer to 1 = smoother
        self.release_ms = release_ms
        self.acc_x = self.acc_y = 0.0
        self.sx = self.sy = 0.0
        self.last_motion_ms = -1e9

    def add_motion(self, dx: float, dy: float, now_ms: float) -> None:
        self.acc_x += dx
        self.acc_y += dy
        self.last_motion_ms = now_ms

    def active(self, now_ms: float) -> bool:
        return now_ms - self.last_motion_ms < self.release_ms

    def tick(self, dt_ms: float, now_ms: float) -> tuple[float, float]:
        """Return deflection in [-1, 1] for this tick."""
        scale = 10.0 / max(dt_ms, 1.0)
        rx = self.acc_x * scale * self.gain
        ry = self.acc_y * scale * self.gain
        self.acc_x = self.acc_y = 0.0
        if not self.active(now_ms):
            self.sx = self.sy = 0.0
            return 0.0, 0.0
        a = self.smoothing
        self.sx = a * self.sx + (1 - a) * rx
        self.sy = a * self.sy + (1 - a) * ry
        return self._shape(self.sx), self._shape(self.sy)

    def _shape(self, v: float) -> float:
        if abs(v) < 1e-3:
            return 0.0
        mag = min(1.0, abs(v))
        mag = self.deadzone + (1 - self.deadzone) * mag
        return mag if v > 0 else -mag


def to_axis(deflection: float, mn: int, mx: int) -> int:
    center = (mn + mx) / 2.0
    half = (mx - mn) / 2.0
    return int(round(center + deflection * half))
