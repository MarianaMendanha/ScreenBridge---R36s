"""The menu's sounds, all of ScreenBridge's own: synthesized here at start, no files.

Menu blips: move (cursor), page (tabs), select (open), toggle (a value changes),
back (leave). Alerts: friend (a friend request arrived, or yours was accepted)
and call (a friend calls to play).

They play through SDL2_mixer when the system has it (most handheld firmwares do:
low latency, a blip cuts the previous one). Without it, through `aplay` or
`paplay` if one is there. With neither, or a busy device, the menu stays silent.
Nothing here depends on one firmware.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import io
import math
import os
import shutil
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

RATE = 22050

# (Hz, start s, length s, decay): decay is how fast a note fades (bigger = shorter, drier).
SOUNDS = {
    # menu blips: short and soft
    "move":   [(1318.5, 0.0, 0.05, 9.0)],                                        # E6 tick
    "page":   [(987.77, 0.0, 0.05, 8.0), (1318.5, 0.04, 0.06, 8.0)],             # B5 E6
    "select": [(783.99, 0.0, 0.06, 7.0), (1174.7, 0.045, 0.09, 6.0)],            # G5 D6, up
    "toggle": [(1174.7, 0.0, 0.05, 8.0), (1567.98, 0.035, 0.07, 7.0)],           # D6 G6, bright
    "back":   [(1046.5, 0.0, 0.05, 8.0), (698.46, 0.04, 0.08, 6.0)],             # C6 F5, down
    # alerts: bells
    "friend": [(659.25, 0.0, 0.32, 5.0), (987.77, 0.11, 0.5, 5.0)],              # E5 B5 "plim-plom"
    "call":   [(523.25, 0.0, 0.18, 5.0), (659.25, 0.09, 0.18, 5.0), (783.99, 0.18, 0.18, 5.0),
               (1046.5, 0.27, 0.42, 5.0),
               (523.25, 0.62, 0.18, 5.0), (659.25, 0.71, 0.18, 5.0), (783.99, 0.80, 0.18, 5.0),
               (1046.5, 0.89, 0.5, 5.0)],                                         # C E G C, twice
}
VOLUME = {"friend": 0.32, "call": 0.32}   # the blips: 0.2
_NAV = {"move", "page"}                   # a new one cuts the previous, like a launcher
_ALERTS = {"friend", "call"}              # a channel of their own: a blip never cuts them
_ALERT_CHANNEL = 2
_MIX_INIT_OGG = 0x10
_AUDIO_S16LSB = 0x8010
_MAX_VOLUME = 128


def wav(name: str) -> bytes:
    """One sound as WAV bytes (mono, 16 bit): sine plus a little octave, quick attack,
    exponential fade."""
    notes = SOUNDS[name]
    volume = VOLUME.get(name, 0.2)
    end = max(s + d for _f, s, d, _k in notes)
    n = int(RATE * (end + 0.02))
    buf = [0.0] * n
    for f, s, d, k in notes:
        i0, m = int(s * RATE), int(d * RATE)
        for i in range(m):
            t = i / RATE
            env = min(1.0, t / 0.004) * math.exp(-k * t / d)
            if i0 + i < n:
                buf[i0 + i] += (math.sin(2 * math.pi * f * t) + 0.25 * math.sin(4 * math.pi * f * t)) * env
    peak = max(1e-6, max(abs(x) for x in buf))
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(struct.pack("<h", int(32767 * volume * x / peak)) for x in buf))
    return out.getvalue()


class _Mixer:
    """SDL2_mixer: every sound loaded once from memory."""

    def __init__(self) -> None:
        self.mix = None
        self.chunks: dict[str, int] = {}
        self.keep: list = []   # the WAV bytes, which SDL reads in place

    def open(self) -> bool:
        mix_name = ctypes.util.find_library("SDL2_mixer") or "libSDL2_mixer-2.0.so.0"
        sdl_name = ctypes.util.find_library("SDL2") or "libSDL2-2.0.so.0"
        try:
            mix = ctypes.CDLL(mix_name)
            sdl = ctypes.CDLL(sdl_name)
        except OSError:
            return False
        mix.Mix_OpenAudio.argtypes = [ctypes.c_int, ctypes.c_uint16, ctypes.c_int, ctypes.c_int]
        mix.Mix_OpenAudio.restype = ctypes.c_int
        mix.Mix_AllocateChannels.argtypes = [ctypes.c_int]
        mix.Mix_Volume.argtypes = [ctypes.c_int, ctypes.c_int]
        mix.Mix_HaltChannel.argtypes = [ctypes.c_int]
        mix.Mix_PlayChannel.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
        mix.Mix_PlayChannel.restype = ctypes.c_int
        mix.Mix_LoadWAV_RW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        mix.Mix_LoadWAV_RW.restype = ctypes.c_void_p
        sdl.SDL_RWFromConstMem.argtypes = [ctypes.c_void_p, ctypes.c_int]
        sdl.SDL_RWFromConstMem.restype = ctypes.c_void_p
        sdl.SDL_InitSubSystem.argtypes = [ctypes.c_uint32]
        sdl.SDL_InitSubSystem(0x00000010)  # AUDIO
        if mix.Mix_OpenAudio(44100, _AUDIO_S16LSB, 2, 1024) != 0:
            return False
        mix.Mix_AllocateChannels(3)
        mix.Mix_Volume(-1, _MAX_VOLUME * 60 // 100)   # a handheld launcher's usual 60%
        for name in SOUNDS:
            data = ctypes.create_string_buffer(wav(name))
            self.keep.append(data)
            rw = sdl.SDL_RWFromConstMem(ctypes.addressof(data), len(data.raw))
            chunk = mix.Mix_LoadWAV_RW(rw, 1) if rw else None
            if chunk:
                self.chunks[name] = chunk
        self.mix = mix
        return bool(self.chunks)

    def play(self, name: str) -> None:
        chunk = self.chunks.get(name)
        if not chunk:
            return
        channel = _ALERT_CHANNEL if name in _ALERTS else 0 if name in _NAV else 1
        self.mix.Mix_HaltChannel(channel)
        self.mix.Mix_PlayChannel(channel, ctypes.c_void_p(chunk), 0)


class _Command:
    """aplay / paplay: one short process per sound, from WAV files written once."""

    def __init__(self, tool: str) -> None:
        self.tool = tool
        self.dir = Path(tempfile.gettempdir()) / "screenbridge-sounds"
        self.last: dict[int, subprocess.Popen] = {}

    def open(self) -> bool:
        self.dir.mkdir(exist_ok=True)
        for name in SOUNDS:
            (self.dir / f"{name}.wav").write_bytes(wav(name))
        return True

    def play(self, name: str) -> None:
        channel = _ALERT_CHANNEL if name in _ALERTS else 0
        old = self.last.get(channel)
        if old and old.poll() is None and channel == 0:
            old.kill()   # a blip cuts the previous blip
        args = [self.tool, "-q", str(self.dir / f"{name}.wav")] if self.tool == "aplay" else \
            [self.tool, str(self.dir / f"{name}.wav")]
        self.last[channel] = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class _Player:
    def __init__(self) -> None:
        self._out = None
        self._failed = False
        self._opening = False

    def _open(self) -> bool:
        if os.environ.get("SB_MUTE"):
            return False
        out = _Mixer()
        if out.open():
            self._out = out
            return True
        for tool in ("aplay", "paplay"):
            if shutil.which(tool):
                out = _Command(tool)
                if out.open():
                    self._out = out
                    return True
        return False

    def warm(self) -> None:
        """Make the sounds in the background (a fraction of a second on a handheld), so the
        first press does not wait for them."""
        if self._out is not None or self._failed or self._opening:
            return
        self._opening = True

        def work():
            try:
                if not self._open():
                    self._failed = True
            except Exception:  # noqa: BLE001
                self._failed = True
            self._opening = False
        import threading
        threading.Thread(target=work, daemon=True).start()

    def play(self, name: str) -> None:
        if name not in SOUNDS or self._failed:
            return
        if self._out is None:
            self.warm()   # this one is skipped; the next ones play
            return
        try:
            self._out.play(name)
        except Exception:  # noqa: BLE001 - sound is never worth a crash
            self._failed = True


_player = _Player()


def play(name: str) -> None:
    _player.play(name)


def warm() -> None:
    _player.warm()
