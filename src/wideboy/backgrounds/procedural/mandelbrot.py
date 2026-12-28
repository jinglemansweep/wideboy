from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

# Tour stops: (centre re, centre im, start zoom exp, end zoom exp, spin rad/s)
_TARGETS = (
    (-0.743643887037151, 0.131825904205330, 1.5, 12.5, 0.020),  # seahorse valley
    (0.2925755, -0.0149977, 1.5, 11.5, -0.018),  # elephant valley
    (-0.77568377, 0.13646737, 1.5, 12.0, 0.025),  # spiral
    (-1.2506610, 0.0201200, 1.0, 10.5, -0.015),  # mini-brot on the antenna
    (-0.16070135, 1.0375665, 1.5, 11.5, 0.022),  # spiral arms near the top
)
_LEG = 30.0  # seconds per tour stop
_FADE = 1.2  # fade out/in at each stop change
_KEY_EVERY = 0.6  # seconds between keyframes
_BAILOUT2 = 256.0**2
_N_HUE = 256
_BATCH = 4  # iterations between escape checks (smooth colouring tolerates it)


class _Job:
    """One keyframe, iterated a few steps at a time so no frame stalls."""

    def __init__(self, view: tuple, w: int, h: int, grid: tuple) -> None:
        cx, cy, scale, ang, max_iter = view
        gx, gy = grid
        ca, sa = math.cos(ang), math.sin(ang)
        re = cx + scale * (gx * ca - gy * sa)
        im = cy + scale * (gx * sa + gy * ca)
        c = (re + 1j * im).ravel()
        self.view = view
        self.mu = np.full(w * h, -1.0, dtype=np.float32)  # -1 = inside the set
        # Skip the main cardioid and the period-2 bulb: they never escape
        q = (c.real - 0.25) ** 2 + c.imag**2
        inside = (q * (q + (c.real - 0.25)) <= 0.25 * c.imag**2) | (
            (c.real + 1.0) ** 2 + c.imag**2 <= 0.0625
        )
        keep = ~inside
        self.idx = np.nonzero(keep)[0]
        self.c = c[keep]
        self.z = self.c.copy()
        self.n = 1
        self.max_iter = max_iter
        self.done = len(self.idx) == 0

    def work(self, budget: int) -> None:
        """Spend roughly `budget` pixel-iterations."""
        while not self.done and budget > 0:
            z, c = self.z, self.c
            for _ in range(_BATCH):
                z = z * z + c
            self.n += _BATCH
            budget -= _BATCH * len(z)
            m2 = z.real * z.real + z.imag * z.imag
            esc = m2 > _BAILOUT2
            if esc.any():
                lz = 0.5 * np.log(m2[esc])
                self.mu[self.idx[esc]] = self.n + 1.0 - np.log2(np.maximum(lz, 1e-9))
                keep = ~esc
                z, c, self.idx = z[keep], c[keep], self.idx[keep]
            self.z, self.c = z, c
            if len(z) == 0 or self.n >= self.max_iter:
                self.done = True


