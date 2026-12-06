#!/usr/bin/env python3
"""Generates iDrop's sound effects (sounds/*.wav) from scratch - no samples, nothing to license.

    python3 tools/make_sounds.py
"""
import math
import os
import struct
import wave

RATE = 22050
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sounds")


def bell(freq, start, length, volume, decay):
    """A soft bell-like note: sine + a little 2nd/3rd harmonic, quick attack, exponential fade."""
    def f(t):
        t -= start
        if t < 0 or t > length:
            return 0.0
        env = min(1.0, t / 0.006) * math.exp(-t * decay)
        w = 2 * math.pi * freq * t
        return volume * env * (math.sin(w) + 0.25 * math.sin(2 * w) + 0.08 * math.sin(3 * w)) / 1.33
    return f


def render(name, notes, total):
    n = int(RATE * total)
    frames = bytearray()
    for i in range(n):
        t = i / RATE
        v = sum(note(t) for note in notes)
        v *= min(1.0, (total - t) / 0.03)          # fade the last 30 ms: no click at the end
        frames += struct.pack("<h", int(max(-1.0, min(1.0, v)) * 32767))
    os.makedirs(OUT, exist_ok=True)
    with wave.open(os.path.join(OUT, name + ".wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(frames))


# Received: a warm rising two-note chime (E5 -> B5).
render("received", [bell(659.25, 0.00, 0.9, 0.38, 5.0), bell(987.77, 0.11, 0.9, 0.34, 4.5)], 0.95)
# Sent: brighter and quicker (C6 -> G6), so it's easy to tell apart.
render("sent", [bell(1046.5, 0.00, 0.4, 0.28, 9.0), bell(1568.0, 0.06, 0.5, 0.26, 8.0)], 0.55)
# Error: a low falling pair (A4 -> E4), gentle rather than harsh.
render("error", [bell(440.0, 0.00, 0.5, 0.40, 6.0), bell(329.63, 0.16, 0.6, 0.42, 5.0)], 0.8)
print("wrote", ", ".join(sorted(os.listdir(OUT))), "to", os.path.normpath(OUT))
