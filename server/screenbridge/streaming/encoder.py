"""JPEG encoders.

Why JPEG (not H.264)? See docs/ARCHITECTURE.md. Short version: the RK3326 has
no H.264 *encoder* usable from mainline Linux, software x264 at 640x480/30fps
would steal 1-2 of the 4 Cortex-A35 cores from the emulator, and every frame
being independent means zero decoder buffering in the browser and instant
recovery from Wi-Fi hiccups. libjpeg-turbo (NEON SIMD) encodes 640x480 in a
few ms on one core and accepts the XRGB scanout buffer directly.

Backends:
  turbojpeg : ctypes binding to libturbojpeg (part of Arch's libjpeg-turbo
              package). Zero-copy input, no Python dependencies. Preferred.
  pillow    : fallback when libturbojpeg is missing (needs python-pillow).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import io
import logging
import os
import platform
import time

from ..capture.base import Frame

log = logging.getLogger("screenbridge.encoder")

TJPF = {"RGB": 0, "BGR": 1, "RGBX": 2, "BGRX": 3}
TJSAMP = {"444": 0, "422": 1, "420": 2}
TJFLAG_NOREALLOC = 1024
TJFLAG_FASTDCT = 2048


class EncoderError(RuntimeError):
    pass


class TurboJpegEncoder:
    name = "turbojpeg"
    CANDIDATES = [
        "libturbojpeg.so.0", "libturbojpeg.so",
        "/usr/lib/libturbojpeg.so.0", "/usr/lib/aarch64-linux-gnu/libturbojpeg.so.0",
        "/opt/homebrew/lib/libturbojpeg.dylib", "/usr/local/lib/libturbojpeg.dylib",
    ]

    @staticmethod
    def bundled() -> list:
        """Library shipped with ScreenBridge (server/screenbridge/vendor/<os>-<arch>/)."""
        arch = {"arm64": "aarch64"}.get(platform.machine(), platform.machine())
        d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor",
                         f"{platform.system().lower()}-{arch}")
        return [os.path.join(d, "libturbojpeg.so.0")]

    def __init__(self):
        lib = None
        found = ctypes.util.find_library("turbojpeg")
        for cand in ([found] if found else []) + self.CANDIDATES + self.bundled():
            try:
                lib = ctypes.CDLL(cand)
                self.path = cand
                break
            except OSError:
                continue
        if lib is None:
            raise EncoderError("libturbojpeg not found")
        self.lib = lib
        lib.tjInitCompress.restype = ctypes.c_void_p
        lib.tjBufSize.restype = ctypes.c_ulong
        lib.tjBufSize.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lib.tjCompress2.restype = ctypes.c_int
        lib.tjCompress2.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_ulong), ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ]
        lib.tjAlloc.restype = ctypes.c_void_p
        lib.tjAlloc.argtypes = [ctypes.c_int]
        lib.tjFree.argtypes = [ctypes.c_void_p]
        if hasattr(lib, "tjGetErrorStr2"):  # libjpeg-turbo >= 2.0
            lib.tjGetErrorStr2.restype = ctypes.c_char_p
            lib.tjGetErrorStr2.argtypes = [ctypes.c_void_p]
            self._err = lambda: lib.tjGetErrorStr2(self.handle)
        else:
            lib.tjGetErrorStr.restype = ctypes.c_char_p
            self._err = lib.tjGetErrorStr
        self.handle = lib.tjInitCompress()
        if not self.handle:
            raise EncoderError("tjInitCompress failed")
        self.out = ctypes.c_void_p(None)
        self.out_cap = 0

    def encode(self, frame: Frame, quality: int, subsampling: str = "420") -> bytes:
        if frame.fmt not in TJPF:
            frame = to_rgb(frame)
        samp = TJSAMP.get(subsampling, 2)
        need = self.lib.tjBufSize(frame.width, frame.height, samp)
        if need > self.out_cap:  # preallocate once, reuse every frame
            if self.out:
                self.lib.tjFree(self.out)
            self.out = ctypes.c_void_p(self.lib.tjAlloc(need))
            self.out_cap = need
        size = ctypes.c_ulong(self.out_cap)
        src = frame.data
        if isinstance(src, memoryview):
            src = src.tobytes()
        # bytes -> c_char_p style pointer without copying
        src_buf = ctypes.c_char_p(src) if isinstance(src, bytes) else (ctypes.c_char * len(src)).from_buffer(src)
        rc = self.lib.tjCompress2(self.handle, ctypes.cast(src_buf, ctypes.c_void_p), frame.width, frame.pitch,
                                  frame.height, TJPF[frame.fmt], ctypes.byref(self.out), ctypes.byref(size),
                                  samp, int(quality), TJFLAG_NOREALLOC | TJFLAG_FASTDCT)
        if rc != 0:
            raise EncoderError((self._err() or b"tjCompress2 failed").decode(errors="replace"))
        return ctypes.string_at(self.out, size.value)


class PillowEncoder:
    name = "pillow"

    def __init__(self):
        try:
            from PIL import Image  # noqa: F401
        except ImportError as e:
            raise EncoderError("Pillow not installed") from e
        self.path = "PIL"

    def encode(self, frame: Frame, quality: int, subsampling: str = "420") -> bytes:
        img = frame_to_pil(frame)
        out = io.BytesIO()
        img.save(out, "JPEG", quality=int(quality), subsampling={"444": 0, "422": 1}.get(subsampling, 2))
        return out.getvalue()


def frame_to_pil(frame: Frame):
    from PIL import Image
    raw = {"BGRX": "BGRX", "RGBX": "RGBX", "RGB565": "BGR;16", "RGB": "RGB", "BGR": "BGR"}[frame.fmt]
    return Image.frombuffer("RGB", (frame.width, frame.height), bytes(frame.data), "raw", raw, frame.pitch, 1)


def to_rgb(frame: Frame) -> Frame:
    """Convert unusual formats (RGB565) to RGB. Requires Pillow."""
    try:
        img = frame_to_pil(frame)
    except ImportError as e:
        raise EncoderError(f"pixel format {frame.fmt} needs Pillow for conversion") from e
    return Frame(img.tobytes(), frame.width, frame.height, frame.width * 3, "RGB", frame.t_capture, frame.capture_ms)


def _make(name: str):
    if name == "hantro":
        from .hwjpeg import HantroJpegEncoder
        return HantroJpegEncoder()
    return TurboJpegEncoder() if name == "turbojpeg" else PillowEncoder()


def create_encoder(preference: str = "auto"):
    """auto: the console's hardware JPEG encoder when there is one, else libjpeg-turbo, else Pillow."""
    order = ["hantro", "turbojpeg", "pillow"] if preference == "auto" else [preference]
    errors = []
    for name in order:
        try:
            enc = _make(name)
            log.info("encoder: %s (%s)", enc.name, enc.path)
            return enc
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}: {e}")
    raise EncoderError("no JPEG encoder available -> " + " | ".join(errors)
                       + " (install libjpeg-turbo or python-pillow)")


