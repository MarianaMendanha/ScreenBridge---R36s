"""Common types for capture sources."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

# Pixel formats understood by the encoders. Names describe byte order in memory.
#   BGRX : B,G,R,X  (DRM XRGB8888 / ARGB8888 on little-endian)
#   RGBX : R,G,B,X  (DRM XBGR8888 / ABGR8888)
#   RGB565: 16-bit little-endian
FORMATS_32 = ("BGRX", "RGBX")


@dataclass
class Frame:
    data: bytes | bytearray | memoryview
    width: int
    height: int
    pitch: int
    fmt: str
    t_capture: float = field(default_factory=lambda: time.monotonic() * 1000.0)  # ms
    capture_ms: float = 0.0


class CaptureError(RuntimeError):
    pass


class CaptureSource:
    """Interface: open() once, grab() per frame, close() when idle."""

    name = "base"

    def open(self) -> None:  # pragma: no cover - interface
        pass

    def grab(self) -> Frame:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - interface
        pass

    def describe(self) -> dict:
        return {"backend": self.name}


# --- ioctl number helpers (Linux generic encoding) -------------------------
_IOC_NONE, _IOC_WRITE, _IOC_READ = 0, 1, 2


def _IOC(direction: int, typ: int, nr: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (typ << 8) | nr


def IOW(typ: str, nr: int, size: int) -> int:
    return _IOC(_IOC_WRITE, ord(typ), nr, size)


def IOR(typ: str, nr: int, size: int) -> int:
    return _IOC(_IOC_READ, ord(typ), nr, size)


def IOWR(typ: str, nr: int, size: int) -> int:
    return _IOC(_IOC_READ | _IOC_WRITE, ord(typ), nr, size)


def IO(typ: str, nr: int) -> int:
    return _IOC(_IOC_NONE, ord(typ), nr, 0)
