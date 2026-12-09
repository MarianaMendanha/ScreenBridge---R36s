"""DRM/KMS scanout capture (same idea as FFmpeg's kmsgrab, without FFmpeg).

How it works:
  1. Ask KMS which framebuffer is currently being scanned out on the active
     CRTC/plane (DRM_IOCTL_MODE_GETPLANE / GETCRTC — cheap ioctls).
  2. Get a GEM handle for it (GETFB2/GETFB; requires root / CAP_SYS_ADMIN).
  3. Export it as a dma-buf (PRIME) and mmap it read-only. Mappings are cached
     per fb_id, so with double/triple buffering we only map 2-3 buffers once.
  4. Each grab = a few ioctls + one memcpy of the visible area (~1.2 MB at
     640x480x4). No GPU readback, no extra conversion.

Limitations (documented in docs/ARCHITECTURE.md):
  * Only the topmost/largest active plane is captured (no plane composition).
  * Tiled/compressed framebuffers (AFBC, non-linear modifiers) are rejected.
  * Needs root (the Arch-R default session runs as root).
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import mmap
import os
import struct
import time

from .base import IOW, IOWR, CaptureError, CaptureSource, Frame

# struct sizes (see include/uapi/drm/drm.h & drm_mode.h)
_SET_CLIENT_CAP = struct.Struct("=QQ")
_CARD_RES = struct.Struct("=QQQQIIIIIIII")
_MODEINFO = "IHHHHHHHHHHIII32s"
_CRTC = struct.Struct("=QIIIIIII" + _MODEINFO)
_FB_CMD = struct.Struct("=IIIIIII")
_FB_CMD2 = struct.Struct("=IIIII4I4I4I4x4Q")  # 4x = padding before u64 modifiers
_PLANE_RES = struct.Struct("=QI4x")
_GET_PLANE = struct.Struct("=IIIIIIQ")
_PRIME = struct.Struct("=IIi")
_GEM_CLOSE = struct.Struct("=II")
_MAP_DUMB = struct.Struct("=IIQ")
_DMABUF_SYNC = struct.Struct("=Q")

DRM_IOCTL_SET_CLIENT_CAP = IOW("d", 0x0D, _SET_CLIENT_CAP.size)
DRM_IOCTL_GEM_CLOSE = IOW("d", 0x09, _GEM_CLOSE.size)
DRM_IOCTL_PRIME_HANDLE_TO_FD = IOWR("d", 0x2D, _PRIME.size)
DRM_IOCTL_MODE_GETRESOURCES = IOWR("d", 0xA0, _CARD_RES.size)
DRM_IOCTL_MODE_GETCRTC = IOWR("d", 0xA1, _CRTC.size)
DRM_IOCTL_MODE_GETFB = IOWR("d", 0xAD, _FB_CMD.size)
DRM_IOCTL_MODE_MAP_DUMB = IOWR("d", 0xB3, _MAP_DUMB.size)
DRM_IOCTL_MODE_GETPLANERESOURCES = IOWR("d", 0xB5, _PLANE_RES.size)
DRM_IOCTL_MODE_GETPLANE = IOWR("d", 0xB6, _GET_PLANE.size)
DRM_IOCTL_MODE_GETFB2 = IOWR("d", 0xCE, _FB_CMD2.size)
DMA_BUF_IOCTL_SYNC = IOW("b", 0, _DMABUF_SYNC.size)

DRM_CLIENT_CAP_UNIVERSAL_PLANES = 2
DRM_CLOEXEC = os.O_CLOEXEC
DRM_RDWR = os.O_RDWR
DMA_BUF_SYNC_READ = 1
DMA_BUF_SYNC_START = 0
DMA_BUF_SYNC_END = 4

DRM_FORMAT_MOD_LINEAR = 0
DRM_FORMAT_MOD_INVALID = 0x00FFFFFFFFFFFFFF


def fourcc(code: str) -> int:
    a, b, c, d = (ord(x) for x in code)
    return a | (b << 8) | (c << 16) | (d << 24)


def fourcc_str(value: int) -> str:
    return "".join(chr((value >> (8 * i)) & 0xFF) for i in range(4))


FOURCC_TO_FMT = {
    fourcc("XR24"): ("BGRX", 4),
    fourcc("AR24"): ("BGRX", 4),
    fourcc("XB24"): ("RGBX", 4),
    fourcc("AB24"): ("RGBX", 4),
    fourcc("RG16"): ("RGB565", 2),
}


def _ioctl(fd: int, req: int, buf: bytearray) -> bytearray:
    fcntl.ioctl(fd, req, buf, True)
    return buf


class _Mapping:
    __slots__ = ("fb_id", "mm", "dmabuf_fd", "handle", "width", "height", "pitch", "offset", "fmt", "bpp", "created")

    def close(self, drm_fd: int) -> None:
        try:
            self.mm.close()
        except Exception:
            pass
        if self.dmabuf_fd >= 0:
            try:
                os.close(self.dmabuf_fd)
            except OSError:
                pass
        if self.handle:
            try:
                fcntl.ioctl(drm_fd, DRM_IOCTL_GEM_CLOSE, _GEM_CLOSE.pack(self.handle, 0))
            except OSError:
                pass


class DrmCapture(CaptureSource):
    name = "drm"
    CACHE_TTL_S = 5.0

    def __init__(self, device: str = "/dev/dri/card0"):
        self.device = device
        self.fd = -1
        self.planes: list[int] = []
        self.crtcs: list[int] = []
        self.cache: dict[int, _Mapping] = {}
        self.last_info: dict = {}
        self.cur_plane = 0  # plane (or -CRTC id) whose buffer we copied last
        self.torn_retries = 0

    # -- lifecycle -----------------------------------------------------------
    def open(self) -> None:
        try:
            self.fd = os.open(self.device, os.O_RDWR | os.O_CLOEXEC)
        except OSError as e:
            raise CaptureError(f"cannot open {self.device}: {e}") from e
        try:
            fcntl.ioctl(self.fd, DRM_IOCTL_SET_CLIENT_CAP, _SET_CLIENT_CAP.pack(DRM_CLIENT_CAP_UNIVERSAL_PLANES, 1))
        except OSError:
            pass  # old kernel: we fall back to CRTC primary fb
        self.crtcs = self._list_crtcs()
        self.planes = self._list_planes()
        if not self.crtcs and not self.planes:
            raise CaptureError("DRM device exposes no CRTCs/planes")

    def close(self) -> None:
        for m in self.cache.values():
            m.close(self.fd)
        self.cache.clear()
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    # -- enumeration ----------------------------------------------------------
    def _list_crtcs(self) -> list[int]:
        buf = bytearray(_CARD_RES.size)
        _ioctl(self.fd, DRM_IOCTL_MODE_GETRESOURCES, buf)
        vals = _CARD_RES.unpack(buf)
        count_crtcs = vals[5]
        if not count_crtcs:
            return []
        arr = (ctypes.c_uint32 * count_crtcs)()
        req = _CARD_RES.pack(0, ctypes.addressof(arr), 0, 0, 0, count_crtcs, 0, 0, 0, 0, 0, 0)
        buf = bytearray(req)
        _ioctl(self.fd, DRM_IOCTL_MODE_GETRESOURCES, buf)
        return list(arr)

    def _list_planes(self) -> list[int]:
        buf = bytearray(_PLANE_RES.size)
        try:
            _ioctl(self.fd, DRM_IOCTL_MODE_GETPLANERESOURCES, buf)
        except OSError:
            return []
        _, count = _PLANE_RES.unpack(buf)
        if not count:
            return []
        arr = (ctypes.c_uint32 * count)()
        buf = bytearray(_PLANE_RES.pack(ctypes.addressof(arr), count))
        _ioctl(self.fd, DRM_IOCTL_MODE_GETPLANERESOURCES, buf)
        return list(arr)

    def _get_plane(self, plane_id: int) -> tuple[int, int]:
        buf = bytearray(_GET_PLANE.pack(plane_id, 0, 0, 0, 0, 0, 0))
        _ioctl(self.fd, DRM_IOCTL_MODE_GETPLANE, buf)
        _pid, crtc_id, fb_id, *_ = _GET_PLANE.unpack(buf)
        return crtc_id, fb_id

    def _get_crtc(self, crtc_id: int) -> dict:
        buf = bytearray(_CRTC.size)
        struct.pack_into("=I", buf, 12, crtc_id)  # crtc_id field offset
        _ioctl(self.fd, DRM_IOCTL_MODE_GETCRTC, buf)
        v = _CRTC.unpack(buf)
        # fields: ptr, count_conn, crtc_id, fb_id, x, y, gamma, mode_valid, mode...
        return {"crtc_id": v[2], "fb_id": v[3], "mode_valid": v[7], "hdisplay": v[9], "vdisplay": v[14], "vrefresh": v[19]}

    def _active(self) -> list:
        """(fb id, source) currently scanned out; source = plane id, or -CRTC id."""
        out = []
        for pid in self.planes:
            try:
                crtc, fb = self._get_plane(pid)
            except OSError:
                continue
            if crtc and fb:
                out.append((fb, pid))
        if not out:
            for c in self.crtcs:
                try:
                    info = self._get_crtc(c)
                except OSError:
                    continue
                if info["mode_valid"] and info["fb_id"]:
                    out.append((info["fb_id"], -c))
        return out

    def active_fbs(self) -> list[int]:
        """fb ids currently scanned out, best candidate first."""
        return [fb for fb, _src in self._active()]

    def scanout_id(self) -> int:
        """Buffer on screen right now (one cheap ioctl). Changes on every page flip
        of a double/triple-buffered game, so the pump can capture each new frame."""
        src = self.cur_plane
        try:
            if src > 0:
                return self._get_plane(src)[1]
            if src < 0:
                return self._get_crtc(-src)["fb_id"]
        except OSError:
            pass
        return 0

    # -- mapping --------------------------------------------------------------
    def _fb_info(self, fb_id: int) -> dict:
        try:
            buf = bytearray(_FB_CMD2.pack(fb_id, *([0] * 4), *([0] * 12), *([0] * 4)))
            _ioctl(self.fd, DRM_IOCTL_MODE_GETFB2, buf)
            v = _FB_CMD2.unpack(buf)
            fmt = FOURCC_TO_FMT.get(v[3])
            return {
                "width": v[1], "height": v[2], "fourcc": fourcc_str(v[3]), "fmt": fmt,
                "handle": v[5], "pitch": v[9], "offset": v[13], "modifier": v[17], "flags": v[4],
            }
        except OSError as e:
            if e.errno not in (errno.EINVAL, errno.ENOTTY, errno.EOPNOTSUPP):
                raise
        buf = bytearray(_FB_CMD.pack(fb_id, 0, 0, 0, 0, 0, 0))
        _ioctl(self.fd, DRM_IOCTL_MODE_GETFB, buf)
        _id, w, h, pitch, bpp, depth, handle = _FB_CMD.unpack(buf)
        fmt = {32: ("BGRX", 4), 24: ("BGRX", 4), 16: ("RGB565", 2)}.get(bpp)
        return {"width": w, "height": h, "fourcc": f"bpp{bpp}/d{depth}", "fmt": fmt, "handle": handle,
                "pitch": pitch, "offset": 0, "modifier": DRM_FORMAT_MOD_LINEAR, "flags": 0}

    def _map(self, fb_id: int) -> _Mapping:
        info = self._fb_info(fb_id)
        self.last_info = {k: v for k, v in info.items() if k != "handle"}
        handle = info["handle"]
        if not handle:
            raise CaptureError("kernel returned no buffer handle (run ScreenBridge as root / CAP_SYS_ADMIN)")
        try:
            if info["fmt"] is None:
                raise CaptureError(f"unsupported pixel format {info['fourcc']}")
            if info["modifier"] not in (DRM_FORMAT_MOD_LINEAR, DRM_FORMAT_MOD_INVALID) and info["flags"] & 2:
                raise CaptureError(f"framebuffer uses modifier 0x{info['modifier']:x} (tiled/AFBC); not supported")
            size = info["offset"] + info["pitch"] * info["height"]
            m = _Mapping()
            m.fb_id, m.handle, m.dmabuf_fd = fb_id, handle, -1
            m.width, m.height, m.pitch, m.offset = info["width"], info["height"], info["pitch"], info["offset"]
            m.fmt, m.bpp = info["fmt"]
            m.created = time.monotonic()
            # Preferred: PRIME export -> mmap dma-buf.
            try:
                pbuf = bytearray(_PRIME.pack(handle, DRM_CLOEXEC | DRM_RDWR, -1))
                try:
                    _ioctl(self.fd, DRM_IOCTL_PRIME_HANDLE_TO_FD, pbuf)
                except OSError:
                    pbuf = bytearray(_PRIME.pack(handle, DRM_CLOEXEC, -1))
                    _ioctl(self.fd, DRM_IOCTL_PRIME_HANDLE_TO_FD, pbuf)
                m.dmabuf_fd = _PRIME.unpack(pbuf)[2]
                m.mm = mmap.mmap(m.dmabuf_fd, size, mmap.MAP_SHARED, mmap.PROT_READ)
            except OSError:
                if m.dmabuf_fd >= 0:
                    os.close(m.dmabuf_fd)
                    m.dmabuf_fd = -1
                # Fallback: dumb-buffer style fake offset on the DRM fd.
                dbuf = bytearray(_MAP_DUMB.pack(handle, 0, 0))
                _ioctl(self.fd, DRM_IOCTL_MODE_MAP_DUMB, dbuf)
                off = _MAP_DUMB.unpack(dbuf)[2]
                m.mm = mmap.mmap(self.fd, size, mmap.MAP_SHARED, mmap.PROT_READ, offset=off)
            return m
        except Exception:
            try:
                fcntl.ioctl(self.fd, DRM_IOCTL_GEM_CLOSE, _GEM_CLOSE.pack(handle, 0))
            except OSError:
                pass
            raise

    def _mapping_for(self, fb_id: int) -> _Mapping:
        now = time.monotonic()
        m = self.cache.get(fb_id)
        if m and now - m.created < self.CACHE_TTL_S:
            return m
        if m:
            m.close(self.fd)
            del self.cache[fb_id]
        m = self._map(fb_id)
        self.cache[fb_id] = m
        # Evict stale entries (old swapchain buffers).
        if len(self.cache) > 6:
            for k in sorted(self.cache, key=lambda k: self.cache[k].created)[:-4]:
                self.cache.pop(k).close(self.fd)
        return m

    # -- grab -----------------------------------------------------------------
    def grab(self) -> Frame:
        """Copy the buffer on screen. A game draws its next frame into the buffer
        it just replaced: if it flips while we copy, our copy gets a *newer*
        frame mixed in and the next grab (the other buffer) looks older, so motion
        went back and forth. So: after copying, check the buffer is still the one
        on screen (it is then never being drawn into) and copy again if not."""
        t0 = time.monotonic()
        for attempt in range(3):
            frame, src_id, fb_id = self._copy_current(t0)
            if src_id == 0 or attempt == 2 or self.scanout_id() == fb_id:
                break
            self.torn_retries += 1
        return frame

    def _copy_current(self, t0: float):
        act = self._active()
        if not act:
            raise CaptureError("no active framebuffer (display off?)")
        # Choose the largest active plane (usually the game's primary plane).
        best, best_src = None, 0
        for fb, src_id in act:
            m = self._mapping_for(fb)
            if best is None or m.width * m.height > best.width * best.height:
                best, best_src = m, src_id
        m = best
        self.cur_plane = best_src
        size = m.pitch * m.height
        sync = m.dmabuf_fd >= 0
        if sync:
            try:
                fcntl.ioctl(m.dmabuf_fd, DMA_BUF_IOCTL_SYNC, _DMABUF_SYNC.pack(DMA_BUF_SYNC_START | DMA_BUF_SYNC_READ))
            except OSError:
                sync = False
        data = m.mm[m.offset:m.offset + size]  # single memcpy out of (possibly uncached) memory
        if sync:
            try:
                fcntl.ioctl(m.dmabuf_fd, DMA_BUF_IOCTL_SYNC, _DMABUF_SYNC.pack(DMA_BUF_SYNC_END | DMA_BUF_SYNC_READ))
            except OSError:
                pass
        t1 = time.monotonic()
        return (Frame(data, m.width, m.height, m.pitch, m.fmt, t_capture=t0 * 1000.0, capture_ms=(t1 - t0) * 1000.0),
                best_src, m.fb_id)

    def describe(self) -> dict:
        d = {"backend": self.name, "device": self.device, "planes": len(self.planes), "crtcs": len(self.crtcs),
             "torn_retries": self.torn_retries}
        d.update(self.last_info)
        return d
