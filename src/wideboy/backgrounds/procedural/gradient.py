from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

_N_SIN = 1024  # sine table size
_FP = 16  # fixed-point steps per table entry
_N_HUE = 256  # palette steps around the colour loop
_N_LUM = 32  # fold-shading steps


class _GradientEffect(Effect):
    """Slow flowing silk of palette colour.

    A diagonal colour loop (primary, secondary, accent, highlight) drifts across
    the panel, bent by two slow interfering warps so the bands meander and
    pinch. Soft fold shading rides the same flow like light on draped silk, and
    every few seconds a bright sheen sweeps across with a scatter of glints.
    """

    name = "gradient"
    default_palette = "ocean"
    tags = ("abstract", "calm")

    _FLOW = 0.03  # colour-loop drift (loops per second)
    _SHEEN_EVERY = 9.0  # seconds between sheen sweeps
    _SHEEN_TIME = 2.6  # seconds for a sweep to cross the panel
    _SHEEN_SLOPE = 2  # sheen band: x + slope * y

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._lut_key: tuple | None = None

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._sin = np.sin(np.arange(_N_SIN) * (math.tau / _N_SIN)).astype(np.float32)
        x = np.arange(w, dtype=np.float32)
        y = np.arange(h, dtype=np.float32)
        to_fp = _N_SIN * _FP / math.tau  # radians -> fixed-point table units
        # Fixed-point phase ramps for the two warps (x-major and y-major)
        self._ph_x = (x * (math.tau * 2.0 / w) * to_fp).astype(np.int32)[None, :]
        self._ph_y = (y * (math.tau * 0.9 / max(1, h)) * to_fp).astype(np.int32)[:, None]
        self._to_fp = to_fp
        self._xr = x * (math.tau * 3.0 / w)
        self._yr = y * (math.tau * 1.3 / max(1, h))
        # Base diagonal ramp, in colour loops
        self._base = (x[None, :] * (1.6 / w) + y[:, None] * (0.35 / max(1, h))).astype(np.float32)
        q = np.arange(w)[None, :] + self._SHEEN_SLOPE * np.arange(h)[:, None]
        self._q = q.astype(np.int32)
        self._qn = int(q.max()) + 1
        rng = np.random.RandomState(1984)
        n = max(8, w // 12)
        self._gx = rng.randint(0, w, n)
        self._gy = rng.randint(0, h, n)
        self._gp = rng.uniform(0.0, math.tau, n).astype(np.float32)
        self._lut_key = None

    def _build_lut(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._lut_key:
            return
        self._lut_key = key
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)
        # A closed loop of colours with a dark dip so the panel never washes out
        stops = np.stack([pri, sec, sec * 0.45 + dim * 0.55, acc, acc * 0.5 + hi * 0.3, pri])
        at = np.linspace(0.0, 1.0, len(stops))
        hv = np.linspace(0.0, 1.0, _N_HUE, endpoint=False)
        hue = np.stack([np.interp(hv, at, stops[:, c]) for c in range(3)], axis=1)
        # Fold shading: deep folds sink towards dim, crests lift slightly
        lv = np.linspace(0.0, 1.0, _N_LUM)[:, None, None]
        shade = 0.14 + 0.72 * lv**1.6
        lut = hue[None] * shade + dim[None, None, :] * (1.0 - shade) * 0.6
        lut += (hi * 0.25)[None, None, :] * np.clip(lv - 0.85, 0, None) / 0.15
        self._lut = lut.reshape(-1, 3).astype(np.float32)
        self._sheen_col = hi * 0.7 + acc * 0.15
        self._glint_col = hi

    def _tsin(self, phase_fp: np.ndarray) -> np.ndarray:
        return np.take(self._sin, (phase_fp // _FP) & (_N_SIN - 1))

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        self._build_lut(palette)
        fp = self._to_fp

        # Warp 1 runs along x, its phase bent by a slow wave down the rows
        # Time terms are wrapped so fixed-point phases never overflow on long runs
        bend_y = 1.7 * np.sin(self._yr * 0.8 + t * 0.31) + (t * 0.23) % math.tau
        warp1 = self._tsin(self._ph_x + (bend_y * fp).astype(np.int32)[:, None])
        # Warp 2 runs down the rows, its phase bent by a long wave along x
        bend_x = 2.1 * np.sin(self._xr * 0.5 - t * 0.19) - (t * 0.41) % math.tau
        warp2 = self._tsin(self._ph_y + (bend_x * fp).astype(np.int32)[None, :])

        # Two loops of drift is a whole number of hue and fold cycles: seamless wrap
        v = self._base + (t * self._FLOW) % 2.0 + 0.16 * warp1 + 0.09 * warp2
        hue_i = (v * _N_HUE).astype(np.int32) & (_N_HUE - 1)
        # Folds: shading cycles faster than hue and leans on the second warp
        fold = self._tsin(
            ((v * 2.5 + 0.12 * warp2) * (_N_SIN * _FP)).astype(np.int32) + int((t % math.tau) * fp)
        )
        lum_i = ((fold + 1.0) * (0.5 * (_N_LUM - 1))).astype(np.int32)
        frame = np.take(self._lut, lum_i * _N_HUE + hue_i, axis=0)

        # Beat: a sheen sweeps across with a scatter of glints
        ph = t % self._SHEEN_EVERY
        if ph < self._SHEEN_TIME:
            p = ph / self._SHEEN_TIME
            centre = -40.0 + p * (self._qn + 80.0)
            qs = np.arange(self._qn, dtype=np.float32)
            env = math.sin(math.pi * p)
            band = np.exp(-(((qs - centre) / 22.0) ** 2)) * (0.75 * env)
            band += np.exp(-(((qs - centre + 30.0) / 7.0) ** 2)) * (0.25 * env)
            s = np.take(band.astype(np.float32), self._q)
            frame += s[..., None] * self._sheen_col
            near = np.abs(self._gx + self._SHEEN_SLOPE * self._gy - centre) < 26
            if near.any():
                tw = 0.5 + 0.5 * np.sin(t * 9.0 + self._gp[near])
                frame[self._gy[near], self._gx[near]] += self._glint_col * (tw * env)[:, None]

        return np.clip(frame, 0, 255).astype(np.uint8)


gradient_scroll = _GradientEffect()
