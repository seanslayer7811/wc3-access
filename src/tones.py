"""Short tones for the map cursor, made on the fly and played through Windows (winmm).

Each step plays one tone: its pitch is the row (the north edge two octaves above the south
edge), its pan the column (west left, east right), its sound the ground:
  low     a smooth tone: your main's level or lower
  high    a brighter tone: higher than your main
  blocked a dull thud: cliffs, deep water, ground no unit walks on
  unknown a very quiet tone: not explored yet
A second short sound follows when something is there: yours (a rising pair), an ally (one
note), enemies or creeps (a falling, buzzy pair), a gold mine (a high bell).
"""
import ctypes
import io
import math
import threading
import wave

import numpy as np

RATE = 22050
SND_ASYNC, SND_NODEFAULT, SND_MEMORY = 0x0001, 0x0002, 0x0004
_winmm = ctypes.windll.winmm
_winmm.PlaySoundW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
_playing = None              # the buffer being played: kept alive while Windows reads it
_lock = threading.Lock()
_cache = {}


def _env(n, attack=0.004, release=0.03):
    t = np.arange(n) / RATE
    e = np.minimum(1.0, t / attack) * np.minimum(1.0, (n / RATE - t) / release)
    return np.clip(e, 0.0, 1.0)


def _tone(freq, secs, kind):
    n = int(RATE * secs)
    t = np.arange(n) / RATE
    if kind == "high":
        w = np.sin(2 * np.pi * freq * t) + 0.45 * np.sin(4 * np.pi * freq * t) \
            + 0.25 * np.sin(6 * np.pi * freq * t)
        w /= 1.7
    elif kind == "blocked":
        rng = np.random.default_rng(7)
        w = 0.6 * np.sin(2 * np.pi * 90 * t) * np.exp(-t * 30) + 0.4 * rng.uniform(-1, 1, n) * np.exp(-t * 60)
        return w * _env(n, 0.002, 0.02)
    elif kind == "buzz":
        w = np.sign(np.sin(2 * np.pi * freq * t)) * 0.5
    elif kind == "bell":
        w = (np.sin(2 * np.pi * freq * t) + 0.5 * np.sin(2 * np.pi * freq * 2.76 * t)) * np.exp(-t * 18) / 1.5
    else:
        w = np.sin(2 * np.pi * freq * t)
    return w * _env(n)


CHIMES = {
    "yours": [(660, 0.05, "low"), (880, 0.06, "low")],
    "ally": [(740, 0.07, "low")],
    "enemy": [(520, 0.05, "buzz"), (390, 0.07, "buzz")],
    "resource": [(1760, 0.12, "bell")],
}


def _wav(row_frac, pan, ground, chime, volume):
    freq = 220.0 * 4 ** max(0.0, min(1.0, row_frac))     # two octaves, south to north
    gain = 0.08 if ground == "unknown" else 0.5
    parts = [_tone(freq, 0.07, "low" if ground == "unknown" else ground) * gain]
    if chime in CHIMES:
        parts.append(np.zeros(int(RATE * 0.02)))
        parts += [np.concatenate([_tone(f, s, k) * 0.35, np.zeros(int(RATE * 0.01))])
                  for f, s, k in CHIMES[chime]]
    mono = np.concatenate(parts) * (volume / 100.0)
    p = max(-1.0, min(1.0, pan))
    left, right = math.cos((p + 1) * math.pi / 4), math.sin((p + 1) * math.pi / 4)
    st = np.stack([mono * left, mono * right], axis=1)
    pcm = (np.clip(st, -1, 1) * 32000).astype("<i2").tobytes()
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    return out.getvalue()


def step(row_frac, pan, ground, chime=None, volume=60):
    """Plays a cursor step (any sound still playing stops). volume 0: silent."""
    global _playing
    if volume <= 0:
        return
    key = (round(row_frac, 3), round(pan, 3), ground, chime, volume)
    data = _cache.get(key)
    if data is None:
        data = _wav(row_frac, pan, ground, chime, volume)
        if len(_cache) > 4000:
            _cache.clear()
        _cache[key] = data
    with _lock:
        buf = ctypes.create_string_buffer(data, len(data))
        _winmm.PlaySoundW(ctypes.cast(buf, ctypes.c_void_p), None, SND_MEMORY | SND_ASYNC | SND_NODEFAULT)
        _playing = buf


def stop():
    with _lock:
        _winmm.PlaySoundW(None, None, 0)
