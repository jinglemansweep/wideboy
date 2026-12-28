from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import blit_sprite, compile_sprite

_DUCK = [
    "    yyy   ",
    "   yyyyy  ",
    "   yykyyoo",
    "    yyyy  ",
    " y  yyy   ",
    " yyyyyyyy ",
    "yyyyyyyyyy",
    " yyyyyyyy ",
    "  yyyyyy  ",
]
_SHEARS = (-0.6, -0.35, -0.15, 0.0, 0.15, 0.35, 0.6)  # duck tilt steps
_N_CS = 17  # caustic levels (sum of two quantised ripple sets)
_N_FOAM = 4  # foam levels


class _SloshEffect(Effect):
    """Water sloshing in a rocking tank, with a rubber duck along for the ride.

    The tank rocks near the natural frequency of its third sloshing mode, so a
    rolling standing wave builds and fades (a 1-D shallow-water simulation with
    wave speed, reflections and a little steepening). Every so often the tank
    is knocked: a hump of water heaves up at one wall and runs across, and
    water climbing a wall fast throws spray that rains back down. Wind chop
    ruffles the surface, foam rides the fast water, caustics shimmer below and
    a rubber duck bobs, tilts and drifts on the current.
    """

    name = "slosh"
    default_palette = "ocean"
    tags = ("liquid", "calm")

    _DEPTH = 0.45  # mean depth as a fraction of h
    _WAVE_SPEED = 170.0  # px/s
    _MODE = 3  # rocking excites this standing-wave mode
    _NONLIN = 0.2  # 0 = linear waves, 1 = full shallow-water
    _NU = 60.0  # viscosity (px^2/s), smooths fronts
    _SUBSTEPS = 6  # minimum; more when dt or the flow demands it
    _DAMP = 0.28  # velocity damping (1/s)
    _SHOVE_MIN = 9.0
    _SHOVE_MAX = 15.0
    _POOL = 320

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ init

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._rng = np.random.RandomState(7)
        n = max(4, w // 2)
        self._n = n
        self._dx = w / n
        self._H = max(2.0, h * self._DEPTH)
        self._g = self._WAVE_SPEED**2 / self._H
        self._d = np.full(n, self._H, dtype=np.float64)  # water depth per column
        self._v = np.zeros(n + 1, dtype=np.float64)  # flow at column faces
        self._foam = np.zeros(n, dtype=np.float32)
        self._xc = (np.arange(w) + 0.5) / self._dx - 0.5  # column coordinate per pixel
        self._Y = np.arange(h, dtype=np.float32)[:, None]
        self._chop_x = (np.arange(w, dtype=np.float32) * 0.21).astype(np.float32)
        self._cx_ph = np.arange(w, dtype=np.float32) * 0.09
        self._cy_ph = np.arange(h, dtype=np.float32) * 0.35
        self._dq0 = 2 * h + 2  # depth steps above the surface kept in the LUT
        self._n_dq = 5 * h + 6
        self._chop_a = 0.6 * h / 64.0

        p = self._POOL
        self._px = np.zeros(p, dtype=np.float32)
        self._py = np.zeros(p, dtype=np.float32)
        self._pvx = np.zeros(p, dtype=np.float32)
        self._pvy = np.zeros(p, dtype=np.float32)
        self._pa = np.zeros(p, dtype=bool)
        self._pnext = 0

        self._duck_x = w * 0.4
        self._duck_spr = None
        self._nu_k = 0.0
        self._wall_prev = [self._H, self._H]
        self._next_shove = 4.0
        self._time = 0.0
        self._last_t = None
        self._bg_key = None

    # ------------------------------------------------------------ simulation

    def _spray(self, x: float, y: float, n: int, vx0: float, up: float) -> None:
        if n <= 0:
            return
        n = min(n, 40)
        rng = self._rng
        slot = (self._pnext + np.arange(n)) % self._POOL
        self._pnext = int((self._pnext + n) % self._POOL)
        self._px[slot] = x + rng.uniform(-2, 2, n)
        self._py[slot] = y
        self._pvx[slot] = vx0 + rng.normal(0, 25, n)
        self._pvy[slot] = -rng.uniform(0.4, 1.0, n) * up
        self._pa[slot] = True

    def _tilt(self) -> float:
        """Horizontal acceleration from the rocking tank (px/s^2)."""
        fn = self._MODE * self._WAVE_SPEED / (2.0 * self._w)  # that mode's frequency
        t = self._time
        amp = 75.0 * (0.55 + 0.45 * math.sin(t * 0.05))
        return amp * math.sin(math.tau * fn * 0.98 * t) + 10.0 * math.sin(t * 0.83)

    def _sim(self, dt: float) -> None:
        d, v, dx, g = self._d, self._v, self._dx, self._g
        a = self._tilt()
        surf = d  # flat-bottomed tank: surface height = depth
        lap = np.zeros_like(v)
        lap[1:-1] = v[2:] - 2 * v[1:-1] + v[:-2]
        v[1:-1] += (-(g * (surf[1:] - surf[:-1]) / dx) - a) * dt + self._nu_k * lap[1:-1]
        v *= 1.0 - self._DAMP * dt
        # Depth at each face carries the flux, mostly linearised: full shallow-water
        # steepening turns every crest into a step-like bore at this depth
        H = self._H
        dface = H + self._NONLIN * (0.5 * (d[:-1] + d[1:]) - H)
        flux = np.zeros_like(v)
        flux[1:-1] = v[1:-1] * dface
        # Walls: what hits them stops (and splashes, handled in _step)
        d -= (flux[1:] - flux[:-1]) * dt / dx
        np.clip(d, 0.5, self._h * 1.5, out=d)
        np.clip(v, -900.0, 900.0, out=v)

    def _step(self, dt: float) -> None:
        self._time += dt
        self._next_shove -= dt
        if self._next_shove <= 0:
            # The tank gets knocked: a hump of water heaves up at one wall and
            # runs across as a wave (volume kept by lowering the rest)
            self._next_shove = self._rng.uniform(self._SHOVE_MIN, self._SHOVE_MAX)
            x = np.arange(self._n, dtype=np.float64)
            x0 = 0.0 if self._rng.random_sample() < 0.5 else self._n - 1.0
            hump = np.exp(-(((x - x0) / max(2.0, self._n * 0.06)) ** 2)) * self._H * 0.8
            self._d += hump - hump.mean()

        # Substeps keep the explicit scheme inside its CFL limit at any dt
        cmax = math.sqrt(self._g * float(self._d.max())) + float(np.abs(self._v).max())
        sub = max(self._SUBSTEPS, math.ceil(dt * cmax / (0.6 * self._dx)))
        sub = min(sub, 80)
        self._nu_k = min(0.25, self._NU * (dt / sub) / (self._dx * self._dx))
        for _ in range(sub):
            self._sim(dt / sub)

        h, w = self._h, self._w
        d, v = self._d, self._v
        # Water climbing a wall fast throws spray up and back over the tank
        for side, i in ((-1, 0), (1, self._n - 1)):
            rate = (float(d[i]) - self._wall_prev[side > 0]) / max(dt, 1e-3)
            self._wall_prev[side > 0] = float(d[i])
            if rate > 12.0 and d[i] - self._H > 2.0:
                x = 1.0 if side < 0 else w - 2.0
                k = self._rng.poisson(min(12.0, (rate - 12.0) * 0.06) * dt * 30)
                self._spray(x, float(h - d[i]), k, -side * 45.0, min(240.0, 50.0 + rate * 3.0))
        # Crests running fast and steep spit a little
        slope = np.abs(np.diff(d))
        speed = np.abs(v[1:-1])
        steep = np.nonzero((slope > 0.9) & (speed > 40))[0]
        if len(steep):
            k = min(len(steep), self._rng.poisson(len(steep) * 0.05 * dt * 30))
            for j in self._rng.choice(steep, k, replace=True):
                self._spray((j + 1) * self._dx, float(h - d[j]), 1, float(v[j + 1]) * 0.6, 90.0)

        # Foam follows fast water and fades
        cv = 0.5 * (np.abs(v[:-1]) + np.abs(v[1:]))
        self._foam = np.maximum(self._foam * math.exp(-dt * 1.5), np.clip((cv - 30) / 90, 0, 1))

        # Spray flies and falls back in
        a = self._pa
        if a.any():
            self._pvy[a] += 420.0 * dt
            self._px[a] += self._pvx[a] * dt
            self._py[a] += self._pvy[a] * dt
            col = np.clip((self._px / self._dx).astype(np.int32), 0, self._n - 1)
            landed = a & (self._pvy > 0) & (self._py >= h - d[col])
            gone = (self._px < 0) | (self._px >= w) | (self._py > h)
            self._pa &= ~(landed | gone)

        # The duck drifts with the current at its spot
        ci = int(np.clip(self._duck_x / self._dx, 0, self._n - 1))
        self._duck_x += float(0.5 * (v[ci] + v[ci + 1])) * 0.35 * dt
        self._duck_x = float(np.clip(self._duck_x, min(12, w / 2), max(w / 2, w - 12)))

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)
        h = self._h
        surf_col = hi * 0.7 + acc * 0.3
        foam_col = hi * 0.9
        caus_col = acc * 0.3 + hi * 0.2
        top = sec * 0.75 + pri * 0.25
        deep = pri * 0.25 + dim * 0.55
        # One colour per (half-px depth step, caustic level, foam level)
        dep = (np.arange(self._n_dq, dtype=np.float32) - self._dq0 + 0.5) * 0.5  # px below surface
        air_f = np.clip(-dep / max(1.0, h * 0.8), 0.0, 1.0)[:, None]
        air = dim * 0.6 * (1 - air_f) + dim * 0.3 * air_f
        dv = np.clip(dep / max(1.0, h * 0.7), 0.0, 1.0)[:, None]
        water = top * (1 - dv) ** 1.5 + deep * (1 - (1 - dv) ** 1.5)
        edge = np.clip(1.0 + dep, 0.0, 1.0)[:, None]
        line = np.clip(1.0 - np.abs(dep - 0.5), 0.0, 1.0)[:, None]
        wet = (dep >= 0).astype(np.float32)[:, None]
        base = air * (1 - edge) + water * edge + line * surf_col * 0.6  # (n_dq, 3)
        cfade = (np.clip(1.0 - dep / 18.0, 0, 1) * (dep >= 0))[:, None, None]
        csum = np.arange(_N_CS, dtype=np.float32) / (_N_CS - 1)  # cx+cy mapped to 0..1
        caus = (np.clip(csum * 2.0 - 1.0, 0.0, 1.0) ** 3)[None, :, None]
        col = base[:, None, :] + caus * cfade * caus_col  # (n_dq, cs, 3)
        ffade = (np.clip(1.0 - dep / 4.0, 0, 1))[:, None, None, None] * wet[:, :, None, None]
        fz = (np.arange(_N_FOAM, dtype=np.float32) / (_N_FOAM - 1))[None, None, :, None] * ffade
        col = col[:, :, None, :]
        col = col + (foam_col - col) * fz * 0.8  # (n_dq, cs, foam, 3)
        self._lut = np.clip(col, 0, 255).astype(np.uint8).reshape(-1, 3)
        self._spray_col = hi * 0.85
        duck_c = {
            "y": (240, 200, 40),
            "o": (240, 120, 30),
            "k": (20, 20, 20),
        }
        self._duck_spr = [compile_sprite(_DUCK, duck_c, shear=s) for s in _SHEARS]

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

        # Surface height per pixel column, interpolated between sim columns
        xc = np.clip(self._xc, 0, self._n - 1)
        surf = h - np.interp(xc, np.arange(self._n), self._d).astype(np.float32)
        # Wind chop on top of the simulated swell
        tm = self._time
        surf += self._chop_a * np.sin(self._chop_x - tm * 2.3) + 0.4 * np.sin(
            self._chop_x * 1.7 + tm * 1.6
        )
        foam = np.interp(xc, np.arange(self._n), self._foam)
        fq = np.clip(foam * (_N_FOAM - 1) + 0.5, 0, _N_FOAM - 1).astype(np.int32)
        # Caustics: two drifting ripple sets; their sum picks the caustic level
        half = (_N_CS - 1) // 2
        cxq = np.rint((np.sin(self._cx_ph + tm * 1.3) + 1.0) * (half / 2)).astype(np.int32)
        cyq = np.rint((np.sin(self._cy_ph - tm * 0.9) + 1.0) * (half / 2)).astype(np.int32)
        colk = cxq * _N_FOAM + fq  # per column
        rowk = cyq * _N_FOAM  # per row
        # Half-px depth step below the surface, offset so it is never negative
        dq = ((self._Y - surf[None, :]) * 2.0 + self._dq0).astype(np.int32)
        np.clip(dq, 0, self._n_dq - 1, out=dq)
        dq *= _N_CS * _N_FOAM
        dq += colk[None, :]
        dq += rowk[:, None]
        frame = np.take(self._lut, dq, axis=0)

        # Spray
        a = self._pa
        if a.any():
            X = self._px[a].astype(np.int32)
            Y = self._py[a].astype(np.int32)
            m = (X >= 0) & (X < w) & (Y >= 0) & (Y < h)
            if m.any():
                X, Y = X[m], Y[m]
                frame[Y, X] = np.minimum(255.0, frame[Y, X] + self._spray_col).astype(np.uint8)

        self._draw_duck(frame, surf)
        return frame

    def _draw_duck(self, frame: np.ndarray, surf: np.ndarray) -> None:
        if self._duck_spr is None:
            return
        w = self._w
        x = min(w - 1, max(0, int(self._duck_x)))
        x0, x1 = max(0, x - 6), min(w - 1, x + 6)
        slope = float(surf[x1] - surf[x0]) / max(1, x1 - x0)
        k = int(np.argmin([abs(s - slope) for s in _SHEARS]))
        y = int(round(float(surf[x]))) - 6  # sits low in the water
        blit_sprite(frame, self._duck_spr[k], x - 5, y)


slosh = _SloshEffect()
