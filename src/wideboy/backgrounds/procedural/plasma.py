from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

_N_SIN = 1024  # sine table size
_FP = 16  # fixed-point steps per table entry
_MASK = _N_SIN - 1
_N_HUE = 256  # palette steps around the colour loop
_N_LUM = 24  # interference-brightness steps
_CYCLE = _N_SIN * _FP  # one full turn in fixed-point phase units


class _PlasmaEffect(Effect):
    """Demoscene plasma with wandering hotspots and electric contours.

    Two warped sine sheets and two sets of rings radiating from hotspots that
    wander on Lissajous paths are summed and run through a cycling palette.
    Thin bright contour lines trace the field like filaments, and where the
    two ring sets interfere the plasma brightens and darkens. Every few seconds
    one hotspot pulses: its rings surge outwards and the palette races.
    """

    name = "plasma"
    default_palette = "neon"
    tags = ("abstract", "calm")

    _HUE_SPEED = 0.06  # palette loops per second
    _PULSE_MIN = 6.0
    _PULSE_MAX = 11.0
    _PULSE_LEN = 2.2

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._lut_key: tuple | None = None

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._rng = np.random.RandomState(7)
        self._sin = np.sin(np.arange(_N_SIN) * (math.tau / _N_SIN)).astype(np.float32)
        fp = _CYCLE / math.tau  # radians -> fixed-point units
        self._fp = fp
        x = np.arange(w, dtype=np.float64)
        y = np.arange(h, dtype=np.float64)
        self._x = x
        self._y = y
        # Sheet 1 runs along x; sheet 2 runs on a steep diagonal
        self._ph_x = (x * (math.tau * 1.5 / w) * fp).astype(np.int32)[None, :]
        diag = x[None, :] * (math.tau * 2.0 / w) + y[:, None] * (math.tau * 0.6 / max(1, h))
        self._ph_d = (diag * fp).astype(np.int32)
        # Distance table so rings need no per-pixel sqrt: r = sqrt_tab[dx^2 + dy^2]
        self._sqrt = np.sqrt(np.arange(w * w + h * h + 1, dtype=np.float64)).astype(np.int32)
        self._ring_k = int(math.tau / 64.0 * fp)  # ring wavelength ~64 px, per pixel of r
        self._xi = np.arange(w, dtype=np.int32)
        self._yi = np.arange(h, dtype=np.int32)[:, None]

        self._phase = np.zeros(4)  # phase of each layer, integrated so speeds can surge
        self._hue = 0.0
        self._time = 0.0
        self._pulse_k = -1
        self._pulse_t = 0.0
        self._next_pulse = 4.0
        self._last_t = None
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
        stops = np.stack([pri, sec, dim * 0.8 + sec * 0.2, acc, pri * 0.5 + dim * 0.5, pri])
        at = np.linspace(0.0, 1.0, len(stops))
        hv = np.linspace(0.0, 1.0, _N_HUE, endpoint=False)
        hue = np.stack([np.interp(hv, at, stops[:, c]) for c in range(3)], axis=1)
        # Thin bright contours four times round the loop: the "electric" filaments
        frac = (hv * 4.0) % 1.0
        line = np.exp(-(((frac - 0.5) / 0.035) ** 2))[:, None]
        hue = hue + (hi * 0.75 - hue) * line * 0.7
        lv = np.linspace(0.0, 1.0, _N_LUM)[:, None, None]
        shade = 0.1 + 0.8 * lv**1.5
        lut = hue[None] * shade + dim[None, None, :] * (1.0 - shade) * 0.5
        # Store as uint8: the per-frame gather is then the finished frame
        self._lut = np.clip(lut.reshape(-1, 3), 0, 255).astype(np.uint8)

    def _pulse_env(self) -> float:
        if self._pulse_k < 0:
            return 0.0
        p = self._pulse_t / self._PULSE_LEN
        return math.sin(math.pi * min(1.0, p)) ** 2

    def _step(self, dt: float) -> None:
        self._time += dt
        env = self._pulse_env()
        speeds = np.array([0.9, -0.7, 2.4, -2.0])  # rad/s for sheets 1, 2 and the ring sets
        if self._pulse_k >= 0:
            speeds[2 + self._pulse_k] *= 1.0 + 4.0 * env
        self._phase = (self._phase + speeds * dt) % math.tau
        self._hue = (self._hue + self._HUE_SPEED * (1.0 + 5.0 * env) * dt) % 1.0

        if self._pulse_k >= 0:
            self._pulse_t += dt
            if self._pulse_t >= self._PULSE_LEN:
                self._pulse_k = -1
        self._next_pulse -= dt
        if self._next_pulse <= 0:
            self._next_pulse = self._rng.uniform(self._PULSE_MIN, self._PULSE_MAX)
            self._pulse_k = int(self._rng.randint(2))
            self._pulse_t = 0.0

    def _tsin(self, ph: np.ndarray) -> np.ndarray:
        return np.take(self._sin, (ph >> 4) & _MASK)

    def _rings(self, k: int, cx: float, cy: float) -> np.ndarray:
        dx = self._xi - int(cx)
        dy = self._yi - int(cy)
        r = np.take(self._sqrt, dx * dx + dy * dy)
        return self._tsin(r * self._ring_k - int(self._phase[2 + k] * self._fp))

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
        fp, tm, ph = self._fp, self._time % 1000.0, self._phase

        # Sheet 1 along x, bent by a slow wave down the rows
        bend_y = 1.4 * np.sin(self._y * 0.11 + tm * 0.37) + ph[0]
        s1 = self._tsin(self._ph_x + (bend_y * fp).astype(np.int32)[:, None])
        # Sheet 2 on the diagonal, bent by a long wave along x
        bend_x = 1.8 * np.sin(self._x * (math.tau * 0.7 / w) - tm * 0.23) + ph[1]
        s2 = self._tsin(self._ph_d + (bend_x * fp).astype(np.int32)[None, :])
        # Ring sets around two hotspots wandering on Lissajous paths
        ax = 0.5 * w + 0.36 * w * math.sin(tm * 0.071)
        ay = 0.5 * h + 0.45 * h * math.sin(tm * 0.23 + 1.0)
        bx = 0.5 * w + 0.40 * w * math.sin(tm * 0.053 + 2.4)
        by = 0.5 * h + 0.45 * h * math.cos(tm * 0.19)
        r1 = self._rings(0, ax, ay)
        r2 = self._rings(1, bx, by)

        env = self._pulse_env()
        wr = [1.0, 1.0]
        if self._pulse_k >= 0:
            wr[self._pulse_k] += 1.2 * env
        v = s1 * 0.22 + s2 * 0.18 + r1 * (0.12 * wr[0]) + r2 * (0.12 * wr[1])
        hue_i = ((v + self._hue) * _N_HUE).astype(np.int32) & (_N_HUE - 1)
        # Brightness swells where a ring set and the diagonal sheet agree
        lum = (r1 * 0.35 + r2 * 0.35 + s2 * 0.3 + 1.0) * (0.5 * (_N_LUM - 1))
        lum_i = np.minimum(lum, _N_LUM - 1).astype(np.int32)
        return np.take(self._lut, lum_i * _N_HUE + hue_i, axis=0)


plasma = _PlasmaEffect()