class _MandelbrotEffect(Effect):
    """A slow tour of the Mandelbrot set's deep valleys.

    The view dives into one famous region after another (seahorse valley,
    elephant valley, spirals, a mini-brot), turning slowly as it zooms over
    eleven doublings, with smooth escape-time colouring cycling through the
    palette. Each dive fades out to the next stop.

    Keyframes are computed a little each frame on compacted arrays of the
    still-active pixels; between keyframes the newest one is resampled to the
    current zoom and angle.
    """

    name = "mandelbrot"
    default_palette = "sunset"
    tags = ("abstract", "geometric")
    capture_at = 27.0  # deep in the first dive (t=30 is a fade between stops)

    _BUDGET = 70000  # pixel-iterations per frame

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._lut_key: tuple | None = None

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        x = np.arange(w, dtype=np.float64) - (w - 1) / 2.0
        y = np.arange(h, dtype=np.float64) - (h - 1) / 2.0
        self._gx, self._gy = np.meshgrid(x, y)
        self._px = self._gx.astype(np.float32)
        self._py = self._gy.astype(np.float32)
        self._time = 0.0
        self._key: _Job | None = None
        self._job: _Job | None = None
        self._job_t = 0.0
        # The first keyframe is built up front (once, at start-up)
        first = _Job(self._view(0.0), w, h, (self._gx, self._gy))
        first.work(10**9)
        self._key = first
        self._start_job(_KEY_EVERY)
        self._last_t = None
        self._lut_key = None

    # ------------------------------------------------------------------ view

    def _view(self, t: float) -> tuple:
        leg = int(t // _LEG)
        cx, cy, z0, z1, spin = _TARGETS[leg % len(_TARGETS)]
        p = (t % _LEG) / _LEG
        zexp = z0 + (z1 - z0) * p
        scale = 1.5 / (2.0**zexp) / max(1, self._h // 2)  # complex units per pixel
        ang = spin * (t % _LEG) + leg * 0.7
        max_iter = int(min(600, 60 + 38 * zexp))
        return (cx, cy, scale, ang, max_iter)

    def _start_job(self, tv: float) -> None:
        self._job = _Job(self._view(tv), self._w, self._h, (self._gx, self._gy))
        self._job_t = tv

    # ------------------------------------------------------------ simulation

    def _step(self, dt: float) -> None:
        self._time += dt
        job = self._job
        if job is not None:
            job.work(self._BUDGET)
            # Swap in when its moment arrives (its view is then the widest shown)
            if job.done and self._time >= self._job_t:
                self._key = job
                self._start_job(self._time + _KEY_EVERY)
            elif self._time > self._job_t + 2.0:  # hopelessly late: restart nearer now
                self._start_job(self._time + _KEY_EVERY)

    # --------------------------------------------------------------- palette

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
        stops = np.stack([dim * 0.6, pri, sec, hi * 0.85, acc, dim * 0.6])
        at = np.linspace(0, 1, len(stops))
        v = np.linspace(0, 1, _N_HUE, endpoint=False)
        lut = np.stack([np.interp(v, at, stops[:, c]) for c in range(3)], axis=1)
        self._lut = np.vstack([lut, dim[None, :] * 0.25]).astype(np.float32)  # last = inside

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

        key = self._key
        if key is None:
            return np.zeros((h, w, 3), dtype=np.uint8)
        cx, cy, s, a, max_iter = self._view(self._time)
        kcx, kcy, ks, ka, _ = key.view
        # Map display pixels into the keyframe: same centre, relative zoom/turn
        if (kcx, kcy) == (cx, cy):
            m = s / ks
            da = a - ka
            ca, sa = math.cos(da) * m, math.sin(da) * m
            kx = self._px * ca - self._py * sa + (w - 1) / 2.0
            ky = self._px * sa + self._py * ca + (h - 1) / 2.0
            kxi = np.clip(np.rint(kx), 0, w - 1).astype(np.int32)
            kyi = np.clip(np.rint(ky), 0, h - 1).astype(np.int32)
            mu = np.take(key.mu, kyi * w + kxi)
        else:  # new stop's key not ready yet: show the old one as it was
            mu = key.mu.reshape(h, w)

        cycle = self._time * 0.03
        mu0 = np.maximum(mu, 0.0)
        hue = ((np.sqrt(mu0) * 0.24 + cycle) * _N_HUE).astype(np.int32) & (_N_HUE - 1)
        hue = np.where(mu < 0, _N_HUE, hue)
        frame = np.take(self._lut, hue, axis=0)
        # Glow towards the boundary: slow-escaping points are near the set
        out_set = mu > 0
        lo = float(mu0[out_set].min()) if out_set.any() else 0.0
        glow = np.clip((mu0 - lo) / max(8.0, 0.35 * (max_iter - lo)), 0.0, 1.0) ** 0.6
        frame *= (0.35 + 0.65 * glow)[..., None]

        leg_t = self._time % _LEG
        fade = min(1.0, leg_t / _FADE, (_LEG - leg_t) / _FADE)
        if fade < 1.0:
            frame *= max(0.0, fade)
        return np.clip(frame, 0, 255).astype(np.uint8)


mandelbrot = _MandelbrotEffect()
