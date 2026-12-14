"""JPEG on the console's video encoder (Hantro VPU, V4L2 memory-to-memory).

The RK3326 has a hardware JPEG encoder (/dev/video0, "rockchip,px30-vpu-enc"
on mainline Linux). Encoding a whole 640x480 picture there takes ~3.7 ms of
wall time and almost no CPU, against ~17-19 ms of one Cortex-A35 core for
libjpeg-turbo. That CPU goes back to the game.

The encoder takes YUV 4:2:0, not RGB, so the colour conversion stays on the
CPU: libjpeg-turbo's tjEncodeYUVPlanes (NEON) writes it straight into the
encoder's own buffers (no extra copy).

Used for whole frames and for patches of a few fixed heights (BUCKETS): the
delta encoder widens a changed run of rows to the next of those heights with
rows of the current picture (align()), and each height keeps its own encoder
context (every open() of the V4L2 node is a separate context), so nothing is
reconfigured from frame to frame. Patches of 1 or 2 strips stay in
libjpeg-turbo: they are cheap anyway. 4:4:4 also stays in software (the
hardware does 4:2:0 only). Any error from the driver switches the hardware off for the rest
of the run and libjpeg-turbo takes over, so a kernel without the driver, or
with a different one, only loses the speed-up.
"""

from __future__ import annotations

import ctypes
import fcntl
import glob
import logging
import mmap
import os
import select
import struct

from ..capture.base import Frame, frame_address
from .encoder import TJPF, EncoderError, TurboJpegEncoder

log = logging.getLogger("screenbridge.hwjpeg")


def _ioc(d, nr, size):
    return (d << 30) | (size << 16) | (ord("V") << 8) | nr


QUERYCAP = _ioc(2, 0, 104)
ENUM_FMT = _ioc(3, 2, 64)
S_FMT = _ioc(3, 5, 208)
REQBUFS = _ioc(3, 8, 20)
QUERYBUF = _ioc(3, 9, 88)
QBUF = _ioc(3, 15, 88)
DQBUF = _ioc(3, 17, 88)
STREAMON = _ioc(1, 18, 4)
STREAMOFF = _ioc(1, 19, 4)
S_CTRL = _ioc(3, 28, 8)
OUT, CAP = 10, 9          # V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE / CAPTURE_MPLANE
MEM_MMAP = 1
CID_JPEG_QUALITY = 0x009D0903
YM12 = struct.unpack("<I", b"YM12")[0]
JPEG = struct.unpack("<I", b"JPEG")[0]
TJSAMP_420 = 2


def find_device() -> str | None:
    """The V4L2 node of a Hantro encoder that makes JPEG from YM12."""
    for path in sorted(glob.glob("/dev/video*")):
        try:
            fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        except OSError:
            continue
        try:
            cap = bytearray(104)
            fcntl.ioctl(fd, QUERYCAP, cap)
            if not cap[:16].startswith(b"hantro"):
                continue
            fmts = {OUT: set(), CAP: set()}
            for t in fmts:
                for i in range(16):
                    b = bytearray(64)
                    struct.pack_into("II", b, 0, i, t)
                    try:
                        fcntl.ioctl(fd, ENUM_FMT, b)
                    except OSError:
                        break
                    fmts[t].add(struct.unpack_from("<I", b, 44)[0])
            if YM12 in fmts[OUT] and JPEG in fmts[CAP]:
                return path
        except OSError:
            continue
        finally:
            os.close(fd)
    return None


