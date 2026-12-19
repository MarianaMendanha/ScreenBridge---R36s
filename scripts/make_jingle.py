"""The opening jingle: a short chime that follows the logo animation, ScreenBridge's own.

    python3 scripts/make_jingle.py     # pure Python; writes server/screenbridge/console_ui/music/opening.wav

It is timed to the splash (console_ui/splash.py), second by second:

  0.00-0.40  the rounded square grows and fades in   -> a soft pad swells in (F major 9)
  0.30-0.60  the small console's outline is drawn     -> a low pluck and a quick soft rise
  0.55/0.65/0.75  the three dots appear one by one    -> three rising bell notes (C, E, G)
  0.80-1.00  the big screen fills                     -> the chord blooms, with a warm bass
  1.00-1.30  one diagonal shine crosses the square    -> a sparkle running up
  after      the logo pulses while the menu loads     -> the chord rings out and fades (~2.6 s)

Mono, 44100 Hz, 16 bit, peak at 0.35 of full scale: near the friend alerts, a launcher sound,
not a fanfare.
"""

from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path

RATE = 44100
LEN_S = 2.7
N = int(LEN_S * RATE)
OUT = Path(__file__).resolve().parent.parent / "server" / "screenbridge" / "console_ui" / "music" / "opening.wav"
buf = [0.0] * N
random.seed(36)


def hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def add(start: float, dur: float, voice) -> None:
    """Mix voice(t) in from start for dur seconds."""
    i0 = int(start * RATE)
    for i in range(int(dur * RATE)):
        j = i0 + i
        if j >= N:
            break
        buf[j] += voice(i / RATE)


def pad(midi: float, vel: float, start: float, attack: float, hold: float, release: float):
    """Soft, slightly detuned sine pair: swells in, holds, fades."""
    f = hz(midi)

    def v(t):
        env = min(1.0, t / attack) ** 2
        if t > hold:
            env *= math.exp(-(t - hold) / release)
        return vel * env * (math.sin(2 * math.pi * f * t) + 0.6 * math.sin(2 * math.pi * f * 1.004 * t + 1.3)
                            + 0.12 * math.sin(4 * math.pi * f * t))
    add(start, hold + release * 5, v)


def bell(midi: float, vel: float, start: float, decay: float = 2.6):
    """Glassy bell: a sine with an inharmonic partial that dies fast."""
    f = hz(midi)

    def v(t):
        env = min(1.0, t / 0.004) * math.exp(-t * decay)
        return vel * env * (math.sin(2 * math.pi * f * t) + 0.35 * math.sin(2 * math.pi * f * 2.76 * t) * math.exp(-t * 9)
                            + 0.15 * math.sin(2 * math.pi * f * 4.07 * t) * math.exp(-t * 16))
    add(start, min(LEN_S - start, 2.4), v)


def pluck(midi: float, vel: float, start: float):
    """Round, short pluck (like a soft marimba)."""
    f = hz(midi)

    def v(t):
        env = min(1.0, t / 0.003) * math.exp(-t * 7)
        return vel * env * (math.sin(2 * math.pi * f * t) + 0.25 * math.sin(2 * math.pi * f * 4 * t) * math.exp(-t * 30))
    add(start, 0.8, v)


def bass(midi: float, vel: float, start: float):
    f = hz(midi)

    def v(t):
        env = min(1.0, t / 0.015) * math.exp(-t * 1.3)
        return vel * env * (math.sin(2 * math.pi * f * t) + 0.2 * math.sin(4 * math.pi * f * t))
    add(start, LEN_S - start, v)


def shimmer(start: float, dur: float, vel: float):
    """A breath of high noise, filtered, for the shine."""
    state = [0.0, 0.0]

    def v(t):
        x = random.uniform(-1, 1)
        state[0] += 0.35 * (x - state[0])            # gentle low-pass
        hp = x - state[0]                            # keep the airy top
        shape = math.sin(math.pi * min(1.0, t / dur)) ** 2
        return vel * shape * hp
    add(start, dur, v)


# 0.00 the square grows: Fmaj9 pad swells (F3 C4 E4 G4 A4)
for m, v in ((53, 0.10), (60, 0.08), (64, 0.07), (67, 0.06), (69, 0.05)):
    pad(m, v, 0.0, 0.38, 1.0, 0.45)
# 0.30 the outline is drawn: a low pluck, then a quick soft rise
pluck(48, 0.14, 0.30)        # C3
for k, m in enumerate((60, 62, 65)):
    pluck(m, 0.08, 0.38 + k * 0.05)
# 0.55 / 0.65 / 0.75 the three dots: C E G, rising
for k, m in enumerate((72, 76, 79)):
    bell(m, 0.20, 0.57 + k * 0.10, decay=4.0)
# 0.85 the big screen fills: F major add9 blooms, bass F2
bass(41, 0.30, 0.84)
for m, v in ((65, 0.12), (69, 0.12), (72, 0.13), (79, 0.10), (84, 0.16)):
    bell(m, v, 0.85, decay=1.7)
pad(57, 0.07, 0.84, 0.10, 0.6, 0.5)   # A3 under it
# 1.00-1.30 the shine: a sparkle running up and a breath of air
for k, m in enumerate((88, 91, 93, 96)):
    bell(m, 0.07 - 0.01 * k, 1.02 + k * 0.06, decay=5.0)
shimmer(1.0, 0.32, 0.05)

# fade the very end, normalise to about half scale, write
fade = int(0.35 * RATE)
for i in range(fade):
    buf[N - fade + i] *= (1 - i / fade) ** 2
peak = max(abs(x) for x in buf) or 1.0
k = 0.35 / peak   # played at the menu's volume, like the blips (peak 0.2) and alerts (0.32)
OUT.parent.mkdir(parents=True, exist_ok=True)
with wave.open(str(OUT), "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(RATE)
    w.writeframes(b"".join(struct.pack("<h", int(32767 * k * x)) for x in buf))
print(f"{OUT}: {LEN_S:.1f} s, {OUT.stat().st_size // 1024} KB")
