from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

_N_HUE = 16  # blob colour steps (blended where blobs merge)
_N_FIELD = 96  # field-strength steps
_F_MAX = 3.0  # field value mapped to the last step


def _upsample2(a: np.ndarray, h: int, w: int) -> np.ndarray:
    """Bilinear 2x upsample of a half-res (hh, hw) array, cropped to (h, w)."""
    hh, hw = a.shape
    right = np.empty_like(a)
    right[:, :-1] = a[:, 1:]
    right[:, -1] = a[:, -1]
    row = np.empty((hh, hw * 2), dtype=np.float32)
    row[:, 0::2] = a
    row[:, 1::2] = (a + right) * 0.5
    down = np.empty_like(row)
    down[:-1] = row[1:]
    down[-1] = row[-1]
    out = np.empty((hh * 2, hw * 2), dtype=np.float32)
    out[0::2] = row
    out[1::2] = (row + down) * 0.5
    return out[:h, :w]


class _LavaLampEffect(Effect):
    """Wax blobs rising and sinking in a wide lava lamp.

    A dozen metaballs carry their own temperature: heated in the molten pool
    along the bottom they rise, stretching as they go, then cool at the top and
    sink back. Where their fields overlap they merge into one body with a
    bright waxy rim, and pinch apart again as they drift. Every so often the
    pool surges and a fresh blob bulges up out of it, while a cold blob resting
    at the bottom melts back in, so the count stays bounded.
    """

    name = "lavalamp"
    default_palette = "sunset"
    tags = ("abstract", "calm", "liquid")
    capture_at = 40.0

    _MAX_BLOBS = 14
    _MIN_BLOBS = 8
    _START_BLOBS = 11
    _RISE = 9.0  # px/s at full temperature difference
    _SURGE_MIN = 8.0
    _SURGE_MAX = 14.0

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._lut_key: tuple | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._hw, self._hh = (w + 1) // 2, (h + 1) // 2
        world = np.random.RandomState(1967)
        self._rng = np.random.RandomState(42)
        n = self._MAX_BLOBS
        # Each blob wanders around its own lane so they spread over the whole width
        lanes = (np.arange(n) + 0.5) / n
        world.shuffle(lanes)
        self._home = (0.03 * w + lanes * 0.94 * w).astype(np.float32)
        self._x = self._home + world.uniform(-0.03 * w, 0.03 * w, n).astype(np.float32)
        self._y = world.uniform(0.15 * h, 0.95 * h, n).astype(np.float32)
        self._vx = world.uniform(-3.0, 3.0, n).astype(np.float32)
        self._vy = np.zeros(n, dtype=np.float32)
        self._temp = world.uniform(0.1, 0.9, n).astype(np.float32)
        self._r0 = world.uniform(0.15 * h, 0.27 * h, n).astype(np.float32)  # target radius
        self._grow = np.ones(n, dtype=np.float32)  # 0..1 radius envelope (spawn / melt)
        self._melting = np.zeros(n, dtype=bool)
        self._active = np.zeros(n, dtype=bool)
        self._active[: self._START_BLOBS] = True
        self._hue = (np.arange(n) * 0.37 % 1.0).astype(np.float32)
        self._wob_f = world.uniform(0.4, 0.9, n).astype(np.float32)
        self._wob_p = world.uniform(0, math.tau, n).astype(np.float32)
        self._time = 0.0
        self._next_surge = 5.0
        self._surge = 0.0

        # Sample grid (half-res) in full-res pixel units
        self._gx = np.arange(self._hw, dtype=np.float32) * 2.0
        self._gy = np.arange(self._hh, dtype=np.float32) * 2.0
        # Molten pool along the bottom: a lumpy, slowly breathing field
        xs = self._gx / max(1, w)
        lump = (
            0.6 + 0.25 * np.sin(xs * math.tau * 5 + 0.7) + 0.15 * np.sin(xs * math.tau * 13 + 2.1)
        )
        self._pool_lump = lump.astype(np.float32)
        depth = np.maximum(h + 0.05 * h - self._gy, 1.0)  # distance below the pool floor
        self._pool_rows = ((0.16 * h) ** 2 / depth**2).astype(np.float32)
        self._lut_key = None

        for _ in range(int(20 / self.MAX_STEP)):  # settle into motion before frame 1
            self._step(self.MAX_STEP)
        self._time = 0.0

    def _build_lut(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._lut_key:
            return
        self._lut_key = key
        dim = np.array(palette.dim, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)
        stops = np.array(
            [palette.primary, palette.secondary, palette.accent, palette.primary], dtype=np.float32
        )
        at = np.linspace(0.0, 1.0, len(stops))
        hv = np.linspace(0.0, 1.0, _N_HUE)
        body = np.stack([np.interp(hv, at, stops[:, c]) for c in range(3)], axis=1)  # (H, 3)

        f = np.linspace(0.0, _F_MAX, _N_FIELD)[:, None, None]  # (F, 1, 1)
        bg = dim * 0.35
        # Outside: a faint glow halo; inside: wax brightening toward the core
        halo = np.clip(f, 0, 1) ** 4 * 0.28
        inside = np.clip((f - 1.0) / (_F_MAX - 1.0), 0, 1)
        shade = 0.5 + 0.5 * np.sqrt(inside)
        core = inside**2 * 0.45
        rim = np.exp(-(((f - 1.08) / 0.07) ** 2)) * 0.55
        solid = f >= 1.0
        col = np.where(
            solid,
            body[None] * shade + (hi - body[None] * shade) * (core + rim),
            bg + (body[None] - bg) * halo,
        )
        self._lut = np.clip(col.reshape(-1, 3), 0, 255).astype(np.uint8)

    # ------------------------------------------------------------- simulation

    def _spawn(self) -> None:
        free = np.flatnonzero(~self._active)
        if not len(free):
            return
        i = int(free[0])
        rng = self._rng
        h, w = self._h, self._w
        self._x[i] = self._home[i] + rng.uniform(-0.03 * w, 0.03 * w)
        self._y[i] = h * 1.02
        self._vx[i] = rng.uniform(-3.0, 3.0)
        self._vy[i] = 0.0
        self._temp[i] = 1.0
        self._r0[i] = rng.uniform(0.15 * h, 0.27 * h)
        self._grow[i] = 0.0
        self._melting[i] = False
        self._active[i] = True

    def _step(self, dt: float) -> None:
        self._time += dt
        h, w = self._h, self._w
        a = self._active
        yn = np.clip(self._y / h, 0.0, 1.0)
        # Heated near the pool, cooled near the top
        heat = 0.5 * yn**4 - 0.22 * (1.0 - yn) ** 3 - 0.02
        self._temp = np.clip(self._temp + heat * dt, 0.0, 1.0)
        target_vy = (0.45 - self._temp) * self._RISE * 2.0
        self._vy += (target_vy - self._vy) * min(1.0, dt * 0.8)
        self._vx += self._rng.normal(0, 1.5, self._MAX_BLOBS).astype(np.float32) * dt
        # Loose pull toward its lane, which itself sways so neighbours meet and merge
        sway = self._home + 0.05 * w * np.sin(self._time * 0.05 + self._wob_p * 3.0)
        self._vx += (sway - self._x) * (0.006 * dt)
        self._vx *= 1.0 - min(1.0, dt * 0.15)
        self._vx = np.clip(self._vx, -4.0, 4.0)
        self._x += self._vx * dt
        self._y += self._vy * dt
        # Bounce off the sides; rest against the top, sink into the pool
        lo, hi = 0.02 * w, 0.98 * w
        self._vx = np.where((self._x < lo) & (self._vx < 0), -self._vx, self._vx)
        self._vx = np.where((self._x > hi) & (self._vx > 0), -self._vx, self._vx)
        self._x = np.clip(self._x, 0.0, float(w))
        self._y = np.clip(self._y, 0.12 * h, h * 1.05)

        # Grow in when spawned; melt into the pool when cold at the bottom
        self._grow = np.where(
            self._melting,
            self._grow - dt * 0.35,
            np.minimum(1.0, self._grow + dt * 0.4),
        )
        gone = a & self._melting & (self._grow <= 0)
        self._active &= ~gone
        resting = a & ~self._melting & (self._y > h * 0.95) & (self._temp < 0.5)
        if resting.any() and self._active.sum() > self._MIN_BLOBS:
            if self._rng.uniform() < dt * 0.08:
                self._melting[int(np.flatnonzero(resting)[0])] = True

        self._surge = max(0.0, self._surge - dt * 0.4)
        self._next_surge -= dt
        if self._next_surge <= 0:
            self._next_surge = self._rng.uniform(self._SURGE_MIN, self._SURGE_MAX)
            self._surge = 1.0
            if self._active.sum() < self._MAX_BLOBS:
                self._spawn()
            else:  # pool full: kick the coldest low blob upward instead
                low = np.flatnonzero(self._active & (self._y > h * 0.7))
                if len(low):
                    self._temp[low[np.argmin(self._temp[low])]] = 1.0

    # ----------------------------------------------------------------- render

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        for dt in self._steps(t):
            self._step(dt)
        self._build_lut(palette)

        idx = np.flatnonzero(self._active)
        tm = self._time
        wob = 1.0 + 0.08 * np.sin(tm * self._wob_f[idx] + self._wob_p[idx])
        r = self._r0[idx] * wob * self._grow[idx]
        # Stretch tall while moving fast vertically, squash when resting
        sy = 1.0 + 0.35 * np.minimum(np.abs(self._vy[idx]) / self._RISE, 1.0)
        sx = 1.0 / np.sqrt(sy)
        dx = (self._gx[None, :] - self._x[idx, None]) / sx[:, None]
        dy = (self._gy[None, :] - self._y[idx, None]) / sy[:, None]
        d2 = dy[:, :, None] ** 2 + dx[:, None, :] ** 2
        fi = (r * r)[:, None, None] / (d2 + 1.0)
        field = fi.sum(axis=0)
        hue = np.tensordot(self._hue[idx], fi, axes=1) / np.maximum(field, 1e-6)

        breathe = 1.0 + 0.12 * math.sin(tm * 0.31) + 0.5 * self._surge
        pool = self._pool_rows[:, None] * (
            self._pool_lump[None, :] + 0.12 * np.sin(self._gx * 0.013 - tm * 0.2)[None, :]
        )
        field += pool * breathe

        f = _upsample2(field.astype(np.float32), h, w)
        hu = _upsample2(hue.astype(np.float32), h, w)
        fi_ = np.minimum(f * ((_N_FIELD - 1) / _F_MAX), _N_FIELD - 1).astype(np.int32)
        hi_ = np.clip(hu * (_N_HUE - 1) + 0.5, 0, _N_HUE - 1).astype(np.int32)
        return np.take(self._lut, fi_ * _N_HUE + hi_, axis=0)


lavalamp = _LavaLampEffect()