class _Buf:
    """One V4L2 multi-planar MMAP buffer."""

    def __init__(self, fd, t, nplanes):
        self.fd, self.t, self.n = fd, t, nplanes
        self.planes = ctypes.create_string_buffer(64 * nplanes)
        self.maps = []
        b = self._v4l2buf()
        fcntl.ioctl(fd, QUERYBUF, b)
        for k in range(nplanes):
            length, off = struct.unpack_from("II", self.planes, 64 * k + 4)
            self.maps.append(mmap.mmap(fd, length, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=off))
        self.addrs = [ctypes.addressof(ctypes.c_char.from_buffer(m)) for m in self.maps]

    def _v4l2buf(self):
        b = bytearray(88)
        struct.pack_into("II", b, 0, 0, self.t)
        struct.pack_into("I", b, 60, MEM_MMAP)
        struct.pack_into("Q", b, 64, ctypes.addressof(self.planes))
        struct.pack_into("I", b, 72, self.n)
        return b

    def queue(self, used):
        ctypes.memset(self.planes, 0, 64 * self.n)
        for k, u in enumerate(used):
            struct.pack_into("I", self.planes, 64 * k, u)
        fcntl.ioctl(self.fd, QBUF, self._v4l2buf())

    def dequeue(self) -> int:
        fcntl.ioctl(self.fd, DQBUF, self._v4l2buf())
        return struct.unpack_from("I", self.planes, 0)[0]

    def close(self):
        for m in self.maps:
            try:
                m.close()
            except BufferError:  # a ctypes view is still alive; the GC frees it later
                pass
        self.maps = []


