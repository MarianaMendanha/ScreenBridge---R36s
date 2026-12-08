"""Legacy /dev/fb0 capture.

On KMS systems (Arch-R, ArkOS) /dev/fb0 is usually the fbdev *emulation*
buffer used only by the text console; games render on DRM planes, so fbdev
often shows a black or stale image. Kept as a fallback for systems where it
does reflect the screen (diagnostics tell you which case you are in).
"""

from __future__ import annotations

import fcntl
import mmap
import os
import struct
import time

from .base import CaptureError, CaptureSource, Frame

FBIOGET_VSCREENINFO = 0x4600
FBIOGET_FSCREENINFO = 0x4602

# struct fb_var_screeninfo: 40 x u32
_VAR = struct.Struct("=40I")
# struct fb_fix_screeninfo with native alignment (unsigned long differs 32/64-bit)
_FIX = struct.Struct("@16sLIIIIHHHILIIH2H")


class FbdevCapture(CaptureSource):
    name = "fbdev"

    def __init__(self, device: str = "/dev/fb0"):
        self.device = device
        self.fd = -1
        self.mm = None
        self.info: dict = {}

    def open(self) -> None:
        try:
            self.fd = os.open(self.device, os.O_RDONLY | os.O_CLOEXEC)
        except OSError as e:
            raise CaptureError(f"cannot open {self.device}: {e}") from e
        fix = bytearray(_FIX.size + 16)
        fcntl.ioctl(self.fd, FBIOGET_FSCREENINFO, fix, True)
        f = _FIX.unpack_from(fix)
        smem_len, line_length = f[2], f[9]
        var = self._var()
        bpp = var[6]
        red_off = var[8]
        if bpp == 32:
            fmt = "BGRX" if red_off == 16 else "RGBX"
        elif bpp == 16:
            fmt = "RGB565"
        else:
            raise CaptureError(f"unsupported fbdev depth {bpp} bpp")
        self.mm = mmap.mmap(self.fd, smem_len, mmap.MAP_SHARED, mmap.PROT_READ)
        self.info = {"width": var[0], "height": var[1], "bpp": bpp, "pitch": line_length, "fmt": fmt,
                     "virtual_height": var[3], "smem_len": smem_len, "id": f[0].rstrip(b"\0").decode(errors="replace")}

    def _var(self):
        var = bytearray(_VAR.size)
        fcntl.ioctl(self.fd, FBIOGET_VSCREENINFO, var, True)
        return _VAR.unpack(var)

    def grab(self) -> Frame:
        t0 = time.monotonic()
        var = self._var()  # yoffset tells which page is displayed (double buffering)
        w, h, yoff = var[0], var[1], var[5]
        pitch = self.info["pitch"]
        start = yoff * pitch
        data = self.mm[start:start + pitch * h]
        t1 = time.monotonic()
        return Frame(data, w, h, pitch, self.info["fmt"], t_capture=t0 * 1000.0, capture_ms=(t1 - t0) * 1000.0)

    def close(self) -> None:
        if self.mm is not None:
            self.mm.close()
            self.mm = None
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def describe(self) -> dict:
        return {"backend": self.name, "device": self.device, **self.info}
