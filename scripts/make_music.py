"""The lobby's music: a calm lo-fi loop, ScreenBridge's own, written here as notes.

    python scripts/make_music.py      # needs numpy; writes server/screenbridge/console_ui/music/lobby.wav

8 bars at 74 BPM (about 26 s) that loop without a seam: electric piano chords
(Gm9 - C9 - Fmaj9 - Dm9), a round bass, a soft swung beat, a few bell notes on top
and a little vinyl noise, all through a gentle low-pass. 22050 Hz mono, 16 bit.
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

RATE = 22050
BPM = 74
BEAT = 60 / BPM
BARS = 8
LEN = int(round(BARS * 4 * BEAT * RATE))
OUT = Path(__file__).resolve().parent.parent / "server" / "screenbridge" / "console_ui" / "music" / "lobby.wav"
rng = np.random.default_rng(36)


def hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def add(buf, start_s: float, sig) -> None:
    """Mix sig in at start_s; what runs past the end wraps to the start (a seamless loop)."""
    i = int(round(start_s * RATE)) % LEN
    n = len(sig)
    first = min(n, LEN - i)
    buf[i:i + first] += sig[:first]
    rest = sig[first:]
    while len(rest):
        k = min(len(rest), LEN)
        buf[:k] += rest[:k]
        rest = rest[k:]


def t_of(dur: float):
    return np.arange(int(dur * RATE)) / RATE


def epiano(midi: float, dur: float, vel: float):
    """A soft electric piano: sine with a touch of 2nd and 3rd harmonic, bell-like attack, tremolo."""
    t = t_of(dur + 1.2)
    f = hz(midi) * (1 + 0.0015 * np.sin(2 * np.pi * 5.2 * t))   # a little warble, like tape
    ph = 2 * np.pi * np.cumsum(f) / RATE
    tone = np.sin(ph) + 0.22 * np.sin(2 * ph) * np.exp(-t * 6) + 0.08 * np.sin(3 * ph) * np.exp(-t * 9)
    env = np.minimum(1, t / 0.012) * np.exp(-t * 1.6)
    env *= np.where(t < dur, 1.0, np.exp(-(t - dur) * 7))       # key released
    trem = 1 - 0.12 * (0.5 + 0.5 * np.sin(2 * np.pi * 4.0 * t))
    return vel * tone * env * trem


def bell(midi: float, vel: float):
    t = t_of(2.2)
    f = hz(midi)
    tone = np.sin(2 * np.pi * f * t) + 0.3 * np.sin(2 * np.pi * f * 2.01 * t) * np.exp(-t * 4)
    return vel * tone * np.minimum(1, t / 0.006) * np.exp(-t * 2.4)


def bass(midi: float, dur: float, vel: float):
    t = t_of(dur + 0.25)
    f = hz(midi)
    tone = np.sin(2 * np.pi * f * t) + 0.18 * np.sin(4 * np.pi * f * t)
    env = np.minimum(1, t / 0.02) * np.exp(-t * 1.2) * np.where(t < dur, 1.0, np.exp(-(t - dur) * 18))
    return vel * tone * env


def kick(vel: float):
    t = t_of(0.45)
    f = 45 + 75 * np.exp(-t * 28)
    return vel * np.sin(2 * np.pi * np.cumsum(f) / RATE) * np.exp(-t * 9)


def lowpass(x, cutoff: float):
    """One-pole low-pass, run twice (gentler and darker)."""
    a = np.exp(-2 * np.pi * cutoff / RATE)
    for _ in range(2):
        y = np.empty_like(x)
        acc = 0.0
        for i in range(len(x)):   # small buffers only (drums); the mix uses the FFT version
            acc = (1 - a) * x[i] + a * acc
            y[i] = acc
        x = y
    return x


def snare(vel: float):
    t = t_of(0.3)
    noise = lowpass(rng.standard_normal(len(t)), 2600)
    body = np.sin(2 * np.pi * 190 * t) * np.exp(-t * 30)
    return vel * (0.8 * noise * np.exp(-t * 16) + 0.5 * body)


def hat(vel: float):
    t = t_of(0.06)
    n = rng.standard_normal(len(t))
    n = n - lowpass(n, 6000)            # keep the top
    return vel * n * np.exp(-t * 70)


def fft_lowpass(x, cutoff: float, width: float = 1500):
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / RATE)
    X *= 1 / (1 + (f / cutoff) ** 4)    # soft roll-off, no ringing
    return np.fft.irfft(X, len(x))


# Gm9 - C9 - Fmaj9 - Dm9, two bars each: voicings in the middle of the keyboard
CHORDS = [
    (43, [58, 62, 65, 69]),        # G  | Bb D F A
    (48, [58, 62, 64, 67]),        # C  | Bb D E G
    (41, [57, 60, 64, 67]),        # F  | A C E G
    (50, [57, 60, 64, 65]),        # D  | A C E F
]
# a few bell notes (F major pentatonic), (bar, beat, midi)
MELODY = [(0, 2.5, 74), (1, 0.0, 72), (1, 1.5, 69), (2, 3.0, 77), (3, 0.5, 76), (3, 2.0, 72),
          (4, 2.5, 81), (5, 0.0, 79), (5, 1.5, 77), (6, 3.0, 74), (7, 0.5, 72), (7, 2.5, 69)]


def main() -> None:
    keys = np.zeros(LEN)
    low = np.zeros(LEN)
    drums = np.zeros(LEN)
    top = np.zeros(LEN)
    swing = 0.17 * BEAT                       # the off-beat 8ths come late: the lazy feel
    for bar in range(BARS):
        root, notes = CHORDS[bar // 2]
        b0 = bar * 4 * BEAT
        # chords: a soft strum on 1, a lighter push on the "and" of 2, sometimes on 4
        for k, m in enumerate(notes):
            add(keys, b0 + k * 0.018, epiano(m, 1.6 * BEAT, 0.20))
            add(keys, b0 + 1.5 * BEAT + swing + k * 0.014, epiano(m, 1.2 * BEAT, 0.12))
            if bar % 2:
                add(keys, b0 + 3.5 * BEAT + swing + k * 0.012, epiano(m + (2 if k == 3 else 0), 0.4 * BEAT, 0.08))
        # bass: root on 1, fifth on the "and" of 2, root again on 4 (an octave up on odd bars)
        add(low, b0, bass(root, 1.3 * BEAT, 0.55))
        add(low, b0 + 1.5 * BEAT + swing, bass(root + 7, 0.8 * BEAT, 0.38))
        add(low, b0 + 3 * BEAT, bass(root + (12 if bar % 2 else 0), 0.8 * BEAT, 0.42))
        # beat: kick 1 and "and" of 3, snare 2 and 4, swung hats
        add(drums, b0, kick(0.75))
        add(drums, b0 + 2.5 * BEAT + swing, kick(0.55))
        add(drums, b0 + BEAT, snare(0.32))
        add(drums, b0 + 3 * BEAT, snare(0.32))
        for e in range(8):
            off = e * BEAT / 2 + (swing if e % 2 else 0)
            add(drums, b0 + off, hat(0.10 if e % 2 else 0.14))
    for bar, beat, m in MELODY:
        add(top, bar * 4 * BEAT + beat * BEAT + (swing if beat % 1 else 0), bell(m, 0.13))
    # vinyl: a quiet hiss and a few soft crackles
    vinyl = fft_lowpass(rng.standard_normal(LEN), 3000) * 0.010
    for i in rng.integers(0, LEN, 70):
        vinyl[i:i + 24] += rng.uniform(-0.06, 0.06) * np.exp(-np.arange(min(24, LEN - i)) / 4)
    mix = fft_lowpass(keys + 0.9 * low + 0.8 * top, 3200) + fft_lowpass(drums, 5000) + vinyl
    mix = np.tanh(mix * 1.2) / np.tanh(1.2)    # a little tape saturation
    mix *= 0.7 / np.max(np.abs(mix))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(OUT), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((mix * 32767).astype("<i2").tobytes())
    print(f"{OUT} ({LEN / RATE:.1f} s, {OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