class _Context:
    """One encoder context, configured once for one picture size."""

    def __init__(self, device: str, w: int, h: int):
        self.fd = os.open(device, os.O_RDWR | os.O_NONBLOCK)
        self.size = (w, h)
        self.quality = None
        self.out = self.cap = None
        try:
            w2, h2, strides = self._s_fmt(OUT, YM12, w, h, 3)
            if (w2, h2) != (w, h) or len(strides) != 3:
                raise EncoderError(f"hardware wants {w2}x{h2}, not {w}x{h}")
            self._s_fmt(CAP, JPEG, w, h, 1)
            self._reqbufs(OUT, 1)
            self._reqbufs(CAP, 1)
            self.out = _Buf(self.fd, OUT, 3)
            self.cap = _Buf(self.fd, CAP, 1)
            self.strides = (ctypes.c_int * 3)(*strides)
            self.plane_ptrs = (ctypes.c_void_p * 3)(*self.out.addrs)
            self.used = [strides[0] * h, strides[1] * h // 2, strides[2] * h // 2]
            for t in (OUT, CAP):
                fcntl.ioctl(self.fd, STREAMON, struct.pack("I", t))
        except Exception:
            self.close()
            raise

    def _s_fmt(self, t, pf, w, h, nplanes):
        b = bytearray(208)
        struct.pack_into("I", b, 0, t)
        struct.pack_into("IIII", b, 8, w, h, pf, 1)  # field = NONE
        b[188] = nplanes
        fcntl.ioctl(self.fd, S_FMT, b)
        w2, h2 = struct.unpack_from("II", b, 8)
        strides = [struct.unpack_from("I", b, 8 + 20 + 20 * k + 4)[0] for k in range(b[188])]
        return w2, h2, strides

    def _reqbufs(self, t, n):
        b = bytearray(20)
        struct.pack_into("III", b, 0, n, t, MEM_MMAP)
        fcntl.ioctl(self.fd, REQBUFS, b)

    def set_quality(self, q):
        q = max(5, min(100, int(q)))
        if q != self.quality:
            c = bytearray(8)
            struct.pack_into("Ii", c, 0, CID_JPEG_QUALITY, q)
            fcntl.ioctl(self.fd, S_CTRL, c)
            self.quality = q

    def close(self):
        if self.fd < 0:
            return
        for t in (OUT, CAP):
            try:
                fcntl.ioctl(self.fd, STREAMOFF, struct.pack("I", t))
            except OSError:
                pass
        for buf in (self.out, self.cap):
            if buf is not None:
                buf.close()
        self.out = self.cap = None
        for t in (OUT, CAP):
            try:
                self._reqbufs(t, 0)
            except OSError:
                pass
        try:
            os.close(self.fd)
        except OSError:
            pass
        self.fd = -1


class HantroJpegEncoder:
    name = "hantro"
    TIMEOUT_S = 0.5
    # Patch heights encoded in hardware (multiples of the 16-row strip). A run
    # of changed rows is widened to the next one; above the last, more than
    # 70% of the screen changed and the whole frame is sent anyway.
    BUCKETS = (48, 64, 96, 128, 192, 256, 336)
    MIN_ROWS = 48           # 1-2 strips: libjpeg-turbo (cheap, no hardware round trip)
    MAX_CONTEXTS = 8

    def __init__(self, device: str | None = None, soft: TurboJpegEncoder | None = None):
        self.soft = soft or TurboJpegEncoder()
        self.device = device or find_device()
        if not self.device:
            raise EncoderError("no Hantro JPEG encoder (/dev/video*)")
        self.path = f"{self.device} + {self.soft.path}"
        lib = self.soft.lib
        if not hasattr(lib, "tjEncodeYUVPlanes"):
            raise EncoderError("libturbojpeg without tjEncodeYUVPlanes")
        lib.tjEncodeYUVPlanes.restype = ctypes.c_int
        lib.tjEncodeYUVPlanes.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_int), ctypes.c_int, ctypes.c_int]
        self.contexts: dict = {}   # (w, h) -> _Context, oldest use first
        self.disabled = None
        self.largest = 0
        self.width = 0             # width of the whole frames seen
        self.hw_frames = 0

    # -- which pictures go to the hardware -------------------------------------------
    def usable(self, frame: Frame, subsampling: str) -> bool:
        return (not self.disabled and subsampling in ("420", "") and frame.fmt in TJPF
                and frame.width % 16 == 0 and frame.width >= 96)

    def align(self, y0: int, y1: int, height: int):
        """Widen rows [y0, y1) of a `height`-row frame to a hardware height
        (see BUCKETS), staying inside the frame. Unchanged when the run is
        small (software) or no height fits (bigger than the last)."""
        rows = y1 - y0
        if self.disabled or rows < self.MIN_ROWS or rows >= height:
            return y0, y1
        for b in self.BUCKETS:
            if b >= rows:
                if b >= height:
                    return y0, y1
                if y0 + b <= height:
                    return y0, y0 + b
                return height - b, height
        return y0, y1

    def wants(self, frame: Frame, subsampling: str) -> bool:
        if not self.usable(frame, subsampling):
            return False
        if frame.height % 16 or frame.height < 32:
            return False
        area = frame.width * frame.height
        self.largest = max(self.largest, area)
        return area * 2 >= self.largest or (frame.height in self.BUCKETS and frame.height >= self.MIN_ROWS)

    def encode(self, frame: Frame, quality: int, subsampling: str = "420") -> bytes:
        if not self.wants(frame, subsampling):
            return self.soft.encode(frame, quality, subsampling)
        try:
            return self._encode_hw(frame, quality)
        except (OSError, EncoderError) as e:
            self.disabled = str(e)
            log.warning("hardware JPEG off (%s): using %s", e, self.soft.name)
            self._close_all()
            return self.soft.encode(frame, quality, subsampling)

    # -- hardware ------------------------------------------------------------------------
    def _context(self, w: int, h: int) -> _Context:
        key = (w, h)
        ctx = self.contexts.pop(key, None)
        if ctx is None:
            ctx = _Context(self.device, w, h)
            while len(self.contexts) >= self.MAX_CONTEXTS:
                self.contexts.pop(next(iter(self.contexts))).close()
        self.contexts[key] = ctx  # most recently used last
        return ctx

    def _encode_hw(self, frame: Frame, quality: int) -> bytes:
        ctx = self._context(frame.width, frame.height)
        ctx.set_quality(quality)
        addr, _keep = frame_address(frame)  # read in place, no copy
        lib = self.soft.lib
        rc = lib.tjEncodeYUVPlanes(self.soft.handle, ctypes.c_void_p(addr), frame.width,
                                   frame.pitch, frame.height, TJPF[frame.fmt], ctx.plane_ptrs, ctx.strides,
                                   TJSAMP_420, 2048)
        if rc != 0:
            raise EncoderError("tjEncodeYUVPlanes failed")
        ctx.cap.queue([0])
        ctx.out.queue(ctx.used)
        if not select.select([ctx.fd], [], [], self.TIMEOUT_S)[0]:
            raise EncoderError("hardware encoder timed out")
        n = ctx.cap.dequeue()
        ctx.out.dequeue()
        if n < 4 or ctx.cap.maps[0][:2] != b"\xff\xd8":
            raise EncoderError("hardware returned no JPEG")
        self.hw_frames += 1
        return ctx.cap.maps[0][:n]

    def _close_all(self):
        for ctx in self.contexts.values():
            try:
                ctx.close()
            except OSError:
                pass
        self.contexts.clear()

    def close(self):
        self._close_all()
