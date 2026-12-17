"""Menu blips, the same files as ArchR's default theme (Grafite).

The launcher ships them at
`/usr/share/archr-launcher/themes/default/sounds/` (`move`, `page`, `select`,
`toggle`, `back`). They are synthesized tones, GPL-2.0-or-later, so we play
the copies already on the console instead of redistributing them. No files,
no SDL_mixer, or a busy device: the menu stays silent.
"""

from __future__ import annotations

import ctypes
import ctypes.util
from pathlib import Path

_DIR_CANDIDATES = (
    Path("/usr/share/archr-launcher/themes/default/sounds"),
    Path("/usr/local/share/archr-launcher/themes/default/sounds"),
)
_NAMES = ("move", "page", "select", "toggle", "back")
_NAV = {"move", "page"}  # a new one cuts the previous, like the launcher
_MIX_INIT_OGG = 0x10
_AUDIO_S16LSB = 0x8010
_MAX_VOLUME = 128


class _Player:
    def __init__(self) -> None:
        self._ready = False
        self._failed = False
        self._chunks: dict[str, int] = {}
        self._mix = None

    def play(self, name: str) -> None:
        if name not in _NAMES or self._failed:
            return
        try:
            if not self._ready and not self._open():
                return
            chunk = self._chunks.get(name)
            if not chunk:
                return
            channel = 0 if name in _NAV else 1
            self._mix.Mix_HaltChannel(channel)
            self._mix.Mix_PlayChannel(channel, ctypes.c_void_p(chunk), 0)
        except Exception:
            self._failed = True

    def _open(self) -> bool:
        folder = next((p for p in _DIR_CANDIDATES if (p / "move.ogg").is_file()), None)
        if folder is None:
            self._failed = True
            return False
        mix_name = ctypes.util.find_library("SDL2_mixer") or "libSDL2_mixer-2.0.so.0"
        sdl_name = ctypes.util.find_library("SDL2") or "libSDL2-2.0.so.0"
        mix = ctypes.CDLL(mix_name)
        sdl = ctypes.CDLL(sdl_name)
        mix.Mix_Init.argtypes = [ctypes.c_int]
        mix.Mix_Init.restype = ctypes.c_int
        mix.Mix_OpenAudio.argtypes = [ctypes.c_int, ctypes.c_uint16, ctypes.c_int, ctypes.c_int]
        mix.Mix_OpenAudio.restype = ctypes.c_int
        mix.Mix_AllocateChannels.argtypes = [ctypes.c_int]
        mix.Mix_Volume.argtypes = [ctypes.c_int, ctypes.c_int]
        mix.Mix_HaltChannel.argtypes = [ctypes.c_int]
        mix.Mix_PlayChannel.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
        mix.Mix_PlayChannel.restype = ctypes.c_int
        mix.Mix_LoadWAV_RW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        mix.Mix_LoadWAV_RW.restype = ctypes.c_void_p
        sdl.SDL_RWFromFile.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        sdl.SDL_RWFromFile.restype = ctypes.c_void_p
        sdl.SDL_InitSubSystem.argtypes = [ctypes.c_uint32]
        sdl.SDL_InitSubSystem(0x00000010)  # AUDIO
        if (mix.Mix_Init(_MIX_INIT_OGG) & _MIX_INIT_OGG) == 0:
            self._failed = True
            return False
        if mix.Mix_OpenAudio(44100, _AUDIO_S16LSB, 2, 1024) != 0:
            self._failed = True
            return False
        mix.Mix_AllocateChannels(2)
        # Launcher default for theme sounds is 60% (Settings › Sound volume).
        mix.Mix_Volume(-1, _MAX_VOLUME * 60 // 100)
        for name in _NAMES:
            path = folder / f"{name}.ogg"
            if not path.is_file():
                continue
            rw = sdl.SDL_RWFromFile(str(path).encode(), b"rb")
            if not rw:
                continue
            chunk = mix.Mix_LoadWAV_RW(rw, 1)
            if chunk:
                self._chunks[name] = chunk
        self._mix = mix
        self._ready = bool(self._chunks)
        if not self._ready:
            self._failed = True
        return self._ready


_player = _Player()


def play(name: str) -> None:
    _player.play(name)
