#!/usr/bin/env python3
"""SPOTX promo 2026-12 track: original 128 BPM house, F minor, synthesized from scratch."""

import sys

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt

SR = 44100
BPM = 128
BEAT = 60 / BPM
STEP = BEAT / 4
BARS = 17
TAIL = 2.4
N = int((BARS * 4 * BEAT + TAIL) * SR)
rng = np.random.default_rng(11)


def buf():
    return np.zeros(N)


def at(t):
    return round(t * SR)


def lp(x, f, o=2):
    return sosfilt(butter(o, f, "low", fs=SR, output="sos"), x)


def hp(x, f, o=2):
    return sosfilt(butter(o, f, "high", fs=SR, output="sos"), x)


def bp(x, lo, hi, o=2):
    return sosfilt(butter(o, [lo, hi], "band", fs=SR, output="sos"), x)


def add(dst, src, t, g=1.0):
    i = at(t)
    j = min(N, i + len(src))
    if i < N:
        dst[i:j] += src[: j - i] * g


def note(n):
    return 440 * 2 ** ((n - 69) / 12)


# ---------- instruments ----------
def kick():
    d = 0.42
    t = np.arange(int(d * SR)) / SR
    f = 46 + 110 * np.exp(-t * 32)
    ph = 2 * np.pi * np.cumsum(f) / SR
    body = np.sin(ph) * np.exp(-t * 7.5)
    click = hp(rng.standard_normal(len(t)), 3000) * np.exp(-t * 300) * 0.35
    return np.tanh((body + click) * 1.6)


def clap():
    d = 0.35
    t = np.arange(int(d * SR)) / SR
    n = rng.standard_normal(len(t))
    env = np.zeros_like(t)
    for o in (0, 0.011, 0.022):
        m = t >= o
        env[m] += np.exp(-(t[m] - o) * (60 if o < 0.02 else 14))
    return bp(n, 900, 3200) * env * 0.9


def hat(open_=False):
    d = 0.28 if open_ else 0.06
    t = np.arange(int(d * SR)) / SR
    metal = sum(np.sign(np.sin(2 * np.pi * f * t)) for f in (3140, 4440, 5380, 6800, 8120))
    x = hp(rng.standard_normal(len(t)) * 0.6 + metal * 0.12, 7000)
    return x * np.exp(-t * (9 if open_ else 70))


def shaker():
    d = 0.07
    t = np.arange(int(d * SR)) / SR
    return bp(rng.standard_normal(len(t)), 5000, 11000) * np.sin(np.pi * t / d) ** 2 * 0.5


def rim():
    d = 0.08
    t = np.arange(int(d * SR)) / SR
    return (np.sin(2 * np.pi * 1700 * t) + 0.5 * np.sin(2 * np.pi * 820 * t)) * np.exp(-t * 60) * 0.5


def bass(n, dur):
    t = np.arange(int(dur * SR)) / SR
    f = note(n)
    saw = 2 * ((f * t) % 1) - 1
    sq = np.sign(np.sin(2 * np.pi * f * t))
    sub = np.sin(2 * np.pi * f * t)
    x = 0.55 * saw + 0.25 * sq
    # filter envelope (funky "wow") via crossfading two filtered versions
    env = np.exp(-t * 18)
    x = lp(x, 260) * (1 - env) + lp(x, 1400) * env
    x = np.tanh(2.2 * x) * 0.6 + sub * 0.55
    amp = np.minimum(1, t / 0.003) * np.minimum(1, (dur - t) / 0.01)
    return x * amp


def stab(notes, dur=0.22):
    t = np.arange(int(dur * SR)) / SR
    x = sum(sum(2 * ((note(n) * (1 + dt) * t) % 1) - 1 for dt in (-0.006, 0, 0.006)) for n in notes)
    x = lp(x / (3 * len(notes)), 2600) * np.exp(-t * 11)
    return x


def pluck(n, dur=0.28):
    t = np.arange(int(dur * SR)) / SR
    f = note(n)
    x = sum(2 * ((f * (1 + dt) * t) % 1) - 1 for dt in (-0.004, 0.004)) / 2 + 0.4 * np.sign(
        np.sin(2 * np.pi * 2 * f * t)
    )
    env = np.exp(-t * 14)
    return lp(x, 3200) * env * np.minimum(1, t / 0.002)


# ---------- arrangement ----------
drums, bassb, music, lead, fx = buf(), buf(), buf(), buf(), buf()
K, C, H, OH = kick(), clap(), hat(), hat(True)
SH, RIM = shaker(), rim()
DROP = 2
FILLS = (8,)
END = BARS - 1
kick_times = []
for bar in range(BARS):
    b0 = bar * 4 * BEAT
    full = DROP <= bar < END
    for s in range(16):
        t = b0 + s * STEP
        if full and s % 4 == 0 and not (bar in FILLS and s >= 8):
            add(drums, K, t, 1.0)
            kick_times.append(t)
        if full and s in (4, 12):
            add(drums, C, t, 0.6)
        if bar < END and s % 4 == 2:
            add(drums, OH, t, 0.24 if full else 0.12)
        if bar < END and s % 2 == 1:
            add(drums, H, t, 0.1 + 0.05 * (s % 4 == 3))
        if full:
            add(drums, SH, t + 0.005 * (s % 2), 0.09 + 0.08 * (s % 4 == 2))
        if full and s in (3, 10, 14) and bar % 2:
            add(drums, RIM, t, 0.3)

