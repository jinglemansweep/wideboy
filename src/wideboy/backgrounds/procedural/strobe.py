from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

# Dot rows on the platter edge: (centre y as a fraction of h, dot radius at h=64,
# dots around the platter, apparent drift per unit of pitch error)
_ROWS = (
    (0.19, 3.4, 136, 1.00),
    (0.41, 4.4, 124, -0.55),
    (0.63, 3.4, 112, 0.0),  # the row that stands still at zero pitch
    (0.85, 4.4, 100, 0.75),
)


class _StrobeEffect(Effect):
    """The strobe dots on a turntable platter's edge, lit by its pitch lamp.

    Four rows of dots ring a platter seen side-on against the dark, so they
    bunch up and narrow towards the ends as the cylinder turns away. A lamp
    washes them in palette colour from below. One row locks still while the
    others creep forwards or back; every so often the pitch glides smoothly
    to a new setting, and a different row settles or the creep changes pace.
    """

    name = "strobe"
    default_palette = "mono"
    tags = ("retro", "geometric", "linear")
    _DRIFT = 0.055  # rad/s of apparent drift per unit of pitch error
    _GLIDE_MIN = 10.0  # seconds between pitch changes
    _GLIDE_MAX = 20.0
    _PITCH_MAX = 1.2

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ init

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        rng = np.random.RandomState(1984)
        self._rng = np.random.RandomState(7)
        sy = h / 64.0
        self._R = w / 2.0 + 0.5  # platter radius in px: the visible half spans the panel
        x = np.arange(w, dtype=np.float64) + 0.5
        s = np.clip((x - w / 2.0) / self._R, -0.9999, 0.9999)
        self._theta = np.arcsin(s)  # surface angle under each column
        self._cos = np.cos(self._theta).astype(np.float32)
        self._phase = rng.uniform(0, math.tau, len(_ROWS))
        self._pitch = self._pitch_from = self._pitch_to = 0.4
        self._glide = None  # (elapsed, duration) while the pitch is moving
        self._next_glide = rng.uniform(5.0, 8.0)
        self._bands = []
        for fy, r, n, _drift in _ROWS:
            rad = max(1.0, r * sy)
            cy = fy * h
            y0, y1 = max(0, int(cy - rad - 1)), min(h, int(cy + rad + 2))
            dy = (np.arange(y0, y1, dtype=np.float32) + 0.5 - cy)[:, None]
            self._bands.append((y0, y1, dy, rad, n))
        self._time = 0.0
        self._last_t = None
        self._bg_key = None

    # ------------------------------------------------------------ simulation

    def _step(self, dt: float) -> None:
        self._time += dt
        rng = self._rng
        # Every so often the pitch slider glides smoothly to a new setting
        self._next_glide -= dt
        if self._glide is None and self._next_glide <= 0:
            self._next_glide = rng.uniform(self._GLIDE_MIN, self._GLIDE_MAX)
            self._pitch_from = self._pitch
            target = rng.uniform(-self._PITCH_MAX, self._PITCH_MAX)
            if abs(target - self._pitch) < 0.4:  # make each change noticeable
                target = -target if abs(target) > 0.3 else target + 0.6
            self._pitch_to = max(-self._PITCH_MAX, min(self._PITCH_MAX, target))
            self._glide = (0.0, rng.uniform(3.0, 5.0))
        if self._glide is not None:
            el, dur = self._glide
            el += dt
            q = min(1.0, el / dur)
            ease = 0.5 - 0.5 * math.cos(math.pi * q)
            self._pitch = self._pitch_from + (self._pitch_to - self._pitch_from) * ease
            self._glide = None if q >= 1.0 else (el, dur)

        for i, (_fy, _r, _n, drift) in enumerate(_ROWS):
            spin = drift * self._pitch * self._DRIFT * 10.0
            self._phase[i] = (self._phase[i] + spin * dt) % math.tau

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)

        def mix(base, col) -> np.ndarray:
            return np.array(base, dtype=np.float32) * 0.8 + col * 0.2

        # The pitch lamp sits low and a little left of centre
        x = np.arange(w, dtype=np.float32)
        self._lamp = (0.18 + 0.82 * np.exp(-(((x - w * 0.42) / (w * 0.2)) ** 2))).astype(np.float32)
        lamp_col = mix((255, 104, 36), acc * 0.7 + sec * 0.3)  # the orange pitch lamp, tinted
        # Plain dark background
        bg = np.empty((3, h, w), dtype=np.float32)
        for c in range(3):
            bg[c] = dim[c] * 0.12 + 3.0
        self._bg = bg
        self._dot_col = (lamp_col * 1.4).astype(np.float32)
        self._spec_col = (hi * 0.6 + pri * 0.1).astype(np.float32)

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
        self._build_bg(palette)

        out = self._bg.copy()
        R, cosv, lamp = self._R, self._cos, self._lamp
        for (y0, y1, dy, rad, n), ph in zip(self._bands, self._phase):
            if y1 <= y0:
                continue
            step = math.tau / n
            u = (self._theta - ph) / step
            frac = u - np.floor(u) - 0.5
            dx = (frac * step * R * cosv).astype(np.float32)  # px from the nearest dot along x
            dxs = np.abs(dx) / np.maximum(cosv, 0.15)
            r = np.sqrt(dxs[None, :] ** 2 + dy * dy)
            dot = np.clip(rad + 0.5 - r, 0.0, 1.0)
            # Raised bump: brighter on the lamp-facing (lower) side, with a glint
            shade = 0.65 + 0.35 * np.clip(dy / rad, -1, 1)
            glint = np.exp(
                -((dxs[None, :] + 0.25 * rad) ** 2 + (dy - 0.3 * rad) ** 2)
                / (0.12 * rad * rad + 0.3)
            )
            lit = dot * (lamp * cosv)[None, :]
            for c in range(3):
                band = out[c, y0:y1]
                band += (self._dot_col[c] * shade - band * 0.8) * lit
                band += self._spec_col[c] * glint * lit
        np.clip(out, 0, 255, out=out)
        return np.ascontiguousarray(out.astype(np.uint8).transpose(1, 2, 0))


strobe = _StrobeEffect()
