"""Show a Canvas on the console screen through SDL2 (ctypes, KMSDRM on device).

SDL2 is already on every supported firmware (emulators use it). We only use
video + keyboard events; the gamepad is read directly from evdev (input.py)
so no controller mapping database is needed.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os

SDL_INIT_VIDEO = 0x20
SDL_WINDOW_FULLSCREEN_DESKTOP = 0x1001
SDL_WINDOWPOS_UNDEFINED = 0x1FFF0000
SDL_PIXELFORMAT_ARGB8888 = 0x16362004
SDL_TEXTUREACCESS_STREAMING = 1
SDL_QUIT, SDL_KEYDOWN = 0x100, 0x300

KEYS = {0x40000052: "up", 0x40000051: "down", 0x40000050: "left", 0x4000004F: "right",
        13: "ok", 32: "ok", 27: "quit", 8: "back", ord("q"): "quit",
        0x4000004B: "tab_prev", 0x4000004E: "tab_next"}


class _DisplayMode(ctypes.Structure):
    _fields_ = [("format", ctypes.c_uint32), ("w", ctypes.c_int), ("h", ctypes.c_int),
                ("refresh_rate", ctypes.c_int), ("driverdata", ctypes.c_void_p)]


SDL_INIT_JOYSTICK = 0x200


class _GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_uint8 * 16)]


class SDLDisplay:
    def __init__(self, w: int, h: int, windowed: bool = False):
        name = ctypes.util.find_library("SDL2") or "libSDL2-2.0.so.0"
        lib = None
        for cand in (name, "libSDL2-2.0.so.0", "/opt/homebrew/lib/libSDL2.dylib", "libSDL2.so"):
            try:
                lib = ctypes.CDLL(cand)
                break
            except OSError:
                continue
        if lib is None:
            raise RuntimeError("SDL2 not found")
        self.sdl = s = lib
        s.SDL_GetError.restype = ctypes.c_char_p
        s.SDL_CreateWindow.restype = ctypes.c_void_p
        s.SDL_CreateWindow.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_uint32]
        s.SDL_CreateRenderer.restype = ctypes.c_void_p
        s.SDL_CreateRenderer.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32]
        s.SDL_CreateTexture.restype = ctypes.c_void_p
        s.SDL_CreateTexture.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        s.SDL_UpdateTexture.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        s.SDL_RenderCopyEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_double, ctypes.c_void_p, ctypes.c_int]
        s.SDL_RenderSetLogicalSize.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        for fn in ("SDL_RenderClear", "SDL_RenderPresent"):
            getattr(s, fn).argtypes = [ctypes.c_void_p]
        s.SDL_DestroyTexture.argtypes = s.SDL_DestroyRenderer.argtypes = s.SDL_DestroyWindow.argtypes = [ctypes.c_void_p]
        s.SDL_ShowCursor(0)
        if s.SDL_Init(SDL_INIT_VIDEO) != 0:
            raise RuntimeError("SDL_Init: " + s.SDL_GetError().decode())
        mode = _DisplayMode()
        dw, dh = (w, h)
        if s.SDL_GetCurrentDisplayMode(0, ctypes.byref(mode)) == 0 and mode.w > 0:
            dw, dh = mode.w, mode.h
        # Portrait panels (some clones): draw rotated so the menu reads correctly.
        env = os.environ.get("SB_UI_ROTATE", "auto")
        self.rotate = (90 if dh > dw else 0) if env == "auto" else int(env)
        flags = 0 if windowed else SDL_WINDOW_FULLSCREEN_DESKTOP
        ww, wh = (w, h) if windowed else (dw, dh)
        self.win = s.SDL_CreateWindow(b"ScreenBridge", SDL_WINDOWPOS_UNDEFINED, SDL_WINDOWPOS_UNDEFINED, ww, wh, flags)
        if not self.win:
            raise RuntimeError("SDL_CreateWindow: " + s.SDL_GetError().decode())
        self.ren = s.SDL_CreateRenderer(self.win, -1, 0)
        if not self.ren:
            raise RuntimeError("SDL_CreateRenderer: " + s.SDL_GetError().decode())
        lw, lh = (h, w) if self.rotate in (90, 270) else (w, h)
        s.SDL_RenderSetLogicalSize(self.ren, lw, lh)
        self.tex = s.SDL_CreateTexture(self.ren, SDL_PIXELFORMAT_ARGB8888, SDL_TEXTUREACCESS_STREAMING, w, h)
        self.w, self.h = w, h
        self.event = ctypes.create_string_buffer(64)
        if self.rotate in (90, 270):
            self.dst = (ctypes.c_int * 4)((h - w) // 2, (w - h) // 2, w, h)
        else:
            self.dst = None

    def show(self, canvas) -> None:
        s = self.sdl
        buf = (ctypes.c_char * len(canvas.buf)).from_buffer(canvas.buf)
        s.SDL_UpdateTexture(self.tex, None, buf, canvas.pitch)
        s.SDL_RenderClear(self.ren)
        s.SDL_RenderCopyEx(self.ren, self.tex, None, self.dst, float(self.rotate), None, 0)
        s.SDL_RenderPresent(self.ren)

    def show_frame(self, buf, w: int, h: int) -> None:
        """A BGRA picture of any size (the friend's game), stretched to the screen."""
        s = self.sdl
        if getattr(self, "ftex_size", None) != (w, h):
            if getattr(self, "ftex", None):
                s.SDL_DestroyTexture(self.ftex)
            self.ftex = s.SDL_CreateTexture(self.ren, SDL_PIXELFORMAT_ARGB8888, SDL_TEXTUREACCESS_STREAMING, w, h)
            self.ftex_size = (w, h)
        if not self.ftex:
            return
        arr = (ctypes.c_char * len(buf)).from_buffer(buf)
        s.SDL_UpdateTexture(self.ftex, None, arr, w * 4)
        s.SDL_RenderClear(self.ren)
        s.SDL_RenderCopyEx(self.ren, self.ftex, None, self.dst, float(self.rotate), None, 0)
        s.SDL_RenderPresent(self.ren)

    def poll(self) -> list[str]:
        out = []
        while self.sdl.SDL_PollEvent(self.event):
            etype = int.from_bytes(self.event.raw[0:4], "little")
            if etype == SDL_QUIT:
                out.append("quit")
            elif etype == SDL_KEYDOWN:
                sym = int.from_bytes(self.event.raw[20:24], "little")
                if sym in KEYS:
                    out.append(KEYS[sym])
        return out

    def joysticks(self) -> list:
        """[(SDL index, GUID string)] of the pads SDL sees, in its order: what
        ArchR's launcher passes to runemu.sh as -pNindex/-pNguid."""
        s, out = self.sdl, []
        try:
            if s.SDL_InitSubSystem(SDL_INIT_JOYSTICK) != 0:
                return out
            s.SDL_JoystickGetDeviceGUID.restype = _GUID
            s.SDL_JoystickGetDeviceGUID.argtypes = [ctypes.c_int]
            s.SDL_JoystickGetGUIDString.argtypes = [_GUID, ctypes.c_char_p, ctypes.c_int]
            # The virtual pad is created while this menu waits. Ask SDL to look again
            # before the game is told which controllers exist.
            try:
                s.SDL_JoystickUpdate()
            except AttributeError:
                pass
            for i in range(max(0, s.SDL_NumJoysticks())):
                buf = ctypes.create_string_buffer(33)
                s.SDL_JoystickGetGUIDString(s.SDL_JoystickGetDeviceGUID(i), buf, 33)
                out.append((i, buf.value.decode()))
            s.SDL_QuitSubSystem(SDL_INIT_JOYSTICK)
        except (AttributeError, OSError, ValueError):
            pass
        return out

    def close(self) -> None:
        s = self.sdl
        if getattr(self, "ftex", None):
            s.SDL_DestroyTexture(self.ftex)
        s.SDL_DestroyTexture(self.tex)
        s.SDL_DestroyRenderer(self.ren)
        s.SDL_DestroyWindow(self.win)
        s.SDL_Quit()