# progression Fm - Db - Ab - Eb, one chord per bar
ROOT = [29, 25, 32, 27]  # F1 Db1 Ab1 Eb1 (bass)
CH = [[53, 56, 60, 63], [49, 53, 56, 60], [56, 60, 63, 67], [51, 55, 58, 63]]
BLP = [(0, 0, 2), (3, 0, 1), (6, 12, 1), (8, 0, 2), (10, 0, 1), (11, 12, 1), (14, 7, 2)]
for bar in range(DROP, END):
    r = ROOT[bar % 4]
    for s, o, L in BLP:
        if bar in FILLS and s >= 8:
            continue
        add(bassb, bass(r + o, L * STEP * 0.9), bar * 4 * BEAT + s * STEP, 0.9)
for bar in range(BARS):
    ch = CH[bar % 4] if bar < END else CH[0]
    hits = (2, 6, 10, 14) if DROP <= bar < END else (0,)
    for s in hits:
        x = stab(ch, 0.26 if bar >= DROP else 1.7)
        t = bar * 4 * BEAT + s * STEP
        for k, g in enumerate((0.5, 0.25, 0.12)):
            add(music, x if k == 0 else lp(x, 1800 - 400 * k), t + k * 3 * STEP, g * (0.55 if bar < DROP else 1))
# lead hook: chord-tone arpeggio, call and answer
HOOK = [(0, 2), (2, 1), (3, 3), (6, 2), (8, 3), (10, 2), (11, 1), (14, 0)]
for bar in range(3, END):
    if bar in FILLS:
        continue
    ch = CH[bar % 4]
    for s, i in HOOK:
        n = ch[i] + 12 + (12 if bar >= 9 and s in (3, 8) else 0)
        x = pluck(n)
        t = bar * 4 * BEAT + s * STEP
        add(lead, x, t, 0.32)
        add(lead, lp(x, 1500), t + 3 * STEP, 0.12)

rl = DROP * 4 * BEAT
t = np.arange(int(rl * SR)) / SR
noise = rng.standard_normal(len(t))
rise = np.zeros_like(t)
for k in range(8):
    seg = slice(k * len(t) // 8, (k + 1) * len(t) // 8)
    fc = 700 * 2 ** (k * 0.55)
    rise[seg] = bp(noise, fc, min(fc * 2.2, 18000))[seg]
add(fx, rise * (t / rl) ** 2 * 0.35, 0)
roll = [0, 2, 4, 6] + list(range(8, 16)) + [14.5, 15, 15.5]
for i, st_ in enumerate(roll):
    add(fx, C, (DROP - 1) * 4 * BEAT + st_ * STEP, 0.07 + i * 0.024)
imp_t = np.arange(int(1.5 * SR)) / SR
impact = (
    lp(rng.standard_normal(len(imp_t)), 3000) * np.exp(-imp_t * 3) * 0.4
    + np.sin(2 * np.pi * 45 * imp_t) * np.exp(-imp_t * 4) * 0.6
)
add(fx, impact, rl)
add(fx, impact, END * 4 * BEAT, 0.9)
add(fx, stab(CH[0], 2.2) * 1.2, END * 4 * BEAT)
add(fx, pluck(CH[0][3] + 24, 1.2), END * 4 * BEAT, 0.35)
ft = np.arange(int(2 * BEAT * SR)) / SR
for FILL in FILLS:
    add(fx, hp(rng.standard_normal(len(ft)), 2000) * (ft / ft[-1]) ** 2 * 0.28, FILL * 4 * BEAT + 2 * BEAT)
    add(fx, impact, (FILL + 1) * 4 * BEAT, 0.7)
# whoosh into every scene change
SCENES = (5, 7, 9, 11, 13, 14, 15)
wt = np.arange(int(BEAT * SR)) / SR
for b in SCENES:
    add(fx, bp(rng.standard_normal(len(wt)), 1500, 9000) * (wt / wt[-1]) ** 3 * 0.12, b * 4 * BEAT - BEAT)

sc = np.ones(N)
for kt in kick_times:
    i = at(kt)
    L = int(BEAT * SR)
    e = 1 - 0.75 * np.exp(-np.arange(L) / SR * 11)
    j = min(N, i + L)
    sc[i:j] = np.minimum(sc[i:j], e[: j - i])


def reverb(x, secs=1.6, seed=0):
    r = np.random.default_rng(seed)
    L = int(secs * SR)
    ir = r.standard_normal(L) * np.exp(-np.arange(L) / SR * 4.5)
    ir = lp(ir, 5000)
    from scipy.signal import fftconvolve

    return fftconvolve(x, ir)[:N] * 0.03


mus = (music + lead) * sc
Lc = drums + bassb * sc * 0.9 + mus + fx + reverb(mus + fx * 0.5, seed=1) + reverb(drums * 0.3, 0.8, 5)
Rc = (
    drums
    + bassb * sc * 0.9
    + np.roll(music * sc, int(0.012 * SR))
    + np.roll(lead * sc, int(0.007 * SR))
    + fx
    + reverb(mus + fx * 0.5, seed=2)
    + reverb(drums * 0.3, 0.8, 6)
)
st = np.stack([Lc, Rc], 1)
st = hp(st.T, 28).T
st = np.tanh(st * 0.95)
st /= np.max(np.abs(st)) / 0.93
fade = np.ones(N)
fl = int(0.8 * SR)
fade[-fl:] = np.linspace(1, 0, fl)
st *= fade[:, None]
wavfile.write(sys.argv[1], SR, (st * 32767).astype(np.int16))
