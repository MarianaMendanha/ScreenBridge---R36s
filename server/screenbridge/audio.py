"""Console sound on the viewing device.

Where the sound plays is a setting ("audio"):
  console : only the console speaker (default; nothing is captured)
  device  : only the viewer; the console speaker is muted while someone listens
  both    : the viewer and the console speaker

The sound is taken from PipeWire's monitor of the console's output (what the
speaker would play). The monitor is taken before the sink's volume and mute,
so muting the console speaker does not silence the stream (checked on the
R36S with Arch-R 3.1.2). parecord delivers 48 kHz stereo in 20 ms blocks;
each block goes out as Opus (libopus, ~64 kbit/s, a few % of one core) to
viewers whose browser decodes Opus (WebCodecs), or as raw 16-bit PCM
(1.5 Mbit/s) to the others.

The picture never waits for the sound: the two are independent, so the sound
adds no delay to the picture. The sound itself lags by its capture block,
the network and the browser's small playback buffer (~60-100 ms in all).

Muting is undone when the last listener leaves, on shutdown, and at the next
start if the process died with the speaker muted (a marker file says so).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
import shutil
import struct
import subprocess
import threading
import time

log = logging.getLogger("screenbridge.audio")

RATE, CHANNELS, BLOCK = 48000, 2, 960          # 20 ms blocks
BLOCK_BYTES = BLOCK * CHANNELS * 2
MODES = ("console", "device", "both")
CODEC_OPUS, CODEC_PCM = 1, 2
OPUS_APPLICATION_RESTRICTED_LOWDELAY = 2051
OPUS_SET_BITRATE = 4002
OPUS_SET_COMPLEXITY = 4010   # 3: ~1.1 ms per 20 ms block on the RK3326 (10 costs twice that)
RUNTIME_DIRS = ("/run/0-runtime-dir", "/run/user/0")


def pulse_env() -> dict:
    env = dict(os.environ)
    if not os.path.isdir(env.get("XDG_RUNTIME_DIR", "") + "/pulse"):
        for d in RUNTIME_DIRS:
            if os.path.isdir(d + "/pulse"):
                env["XDG_RUNTIME_DIR"] = d
                break
    return env


class OpusEncoder:
    def __init__(self, bitrate: int = 64000):
        path = ctypes.util.find_library("opus") or "libopus.so.0"
        self.lib = lib = ctypes.CDLL(path)
        lib.opus_encoder_create.restype = ctypes.c_void_p
        lib.opus_encoder_create.argtypes = [ctypes.c_int32, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
        lib.opus_encode.restype = ctypes.c_int32
        lib.opus_encode.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int32]
        lib.opus_encoder_destroy.argtypes = [ctypes.c_void_p]
        err = ctypes.c_int()
        self.enc = lib.opus_encoder_create(RATE, CHANNELS, OPUS_APPLICATION_RESTRICTED_LOWDELAY, ctypes.byref(err))
        if not self.enc or err.value != 0:
            raise RuntimeError(f"opus_encoder_create failed ({err.value})")
        lib.opus_encoder_ctl(ctypes.c_void_p(self.enc), ctypes.c_int(OPUS_SET_BITRATE), ctypes.c_int32(bitrate))
        lib.opus_encoder_ctl(ctypes.c_void_p(self.enc), ctypes.c_int(OPUS_SET_COMPLEXITY), ctypes.c_int32(3))
        self.out = ctypes.create_string_buffer(1500)

    def encode(self, pcm: bytes) -> bytes:
        n = self.lib.opus_encode(self.enc, pcm, BLOCK, self.out, len(self.out))
        if n < 0:
            raise RuntimeError(f"opus_encode failed ({n})")
        return self.out.raw[:n]

    def close(self):
        if self.enc:
            self.lib.opus_encoder_destroy(self.enc)
            self.enc = None


class Speaker:
    """Mute/unmute the console speaker (PipeWire default sink), restoring what was there."""

    def __init__(self, marker: str):
        self.marker = marker
        self.muted_by_us = False

    def _pactl(self, *args) -> str:
        try:
            r = subprocess.run(["pactl", *args], env=pulse_env(), capture_output=True, text=True, timeout=3)
            return r.stdout
        except (OSError, subprocess.SubprocessError):
            return ""

    def repair(self):
        """A previous run died with the speaker muted: unmute it."""
        if os.path.exists(self.marker):
            self._pactl("set-sink-mute", "@DEFAULT_SINK@", "0")
            os.unlink(self.marker)
            log.warning("console speaker was left muted by a previous run: unmuted")

    def mute(self):
        if self.muted_by_us:
            return
        if "yes" in self._pactl("get-sink-mute", "@DEFAULT_SINK@"):
            return  # already muted by the user: leave it, and leave it muted later
        open(self.marker, "w").close()
        self._pactl("set-sink-mute", "@DEFAULT_SINK@", "1")
        self.muted_by_us = True
        log.info("console speaker muted (sound goes to the viewer)")

    def restore(self):
        if not self.muted_by_us:
            return
        self._pactl("set-sink-mute", "@DEFAULT_SINK@", "0")
        self.muted_by_us = False
        try:
            os.unlink(self.marker)
        except OSError:
            pass
        log.info("console speaker unmuted")


def pack_audio(seq: int, codec: int, payload: bytes) -> bytes:
    from .streaming.protocol import KIND_AUDIO, pack_frame_header
    # header reused: width = channels, height = samples per channel in the block
    return pack_frame_header(seq, time.monotonic() * 1000.0, 0.0, 0.0, CHANNELS, BLOCK, codec, KIND_AUDIO) + payload


class AudioPump(threading.Thread):
    """Captures while wanted; send(codec, packet) is called from this thread."""

    def __init__(self, send, marker: str):
        super().__init__(name="audio-pump", daemon=True)
        self.send = send
        self.speaker = Speaker(marker)
        self.mode = "console"
        self.codecs: set = set()     # codecs wanted by listening viewers
        self.wake = threading.Event()
        self.stop_flag = False
        self.proc = None
        self.opus = None
        self.error = None
        self.opus_failed = False
        self.seq = 0
        self.available = shutil.which("parecord") is not None
        self.speaker.repair()

    def configure(self, mode: str, codecs: set):
        self.mode = mode if mode in MODES else "console"
        self.codecs = set(codecs)
        if self.opus_failed and CODEC_OPUS in self.codecs:
            self.codecs = (self.codecs - {CODEC_OPUS}) | {CODEC_PCM}
        if self.wanted:
            self.wake.set()
        self._speaker()

    @property
    def wanted(self) -> bool:
        return self.available and self.mode != "console" and bool(self.codecs)

    def _speaker(self):
        if self.wanted and self.mode == "device" and self.proc is not None:
            self.speaker.mute()
        else:
            self.speaker.restore()

    def _open(self):
        cmd = ["parecord", "-d", "@DEFAULT_SINK@.monitor", "--raw", "--format=s16le", f"--rate={RATE}",
               f"--channels={CHANNELS}", "--latency-msec=20", "--process-time-msec=10"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=pulse_env())
        log.info("audio capture on (%s)", self.mode)
        self._speaker()

    def _close(self):
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None
            log.info("audio capture off")
        self.speaker.restore()

    def run(self):
        while not self.stop_flag:
            if not self.wanted:
                self._close()
                self.wake.wait(1.0)
                self.wake.clear()
                continue
            if self.proc is None:
                try:
                    self._open()
                except OSError as e:
                    self.error = str(e)
                    self.available = False
                    continue
            block = self.proc.stdout.read(BLOCK_BYTES)  # buffered: one call per whole block
            if len(block) < BLOCK_BYTES:
                log.warning("audio capture stopped; retrying")
                self._close()
                time.sleep(1.0)
                continue
            self.seq += 1
            codecs = self.codecs
            if CODEC_OPUS in codecs:
                try:
                    if self.opus is None:
                        self.opus = OpusEncoder()
                    self.send(CODEC_OPUS, pack_audio(self.seq, CODEC_OPUS, self.opus.encode(block)))
                except (OSError, RuntimeError) as e:
                    log.warning("Opus unavailable (%s): sending PCM", e)
                    self.opus_failed = True
                    codecs = self.codecs = (codecs - {CODEC_OPUS}) | {CODEC_PCM}
            if CODEC_PCM in codecs:
                self.send(CODEC_PCM, pack_audio(self.seq, CODEC_PCM, block))
        self._close()

    def stop(self):
        self.stop_flag = True
        self.wake.set()
        self._close()


def pcm_peak(block: bytes) -> int:
    s = struct.unpack(f"<{len(block) // 2}h", block)
    return max(map(abs, s)) if s else 0
