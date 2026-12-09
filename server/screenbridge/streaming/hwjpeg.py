"""JPEG on the console's video encoder (Hantro VPU, V4L2 memory-to-memory).

The RK3326 has a hardware JPEG encoder (/dev/video0, "rockchip,px30-vpu-enc"
on mainline Linux). Encoding a whole 640x480 picture there takes ~3.7 ms of
wall time and almost no CPU, against ~17-19 ms of one Cortex-A35 core for
libjpeg-turbo. That CPU goes back to the game.

The encoder takes YUV 4:2:0, not RGB, so the colour conversion stays on the
CPU: libjpeg-turbo's tjEncodeYUVPlanes (NEON) writes it straight into the
encoder's own buffers (no extra copy).

Used for the big pictures only (whole frames and large patches). Small patches
keep libjpeg-turbo: they are cheap anyway and every size change means
reconfiguring the hardware. 4:4:4 also stays in software (the hardware does
4:2:0 only). Any error from the driver switches the hardware off for the rest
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

from ..capture.base import Frame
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


class HantroJpegEncoder:
    name = "hantro"
    TIMEOUT_S = 0.5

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
        self.fd = os.open(self.device, os.O_RDWR | os.O_NONBLOCK)
        self.size = None
        self.quality = None
        self.out = self.cap = None
        self.disabled = None
        self.largest = 0
        self.hw_frames = 0

    # -- hardware setup ---------------------------------------------------------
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

    def _teardown(self):
        if self.size is None:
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
        self.size = None
        self.quality = None

    def _configure(self, w, h):
        self._teardown()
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
        self.size = (w, h)

    def _set_quality(self, q):
        q = max(5, min(100, int(q)))
        if q != self.quality:
            c = bytearray(8)
            struct.pack_into("Ii", c, 0, CID_JPEG_QUALITY, q)
            fcntl.ioctl(self.fd, S_CTRL, c)
            self.quality = q

    # -- encoding ---------------------------------------------------------------
    def wants(self, frame: Frame, subsampling: str) -> bool:
        if self.disabled or subsampling not in ("420", "") or frame.fmt not in TJPF:
            return False
        if frame.width % 16 or frame.height % 16 or frame.width < 64 or frame.height < 64:
            return False
        area = frame.width * frame.height
        self.largest = max(self.largest, area)
        return area * 2 >= self.largest  # whole frames and big patches

    def encode(self, frame: Frame, quality: int, subsampling: str = "420") -> bytes:
        if not self.wants(frame, subsampling):
            return self.soft.encode(frame, quality, subsampling)
        try:
            return self._encode_hw(frame, quality)
        except (OSError, EncoderError) as e:
            self.disabled = str(e)
            log.warning("hardware JPEG off (%s): using %s", e, self.soft.name)
            try:
                self._teardown()
            except OSError:
                pass
            return self.soft.encode(frame, quality, subsampling)

    def _encode_hw(self, frame: Frame, quality: int) -> bytes:
        if self.size != (frame.width, frame.height):
            self._configure(frame.width, frame.height)
        self._set_quality(quality)
        src = frame.data
        if isinstance(src, memoryview) and not src.readonly:
            src_buf = (ctypes.c_char * len(src)).from_buffer(src)
        elif isinstance(src, (bytes, memoryview)):
            src_buf = ctypes.c_char_p(bytes(src))
        else:
            src_buf = (ctypes.c_char * len(src)).from_buffer(src)
        lib = self.soft.lib
        rc = lib.tjEncodeYUVPlanes(self.soft.handle, ctypes.cast(src_buf, ctypes.c_void_p), frame.width,
                                   frame.pitch, frame.height, TJPF[frame.fmt], self.plane_ptrs, self.strides,
                                   TJSAMP_420, 2048)
        if rc != 0:
            raise EncoderError("tjEncodeYUVPlanes failed")
        self.cap.queue([0])
        self.out.queue(self.used)
        if not select.select([self.fd], [], [], self.TIMEOUT_S)[0]:
            raise EncoderError("hardware encoder timed out")
        n = self.cap.dequeue()
        self.out.dequeue()
        if n < 4 or self.cap.maps[0][:2] != b"\xff\xd8":
            raise EncoderError("hardware returned no JPEG")
        self.hw_frames += 1
        return self.cap.maps[0][:n]

    def close(self):
        try:
            self._teardown()
        finally:
            os.close(self.fd)
