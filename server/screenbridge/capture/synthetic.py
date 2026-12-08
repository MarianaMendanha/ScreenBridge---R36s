"""Synthetic test source for development without the console.

Draws a Nintendo-DS-like layout (two stacked screens) at 640x480 BGRX with a
moving block and, on the bottom screen, a crosshair at the position reported
by the simulated input backend. This lets the whole pipeline (capture ->
encode -> network -> client -> touch -> input backend -> screen) be tested
end-to-end on a PC.
"""

from __future__ import annotations

import time

from .base import CaptureSource, Frame


def _px(r: int, g: int, b: int) -> bytes:
    return bytes((b, g, r, 0))


class SyntheticCapture(CaptureSource):
    name = "synthetic"

    def __init__(self, width: int = 640, height: int = 480, pointer=None):
        self.width, self.height = width, height
        self.pitch = width * 4
        self.pointer = pointer  # input.simulated.PointerState or None
        self.n = 0
        self.base = b""
        # DS layout: two 256x192 screens scaled 1.25x = 320x240, stacked.
        self.sw, self.sh = 320, 240
        self.sx = (width - self.sw) // 2

    def open(self) -> None:
        buf = bytearray(_px(24, 26, 32) * (self.width * self.height))
        self._rect(buf, self.sx, 0, self.sw, self.sh, _px(40, 70, 120))
        self._rect(buf, self.sx, self.sh, self.sw, self.sh, _px(60, 110, 70))
        # grid on the bottom screen to check touch mapping
        for gx in range(0, self.sw, 32):
            self._rect(buf, self.sx + gx, self.sh, 1, self.sh, _px(80, 140, 90))
        for gy in range(0, self.sh, 32):
            self._rect(buf, self.sx, self.sh + gy, self.sw, 1, _px(80, 140, 90))
        self.base = bytes(buf)

    def _rect(self, buf: bytearray, x: int, y: int, w: int, h: int, color: bytes) -> None:
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(self.width, x + w), min(self.height, y + h)
        if x1 <= x0 or y1 <= y0:
            return
        row = color * (x1 - x0)
        for yy in range(y0, y1):
            o = yy * self.pitch + x0 * 4
            buf[o:o + len(row)] = row

    def grab(self) -> Frame:
        t0 = time.monotonic()
        self.n += 1
        buf = bytearray(self.base)
        # Bouncing block on the top screen (motion makes latency visible).
        span = self.sw - 32
        p = (self.n * 4) % (2 * span)
        bx = self.sx + (p if p < span else 2 * span - p)
        self._rect(buf, bx, 100, 32, 32, _px(250, 200, 60))
        # Frame counter as binary bar (bottom-left), handy to read lag in photos.
        for i in range(16):
            on = (self.n >> i) & 1
            self._rect(buf, 8 + i * 9, self.height - 14, 7, 7, _px(230, 230, 230) if on else _px(60, 60, 60))
        # Cursor from simulated input.
        if self.pointer is not None:
            px, py, down = self.pointer.position()
            cx, cy = int(px * (self.width - 1)), int(py * (self.height - 1))
            col = _px(255, 60, 60) if down else _px(255, 255, 255)
            self._rect(buf, cx - 10, cy, 21, 1, col)
            self._rect(buf, cx, cy - 10, 1, 21, col)
            if down:
                self._rect(buf, cx - 3, cy - 3, 7, 7, col)
        t1 = time.monotonic()
        return Frame(bytes(buf), self.width, self.height, self.pitch, "BGRX",
                     t_capture=t0 * 1000.0, capture_ms=(t1 - t0) * 1000.0)

    def describe(self) -> dict:
        return {"backend": self.name, "width": self.width, "height": self.height, "fmt": "BGRX"}
