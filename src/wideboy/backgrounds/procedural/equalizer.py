from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

# Song sections, eight bars each: gains for (kick, snare, hats, bass, lead, pad)
_SECTIONS = (
    (0.0, 0.0, 0.7, 0.8, 0.0, 0.5),  # intro: hats and bass
    (1.0, 0.8, 0.8, 0.9, 0.5, 0.3),  # verse
    (1.0, 1.0, 1.0, 1.0, 1.0, 0.6),  # chorus
    (0.0, 0.3, 0.4, 0.5, 0.7, 1.0),  # breakdown
)
_SCALE = (0, 2, 3, 5, 7, 8, 10)  # minor scale steps


class _EqualizerEffect(Effect):
    """A hi-fi spectrum analyser dancing to a song it makes up.

    Segmented LED bars rise from a floor, coloured from the palette by height,
    with peak-hold caps that hang and drop and faint unlit LEDs behind. A
    synthesised track drives them: kick, snare, hats, a bass line and a lead
    melody, moving through intro, verse, chorus and breakdown every eight
    bars, with a crash at each change. The bars reflect in the floor.
    """

    name = "equalizer"
    default_palette = "neon"
    tags = ("retro", "energetic")

    _BAR_PX = 16  # bar pitch in px
    _SEG_PX = 3  # segment pitch in px (2 lit + 1 gap)
    _FLOOR = 0.8  # floor (baseline) height as a fraction of h
    _BPM = 118.0
    _FALL = 1.5  # bar fall speed (levels per second)
    _PEAK_HOLD = 0.6
    _PEAK_FALL = 0.7

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._pal_key: tuple | None = None

    # ------------------------------------------------------------------ init

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._rng = np.random.RandomState(7)
        nb = max(4, w // self._BAR_PX)
        self._nb = nb
        pos = np.arange(w) * nb / w
        bar = np.floor(pos).astype(np.int32)
        gap = (pos - bar) > 0.74
        self._bar_x = np.where(gap, nb, bar).astype(np.int32)  # nb = "no bar"

        yb = max(1, min(h - 1, int(round(h * self._FLOOR))))
        self._yb = yb
        sp = self._SEG_PX
        self._nseg = max(1, yb // sp)
        ns = self._nseg
        seg = np.full(h, -1, dtype=np.int32)
        ref = np.zeros(h, dtype=bool)
        for y in range(h):
            if y < yb:
                k = yb - 1 - y
            elif y > yb:
                k = y - yb - 1
                ref[y] = True
            else:
                continue
            if k % sp != sp - 1 and k // sp < ns:
                seg[y] = k // sp
        self._seg_y = seg[:, None]
        self._ref_y = ref[:, None]

        self._level = np.zeros(nb + 1, dtype=np.float32)  # +1: the "no bar" slot stays 0
        self._peak = np.zeros(nb + 1, dtype=np.float32)
        self._hold = np.zeros(nb + 1, dtype=np.float32)
        self._band = np.arange(nb, dtype=np.float32) / max(1, nb - 1)  # 0 low .. 1 high
        self._time = 0.0
        self._bar_no = -1
        self._bass = np.zeros(4, dtype=np.int32)
        self._lead = np.zeros(8, dtype=np.int32)
        self._kick = 0.0
        self._last_t = None
        self._pal_key = None

    # ------------------------------------------------------------- the song

    def _new_bar(self, bar_no: int) -> None:
        rng = self._rng
        root = [0, 5, 3, 4][bar_no % 4]  # i - iv - III - v, roughly
        self._bass = np.array([root, root, root + rng.choice([0, 7]), root + 7]) % 12
        steps = rng.choice(len(_SCALE), 8)
        self._lead = np.array([_SCALE[s] + 12 * rng.randint(1, 3) for s in steps])

    def _spectrum(self) -> np.ndarray:
        """Target bar levels (nb,) from the synthesised track at the current time."""
        beats = self._time * self._BPM / 60.0
        bar_no = int(beats // 4)
        if bar_no != self._bar_no:
            self._bar_no = bar_no
            self._new_bar(bar_no)
        gk, gs, gh, gb, gl, gp = _SECTIONS[(bar_no // 8) % len(_SECTIONS)]
        beat = beats % 4.0
        pb = beat % 1.0  # phase within the beat
        p8 = (beats * 2.0) % 1.0  # phase within the eighth
        p16 = (beats * 4.0) % 1.0
        f = self._band
        rng = self._rng

        kick = gk * math.exp(-pb * 7.0)
        snare = gs * math.exp(-pb * 9.0) * (1.0 if int(beat) in (1, 3) else 0.0)
        hats = gh * math.exp(-p8 * 18.0) * (1.0 if int(beats * 2) % 2 else 0.6)
        self._kick = kick

        bass_note = self._bass[int(beat) % 4]
        bass = gb * (0.55 + 0.45 * math.exp(-pb * 3.0))
        lead_note = self._lead[int(beats * 2) % 8]
        lead = gl * (0.5 + 0.5 * math.exp(-p8 * 4.0))
        # Notes land on bands: low register in the bottom third, lead above it
        bass_f = 0.06 + bass_note / 12.0 * 0.12
        lead_f = 0.28 + lead_note / 36.0 * 0.4

        e = np.zeros_like(f)
        e += kick * 1.05 * np.exp(-(((f - 0.02) / 0.06) ** 2))
        # The snare splashes noise over every band, so all bars jump together;
        # with Screen Flash off it stays in the mid bars
        if self.flash_enabled:
            e += snare * 0.75 * np.exp(-(((f - 0.45) / 0.2) ** 2))
            e += snare * 0.3 * rng.random_sample(len(f))
        else:
            e += snare * 0.65 * np.exp(-(((f - 0.45) / 0.11) ** 2))
            e += snare * 0.06 * rng.random_sample(len(f))
        e += (
            hats
            * 0.7
            * np.exp(-(((f - 0.92) / 0.1) ** 2))
            * (0.7 + 0.3 * rng.random_sample(len(f)))
        )
        e += bass * 0.8 * np.exp(-(((f - bass_f) / 0.05) ** 2))
        e += bass * 0.25 * np.exp(-(((f - bass_f * 2.0) / 0.04) ** 2))  # overtone
        e += lead * 0.75 * np.exp(-(((f - lead_f) / 0.035) ** 2))
        e += lead * 0.3 * np.exp(-(((f - min(0.98, lead_f * 1.5)) / 0.03) ** 2))
        pad = 0.35 + 0.15 * math.sin(beats * 0.4)
        e += gp * pad * np.exp(-(((f - 0.35) / 0.3) ** 2)) * (0.8 + 0.2 * np.sin(f * 40 + beats))
        e += 0.06 * rng.random_sample(len(f)) * (0.3 + 0.7 * p16)
        # Crash at the start of every section, washing over the top end (a
        # full-panel flash, so only a gentle lift with Screen Flash off)
        since = beats % 32.0
        crash = 0.9 if self.flash_enabled else 0.3
        e += crash * math.exp(-since * 0.9) * np.clip(f * 1.4 - 0.2, 0, 1)
        return np.clip(e * 1.15, 0.0, 1.0) ** 0.8  # a touch of compression, like a real meter

    # ------------------------------------------------------------ simulation

    def _step(self, dt: float) -> None:
        self._time += dt
        tgt = self._spectrum()
        lv = self._level[:-1]
        np.maximum(tgt, lv - self._FALL * dt, out=lv)
        pk, hold = self._peak[:-1], self._hold[:-1]
        up = lv >= pk
        pk[up] = lv[up]
        hold[up] = self._PEAK_HOLD
        hold[~up] -= dt
        drop = (~up) & (hold <= 0)
        pk[drop] = np.maximum(lv[drop], pk[drop] - self._PEAK_FALL * dt)

    # --------------------------------------------------------------- palette

    def _build_lut(self, palette: Palette) -> None:
        """LUT entries: 0 background, then per segment [ghost, lit, peak] for the
        bars and again (dimmer) for the reflection. Ghosts may pulse with the kick,
        so the ghost rows are refreshed every frame."""
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        ns = self._nseg
        if key != self._pal_key:
            self._pal_key = key
            dim = np.array(palette.dim, dtype=np.float32)
            pri = np.array(palette.primary, dtype=np.float32)
            sec = np.array(palette.secondary, dtype=np.float32)
            acc = np.array(palette.accent, dtype=np.float32)
            hi = np.array(palette.highlight, dtype=np.float32)
            tv = np.arange(ns, dtype=np.float32) / max(1, ns - 1)
            at = np.array([0.0, 0.6, 1.0])
            stops = np.stack([pri, acc, sec])
            self._seg_col = np.stack([np.interp(tv, at, stops[:, c]) for c in range(3)], axis=1)
            self._bg_col = dim * 0.3
            self._dim = dim
            self._peak_col = hi
            fade = (1.0 - (np.arange(ns) + 1.0) / (ns + 2.0))[:, None] * 0.3
            self._ref_fade = fade.astype(np.float32)
            self._lut = np.zeros((1 + ns * 6, 3), dtype=np.float32)
            self._lut[0] = self._bg_col
            main = self._lut[1 : 1 + ns * 3].reshape(ns, 3, 3)
            main[:, 1] = self._seg_col
            main[:, 2] = hi
            ref = self._lut[1 + ns * 3 :].reshape(ns, 3, 3)
            ref[:, 1] = self._seg_col * self._ref_fade + self._bg_col * (1 - self._ref_fade)
            ref[:, 2] = hi * self._ref_fade + self._bg_col * (1 - self._ref_fade)
        # Unlit LEDs pulse with the kick: every bar at once, so it's a flash
        g = 0.07 + (0.1 * self._kick if self.flash_enabled else 0.03)
        ghost = self._seg_col * g + self._dim * 0.3
        self._lut[1 : 1 + ns * 3].reshape(ns, 3, 3)[:, 0] = ghost
        self._lut[1 + ns * 3 :].reshape(ns, 3, 3)[:, 0] = ghost * 0.6 + self._bg_col * 0.4

    # ------------------------------------------------------------------ draw

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        if self._last_t is None or t < self._last_t:
            dt = 1 / 30
        else:
            dt = min(0.1, t - self._last_t)
        self._last_t = t
        if dt > 0:
            self._step(dt)
        self._build_lut(palette)

        ns = self._nseg
        lit_n = np.round(self._level * ns).astype(np.int32)[self._bar_x][None, :]
        peak_n = np.minimum(ns - 1, (self._peak * ns).astype(np.int32))[self._bar_x][None, :]
        has_peak = (self._peak > 0.04)[self._bar_x][None, :]
        S = self._seg_y
        state = (S < lit_n).astype(np.int32)
        state[(S == peak_n) & has_peak & (S >= lit_n - 1)] = 2
        idx = 1 + S * 3 + state + self._ref_y * (ns * 3)
        idx[(S < 0) | (self._bar_x[None, :] >= self._nb)] = 0
        lut8 = np.clip(self._lut, 0, 255).astype(np.uint8)
        return np.take(lut8, idx, axis=0)


equalizer = _EqualizerEffect()
