from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

_N_V = 64  # concentration steps
_N_L = 8  # lighting steps
_N_T = 8  # colour tints across the panel (follow the pattern regime)
_V_MAX = 0.42  # concentration mapped to the top of the ramp

# Gray-Scott (feed, kill) waypoints the panel drifts through: spots, coral,
# worms, holes, wandering blobs. Each column sits at its own point on the loop.
_PATH = np.array(
    [
        (0.0367, 0.0649),  # mitosis spots
        (0.0545, 0.0620),  # coral
        (0.0290, 0.0570),  # worms
        (0.0390, 0.0580),  # holes / maze
        (0.0300, 0.0620),  # fat spots
        (0.0460, 0.0630),  # stripes
    ],
    dtype=np.float32,
)


class _ReactionEffect(Effect):
    """Gray-Scott reaction-diffusion growing coral, spots and worms.

    Two simulated chemicals feed and consume each other on a half-res grid,
    growing organic patterns that split, branch and creep. The feed and kill
    rates vary along the panel and drift slowly over time, so one stretch
    breeds dividing spots while another grows coral or labyrinthine worms,
    and the borders between them shift. Every so often fresh drops are
    seeded into the quietest stretch; a dish that dies out or saturates is
    reseeded. Shaded with a soft emboss so the patterns read as raised wax.
    """

    name = "reaction"
    default_palette = "ocean"
    tags = ("abstract", "calm", "nature")

    _DU = 0.2  # diffusion per step (5-point Laplacian; stable below 0.25)
    _DV = 0.1
    _RATE = 300.0  # simulation steps per second
    _MAX_STEPS = 12  # per frame
    _PATH_PERIOD = 360.0  # seconds for the panel to drift once round _PATH
    _SEED_MIN = 18.0
    _SEED_MAX = 30.0
    _WARM_STEPS = 350

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._lut_key: tuple | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        gw, gh = max(4, (w + 1) // 2), max(4, (h + 1) // 2)
        self._gw, self._gh = gw, gh
        self._rng = np.random.RandomState(2718)
        # Padded by one cell all round; the border is refreshed (wrapped) each step
        self._u = np.ones((gh + 2, gw + 2), dtype=np.float32)
        self._v = np.zeros((gh + 2, gw + 2), dtype=np.float32)
        self._lap = np.empty((gh, gw), dtype=np.float32)
        self._uvv = np.empty((gh, gw), dtype=np.float32)
        self._tmp = np.empty((gh, gw), dtype=np.float32)
        self._tmp2 = np.empty((gh, gw), dtype=np.float32)
        self._time = 0.0
        self._acc = 0.0
        self._next_seed = 6.0
        self._check = 0.0
        self._col = np.linspace(0.0, 1.0, gw, endpoint=False, dtype=np.float32)
        self._lut_key = None
        self._update_params()
        self._seed(n=int(max(6, gw // 14)), size=4)
        for _ in range(self._WARM_STEPS):
            self._sim_step()

    def _update_params(self) -> None:
        # Columns span ~half the path loop, so 2-3 regimes show at once
        n = len(_PATH)
        pos = (self._time / self._PATH_PERIOD + self._col * 0.55) * n
        i0 = np.floor(pos).astype(np.int32) % n
        i1 = (i0 + 1) % n
        fr = pos - np.floor(pos)
        fr = (0.5 - 0.5 * np.cos(fr * math.pi)).astype(np.float32)[None, :]
        f = _PATH[i0, 0][None, :] * (1 - fr) + _PATH[i1, 0][None, :] * fr
        k = _PATH[i0, 1][None, :] * (1 - fr) + _PATH[i1, 1][None, :] * fr
        self._f = f.astype(np.float32)
        # Colour tint follows the regime, so each pattern zone has its own hue
        tint = 0.5 + 0.5 * np.sin(pos * (math.tau / n) * 2.0)
        self._tint = np.minimum(tint * _N_T, _N_T - 1).astype(np.int32)
        self._fk = (f + k).astype(np.float32)

    def _seed(self, n: int, size: int, x_lo: int = 0, x_hi: int | None = None) -> None:
        gh, gw = self._gh, self._gw
        x_hi = gw if x_hi is None else x_hi
        rng = self._rng
        for _ in range(n):
            s = int(rng.randint(max(2, size - 1), size + 2))
            x = int(rng.randint(x_lo, max(x_lo + 1, x_hi - s)))
            y = int(rng.randint(0, max(1, gh - s)))
            ys = slice(1 + y, 1 + min(gh, y + s))
            xs = slice(1 + x, 1 + min(gw, x + s))
            self._u[ys, xs] = 0.5
            self._v[ys, xs] = 0.25 + rng.uniform(0, 0.05)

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
        at = np.array([0.0, 0.2, 0.45, 0.7, 0.88, 1.0])
        vv = np.linspace(0.0, 1.0, _N_V)
        light = np.linspace(-1.0, 1.0, _N_L)[None, :, None]  # (1, L, 1)
        luts = []
        for tv in np.linspace(0.0, 1.0, _N_T):
            mid = pri * (1 - tv) + sec * tv
            top = sec * (1 - tv) + acc * tv
            stops = np.stack(
                [
                    dim * 0.4,
                    dim * 0.6 + mid * 0.1,
                    mid * 0.55,
                    mid * 0.85,
                    top,
                    top * 0.6 + hi * 0.4,
                ]
            )
            ramp = np.stack([np.interp(vv, at, stops[:, c]) for c in range(3)], axis=1)[:, None]
            # Lit edges brighten toward highlight, shaded edges darken; flats unchanged
            lit = np.where(
                light > 0,
                ramp + (hi - ramp) * light * 0.5,
                ramp * (1.0 + light * 0.55),
            )
            luts.append(lit)  # (V, L, 3)
        # Index layout (tint * _N_V + v) * _N_L + l
        lut = np.stack(luts).reshape(-1, 3)
        self._lut = np.clip(lut, 0, 255).astype(np.uint8)

    # ------------------------------------------------------------- simulation

    def _wrap(self, a: np.ndarray) -> None:
        a[0, :] = a[-2, :]
        a[-1, :] = a[1, :]
        a[:, 0] = a[:, -2]
        a[:, -1] = a[:, 1]

    def _sim_step(self) -> None:
        u, v = self._u, self._v
        lap, uvv, tmp = self._lap, self._uvv, self._tmp
        self._wrap(u)
        self._wrap(v)
        uc, vc = u[1:-1, 1:-1], v[1:-1, 1:-1]
        np.multiply(vc, vc, out=uvv)
        uvv *= uc
        # U: Du * lap(U) - UV^2 + F(1 - U)
        np.add(u[:-2, 1:-1], u[2:, 1:-1], out=lap)
        lap += u[1:-1, :-2]
        lap += u[1:-1, 2:]
        np.multiply(uc, 4.0, out=tmp)
        lap -= tmp
        np.subtract(1.0, uc, out=tmp)
        tmp *= self._f
        tmp -= uvv
        lap *= self._DU
        tmp += lap
        # V: Dv * lap(V) + UV^2 - (F + K) V   (computed before U changes)
        np.add(v[:-2, 1:-1], v[2:, 1:-1], out=lap)
        lap += v[1:-1, :-2]
        lap += v[1:-1, 2:]
        np.multiply(vc, 4.0, out=self._tmp2)
        lap -= self._tmp2
        lap *= self._DV
        lap += uvv
        np.multiply(vc, self._fk, out=self._tmp2)
        lap -= self._tmp2
        uc += tmp
        vc += lap

    def _step(self, dt: float) -> None:
        self._time += dt
        self._update_params()
        self._acc = min(self._acc + dt * self._RATE, float(self._MAX_STEPS))
        n = int(self._acc)
        self._acc -= n
        for _ in range(n):
            self._sim_step()

        self._next_seed -= dt
        if self._next_seed <= 0:
            self._next_seed = self._rng.uniform(self._SEED_MIN, self._SEED_MAX)
            # Drop seeds into the quietest eighth of the panel
            gw = self._gw
            nseg = min(8, gw)
            seg = gw // nseg
            act = self._v[1:-1, 1 : gw + 1].sum(axis=0)
            act = act[: seg * nseg].reshape(nseg, seg).sum(axis=1)
            q = int(np.argmin(act))
            self._seed(n=int(self._rng.randint(3, 6)), size=3, x_lo=q * seg, x_hi=(q + 1) * seg)

        self._check -= dt
        if self._check <= 0:
            self._check = 2.0
            vc = self._v[1:-1, 1:-1]
            if float(vc.std()) < 0.015:  # died out or saturated flat
                if float(vc.mean()) > 0.1:  # saturated: punch clean holes first
                    self._u[...] = 1.0
                    self._v[...] = 0.0
                self._seed(n=int(max(6, self._gw // 14)), size=4)
            np.clip(self._u, 0.0, 1.0, out=self._u)
            np.clip(self._v, 0.0, 1.0, out=self._v)

    # ----------------------------------------------------------------- render

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        for dt in self._steps(t):
            self._step(dt)
        self._build_lut(palette)

        gh, gw = self._gh, self._gw
        a = self._v[1 : gh + 1, 1 : gw + 1]
        # Bilinear 2x upsample of V (edges clamp)
        right = np.empty_like(a)
        right[:, :-1] = a[:, 1:]
        right[:, -1] = a[:, -1]
        row = np.empty((gh, gw * 2), dtype=np.float32)
        row[:, 0::2] = a
        row[:, 1::2] = (a + right) * 0.5
        full = np.empty((gh * 2, gw * 2), dtype=np.float32)
        full[0::2] = row
        full[1:-1:2] = (row[:-1] + row[1:]) * 0.5
        full[-1] = row[-1]
        v = full[:h, :w]

        # Emboss: light from the upper left
        lgt = np.zeros_like(v)
        # (2 px apart: the slope of one source cell, free of upsampling ripple)
        lgt[1:-1, 1:-1] = v[:-2, :-2] - v[2:, 2:]
        li = np.clip(lgt * (-(_N_L / 2) / 0.08) + _N_L / 2, 0, _N_L - 1).astype(np.int32)
        vi = np.clip(v * ((_N_V - 1) / _V_MAX), 0, _N_V - 1).astype(np.int32)
        ti = np.repeat(self._tint, 2)[:w] * (_N_V * _N_L)
        return np.take(self._lut, ti[None, :] + vi * _N_L + li, axis=0)


reaction = _ReactionEffect()