# --- scaling -------------------------------------------------------------------
def scale_frame(frame: Frame, scale: float) -> Frame:
    """Downscale. 0.5 works without any dependency for 32-bit formats."""
    if scale >= 0.999:
        return frame
    if abs(scale - 0.5) < 1e-3 and frame.fmt in ("BGRX", "RGBX") and (frame.pitch // 4) % 2 == 0:
        return half_nearest(frame)
    try:
        from PIL import Image
    except ImportError:
        if frame.fmt in ("BGRX", "RGBX") and (frame.pitch // 4) % 2 == 0:
            return half_nearest(frame)  # best effort without Pillow
        return frame
    img = frame_to_pil(frame)
    w, h = max(2, int(frame.width * scale)), max(2, int(frame.height * scale))
    img = img.resize((w, h), Image.BILINEAR)
    return Frame(img.tobytes(), w, h, w * 3, "RGB", frame.t_capture, frame.capture_ms)


def half_nearest(frame: Frame) -> Frame:
    """Nearest-neighbour 1/2 downscale using C-level slicing only.

    Taking every other 32-bit pixel of the whole buffer keeps row starts
    aligned when the pitch (in pixels) is even; skipping odd rows is then
    just a matter of doubling the pitch passed to the encoder.
    """
    mv = memoryview(frame.data)
    if mv.nbytes % 4:
        mv = mv[: mv.nbytes - mv.nbytes % 4]
    px = mv.cast("I")[::2].tobytes()
    return Frame(px, frame.width // 2, frame.height // 2, frame.pitch, frame.fmt, frame.t_capture, frame.capture_ms)


def benchmark(encoder, frame: Frame, quality: int = 70, n: int = 30) -> float:
    t0 = time.perf_counter()
    for _ in range(n):
        encoder.encode(frame, quality)
    return (time.perf_counter() - t0) * 1000.0 / n
