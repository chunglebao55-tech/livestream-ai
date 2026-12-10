"""Generate the built-in sound effects into assets/sfx (synthesized, no third-party audio).

    python tools/make_sfx.py
"""
from pathlib import Path

import numpy as np
import soundfile as sf

SR = 44100
OUT = Path(__file__).resolve().parent.parent / "assets" / "sfx"
rng = np.random.default_rng(7)


def t(sec):
    return np.arange(int(SR * sec)) / SR


def norm(x, peak=0.8):
    return (x / (np.abs(x).max() + 1e-9) * peak).astype(np.float32)


def fade(x, ms_in=5, ms_out=30):
    n_in, n_out = int(SR * ms_in / 1000), int(SR * ms_out / 1000)
    x[:n_in] *= np.linspace(0, 1, n_in)
    x[-n_out:] *= np.linspace(1, 0, n_out)
    return x


def bell(freq, sec, decay):
    tt = t(sec)
    partials = [(1, 1.0), (2.76, 0.45), (5.4, 0.25), (8.93, 0.12)]
    return sum(a * np.sin(2 * np.pi * freq * m * tt) * np.exp(-tt * decay * m ** 0.5) for m, a in partials)


def bandpass_noise(n, lo, hi):
    spec = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / SR)
    spec[(f < lo) | (f > hi)] = 0
    return np.fft.irfft(spec, n)


def ting():
    x = bell(1760, 1.2, 4)
    second = np.pad(bell(2637, 1.0, 5), (int(SR * 0.09), 0))
    x += 0.6 * np.pad(second, (0, max(0, len(x) - len(second))))[: len(x)]
    return fade(norm(x))


def pop():
    tt = t(0.12)
    freq = 900 * np.exp(-tt * 25) + 180
    x = np.sin(2 * np.pi * np.cumsum(freq) / SR) * np.exp(-tt * 30)
    return fade(norm(x, 0.7), 1, 10)


def applause(sec=3.0):
    n = int(SR * sec)
    x = np.zeros(n)
    clap_len = int(SR * 0.03)
    env = np.exp(-np.arange(clap_len) / (SR * 0.006))
    times = np.cumsum(rng.exponential(1 / 45, int(sec * 60)))
    for start in times[times < sec - 0.04]:
        i = int(start * SR)
        lo = rng.uniform(700, 1200)
        burst = bandpass_noise(clap_len, lo, lo * rng.uniform(2.5, 4)) * env * rng.uniform(0.4, 1.0)
        x[i:i + clap_len] += burst
    shape = np.minimum(1, np.linspace(0, 6, n)) * np.minimum(1, np.linspace(4, 0, n))
    return fade(norm(x * shape, 0.75), 20, 300)


def brass(freq, sec):
    tt = t(sec)
    tone = sum(np.sin(2 * np.pi * freq * k * tt) / k ** 1.2 for k in range(1, 9))
    env = np.minimum(1, tt / 0.03) * np.exp(-tt * 1.5)
    return tone * env


def fanfare():
    notes = [(523.25, 0.12), (659.25, 0.12), (783.99, 0.12), (1046.5, 0.7)]
    parts = [brass(f, d + 0.05)[: int(SR * d)] if i < 3 else brass(f, d) for i, (f, d) in enumerate(notes)]
    return fade(norm(np.concatenate(parts)), 5, 150)


def kaching():
    click = bandpass_noise(int(SR * 0.05), 2000, 8000) * np.exp(-t(0.05) * 80)
    ring = bell(2093, 1.0, 3.5) + 0.8 * bell(2637, 1.0, 3.5)
    x = np.concatenate([click, np.zeros(int(SR * 0.04)), ring])
    return fade(norm(x))


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, fn in {"ting": ting, "pop": pop, "applause": applause, "fanfare": fanfare, "kaching": kaching}.items():
        sf.write(OUT / f"{name}.wav", fn(), SR, subtype="PCM_16")
        print("wrote", name)
