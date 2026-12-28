from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import blit_sprite, compile_sprite, periodic_noise

_RADII = (1.2, 1.8, 2.5, 3.3, 4.2)  # bubble size classes (px)
_FISH = (
    [
        "  ##   ",
        " ######.",
        "#####o##",
        " ######.",
        "  ##   ",
    ],
    [
        "  ##    ",
        " ######  ",
        "#####o###",
        " ######  ",
        "  ##    ",
    ],
)


def _bubble_kernel(r: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Offsets and (rim, highlight, fill) weights of a shaded bubble of radius r."""
    R = int(math.ceil(r)) + 1
    yy, xx = np.mgrid[-R : R + 1, -R : R + 1].astype(np.float32)
    d = np.sqrt(xx * xx + yy * yy)
    rim = np.clip(1.0 - np.abs(d - r) / 0.8, 0.0, 1.0)
    hl = np.exp(-((xx + 0.4 * r) ** 2 + (yy + 0.45 * r) ** 2) / (0.12 * r * r + 0.35))
    hl *= d < r
    fill = 0.18 * np.clip(r - d, 0.0, 1.0)
    keep = (rim + hl + fill) > 0.03
    return (
        yy[keep].astype(np.int32),
        xx[keep].astype(np.int32),
        np.stack([rim[keep], hl[keep], fill[keep]], axis=1).astype(np.float32),
        np.array(r, dtype=np.float32),
    )


class _BubblesEffect(Effect):
    """An aquarium: bubbles rising through shafts of light.

    Streams of shaded bubbles (bright rim, glinting highlight) rise and wobble
    from vents in the sandy bed and from the sand itself, growing as they rise
    and popping at a shimmering surface. Light shafts sway down through the
    water and kelp sways over the rocks. Every so often a vent burps a big
    burst of bubbles, and now and then a little school of fish swims across.
    """

    name = "bubbles"
    default_palette = "ocean"
    tags = ("particle", "calm", "nature")

    _POOL = 220
    _VENT_RATE = 3.2  # bubbles per vent per second
    _FREE_RATE = 2.5  # stray bubbles from the sand per second
    _BURST_MIN = 7.0
    _BURST_MAX = 13.0
    _N_KELP = 16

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
        self._surface = max(1, int(round(2 * sy)))

        # Sand and rocks
        sand = (
            h - (5.0 * sy) + periodic_noise(rng, w, [(2, 1.6 * sy), (6, 0.9 * sy), (23, 0.4 * sy)])
        )
        top = sand.copy()
        rocks = np.zeros(w, dtype=bool)
        for _ in range(max(1, w // 110)):
            cx = rng.uniform(0, w)
            rw = rng.uniform(10, 26)
            rh = rng.uniform(4, 9) * sy
            xs = np.arange(max(0, int(cx - rw)), min(w, int(cx + rw) + 1))
            prof = sand[xs] - rh * np.sqrt(np.clip(1 - ((xs - cx) / rw) ** 2, 0, 1))
            rocks[xs] |= prof < sand[xs] - 0.5
            top[xs] = np.minimum(top[xs], prof)
        Y = np.arange(h, dtype=np.float32)[:, None]
        self._sand = (Y >= sand[None, :]).astype(np.float32)
        self._rock = ((Y >= top[None, :]) & (Y < sand[None, :]) & rocks[None, :]).astype(np.float32)
        self._bed_top = top
        self._water = (1.0 - self._sand) * (1.0 - self._rock)
        self._grain = rng.random_sample((h, w)).astype(np.float32)

        # Vents on the bed
        nv = max(2, w // 200)
        self._vx = rng.uniform(0.08, 0.92, nv) * w
        self._vy = np.array([top[int(min(w - 1, x))] for x in self._vx], dtype=np.float32)

        # Kelp strands: base x, height, phase, sway speed
        k = self._N_KELP
        self._kx = rng.uniform(0, w, k).astype(np.float32)
        self._kh = (rng.uniform(16, 44, k) * sy).astype(np.float32)
        self._kp = rng.uniform(0, math.tau, k).astype(np.float32)
        self._ks = rng.uniform(0.6, 1.2, k).astype(np.float32)
        self._kb = np.array([sand[int(min(w - 1, x))] for x in self._kx], dtype=np.float32)
        self._kshade = rng.uniform(0.6, 1.0, k).astype(np.float32)

        # Bubble kernels and pool
        self._kernels = [_bubble_kernel(r) for r in _RADII]
        n = self._POOL
        self._bx0 = np.zeros(n, dtype=np.float32)
        self._by = np.zeros(n, dtype=np.float32)
        self._bc = np.zeros(n, dtype=np.int32)  # size class
        self._bgrow = np.zeros(n, dtype=np.float32)  # growth as it rises
        self._bph = np.zeros(n, dtype=np.float32)
        self._balive = np.zeros(n, dtype=bool)
        self._bnext = 0
        # Pop sparkles
        self._sx = np.zeros(64, dtype=np.float32)
        self._sl = np.zeros(64, dtype=np.float32)
        self._snext = 0

        self._fish_spr = None
        self._school: list[list[float]] = []  # x, y, speed, phase, flip
        self._next_school = rng.uniform(8.0, 14.0)
        self._next_burst = rng.uniform(4.0, 7.0)
        self._time = 0.0
        self._last_t = None
        self._bg_key = None
        for _ in range(int(3 * 30)):  # start with bubbles already rising
            self._step(1 / 30)

    # ------------------------------------------------------------ simulation

    def _emit(self, x: np.ndarray, y: np.ndarray, cls: np.ndarray) -> None:
        n = len(x)
        if n == 0:
            return
        slot = (self._bnext + np.arange(n)) % self._POOL
        self._bnext = int((self._bnext + n) % self._POOL)
        self._bx0[slot] = x
        self._by[slot] = y
        self._bc[slot] = cls
        self._bgrow[slot] = 0.0
        self._bph[slot] = self._rng.uniform(0, math.tau, n)
        self._balive[slot] = True

    def _sizes(self, n: int, big: bool = False) -> np.ndarray:
        p = [0.1, 0.15, 0.25, 0.3, 0.2] if big else [0.42, 0.3, 0.17, 0.08, 0.03]
        return self._rng.choice(len(_RADII), n, p=p)

    def _step(self, dt: float) -> None:
        self._time += dt
        rng, w = self._rng, self._w
        for x, y in zip(self._vx, self._vy):
            k = rng.poisson(self._VENT_RATE * dt)
            if k:
                self._emit(
                    np.full(k, x) + rng.normal(0, 1.0, k), np.full(k, y - 1.0), self._sizes(k)
                )
        k = rng.poisson(self._FREE_RATE * dt)
        if k:
            xs = rng.uniform(0, w, k)
            ys = self._bed_top[np.clip(xs.astype(np.int32), 0, w - 1)] - 1.0
            self._emit(xs, ys, self._sizes(k))

        self._next_burst -= dt
        if self._next_burst <= 0:
            self._next_burst = rng.uniform(self._BURST_MIN, self._BURST_MAX)
            i = rng.randint(len(self._vx))
            k = 28
            self._emit(
                self._vx[i] + rng.normal(0, 3.0, k),
                self._vy[i] - rng.uniform(1, 10, k),
                self._sizes(k, big=True),
            )

        a = self._balive
        r = np.array(_RADII, dtype=np.float32)[self._bc]
        self._by[a] -= (10.0 + 7.0 * r[a]) * dt * (1.0 + self._bgrow[a] * 0.3)
        self._bgrow[a] = np.minimum(1.0, self._bgrow[a] + dt * 0.12)
        popped = a & (self._by - r * (1 + 0.25 * self._bgrow) <= self._surface + 0.5)
        if popped.any():
            xs = self._bx0[popped] + 2.0 * np.sin(self._time * 2.3 + self._bph[popped])
            n = len(xs)
            slot = (self._snext + np.arange(n)) % len(self._sx)
            self._snext = int((self._snext + n) % len(self._sx))
            self._sx[slot] = xs
            self._sl[slot] = 0.35
        self._balive &= ~popped
        self._sl = np.maximum(0.0, self._sl - dt)

        for f in self._school:
            f[0] += f[2] * dt
        self._school = [f for f in self._school if -30 < f[0] < w + 30]
        self._next_school -= dt
        if self._next_school <= 0 and not self._school:
            self._next_school = rng.uniform(14.0, 24.0)
            d = 1.0 if rng.random_sample() < 0.5 else -1.0
            y0 = rng.uniform(0.25, 0.6) * self._h
            sp = rng.uniform(28, 42) * d
            for j in range(rng.randint(3, 7)):
                self._school.append(
                    [
                        (-12.0 - j * rng.uniform(9, 15))
                        if d > 0
                        else (w + 12.0 + j * rng.uniform(9, 15)),
                        y0 + rng.uniform(-6, 6),
                        sp * rng.uniform(0.92, 1.08),
                        rng.uniform(0, math.tau),
                        d,
                    ]
                )

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)

        def mix(base, col) -> np.ndarray:  # fixed scene colour, 20% palette tint
            return np.array(base, dtype=np.float32) * 0.8 + col * 0.2

        f = (np.arange(h, dtype=np.float32) / max(1, h - 1))[:, None]
        shallow = pri * 0.32 + dim * 0.4
        deep = dim * 0.45
        sand_c = mix((70, 62, 44), sec)
        rock_c = mix((24, 26, 30), dim)
        bg = np.empty((3, h, w), dtype=np.float32)
        for c in range(3):
            water = shallow[c] * (1 - f) + deep[c] * f
            sand = sand_c[c] * (0.55 + 0.45 * self._grain) * (0.6 + 0.4 * f)
            bg[c] = water * self._water + sand * self._sand + rock_c[c] * self._rock
        bg[:, : self._surface] *= 0.35  # air above the waterline
        self._bg = bg
        self._shaft_col = (sec * 0.5 + hi * 0.5) * 0.16
        self._surf_col = sec * 0.4 + hi * 0.4
        self._rim_col = acc * 0.3 + hi * 0.55
        self._hl_col = hi
        self._fill_col = sec * 0.6
        self._kelp_col = [mix((34, 100, 44), pri), mix((60, 135, 58), sec)]
        fish_c = {"#": tuple(acc * 0.75 + hi * 0.1), ".": tuple(acc * 0.5), "o": (10, 10, 20)}
        self._fish_spr = [
            [compile_sprite(a, fish_c) for a in _FISH],
            [compile_sprite([r[::-1] for r in a], fish_c) for a in _FISH],
        ]

    # ------------------------------------------------------------------ draw

    def _draw_shafts(self, out: np.ndarray) -> None:
        h, w = self._h, self._w
        slope = 0.35
        L = w + int(h * slope) + 2
        q = np.arange(L, dtype=np.float32)
        t = self._time
        prof = np.sin(q * 0.021 + t * 0.15) * np.sin(q * 0.047 - t * 0.11) + np.sin(
            q * 0.009 + t * 0.05
        )
        prof = np.clip(prof - 0.35, 0.0, None) ** 1.5
        Y = np.arange(h)[:, None]
        idx = np.arange(w)[None, :] + (Y * slope).astype(np.int32)
        shaft = np.take(prof.astype(np.float32), idx) * (1.0 - Y / h)[...] * self._water
        for c in range(3):
            out[c] += shaft * self._shaft_col[c]
        # Shimmering waterline
        s = self._surface
        if s < h:
            row = 0.6 + 0.4 * np.sin(np.arange(w) * 0.11 + t * 2.0) * np.sin(
                np.arange(w) * 0.037 - t
            )
            for c in range(3):
                out[c, s] += row * self._surf_col[c]

    def _draw_kelp(self, out: np.ndarray) -> None:
        h, w = self._h, self._w
        n = int(self._kh.max()) + 1
        j = np.arange(n, dtype=np.float32)[:, None]  # rows up the strand
        rel = j / self._kh[None, :]
        sway = np.sin(self._time * self._ks + self._kp - j * 0.12) * (rel**1.3) * 5.0
        x = (self._kx[None, :] + sway).astype(np.int32)
        y = (self._kb[None, :] - j).astype(np.int32)
        m = (rel <= 1.0) & (x >= 0) & (x < w - 1) & (y >= 0) & (y < h)
        shade = np.broadcast_to(self._kshade[None, :], m.shape)[m]
        tone = (1.0 - rel * 0.5)[m]
        for side, col in ((0, self._kelp_col[0]), (1, self._kelp_col[1])):
            flat = y[m] * w + x[m] + side
            for c in range(3):
                out[c].ravel()[flat] = col[c] * shade * tone

    def _draw_bubbles(self, out: np.ndarray) -> None:
        h, w = self._h, self._w
        a = np.nonzero(self._balive)[0]
        if len(a) == 0:
            return
        xs = self._bx0[a] + 2.0 * np.sin(self._time * 2.3 + self._bph[a]) * (1 + self._bgrow[a])
        ys = self._by[a]
        flats, ws = [], []
        for ci, (ky, kx, kw, _r) in enumerate(self._kernels):
            sel = self._bc[a] == ci
            if not sel.any():
                continue
            bx = xs[sel].astype(np.int32)[:, None] + kx[None, :]
            by = ys[sel].astype(np.int32)[:, None] + ky[None, :]
            m = (bx >= 0) & (bx < w) & (by > self._surface) & (by < h)
            flats.append((by * w + bx)[m])
            ws.append(np.broadcast_to(kw[None, :, :], m.shape + (3,))[m])
        if not flats:
            return
        flat = np.concatenate(flats)
        wt = np.concatenate(ws)  # (n, 3): rim, highlight, fill
        for c in range(3):
            v = (
                wt[:, 0] * self._rim_col[c]
                + wt[:, 1] * self._hl_col[c]
                + wt[:, 2] * self._fill_col[c]
            )
            splat = np.bincount(flat, weights=v * 0.7, minlength=h * w).reshape(h, w)
            out[c] += np.minimum(splat, 190.0)  # overlapping bubbles don't fuse into a white blob

        # Pops: a brief sparkle on the waterline
        live = self._sl > 0
        if live.any():
            px = self._sx[live].astype(np.int32)
            m = (px >= 1) & (px < w - 1)
            a2 = (self._sl[live][m] / 0.35) * 0.9
            s = min(h - 1, self._surface)
            for dx in (-1, 0, 1):
                for c in range(3):
                    np.add.at(
                        out[c, s], px[m] + dx, a2 * self._hl_col[c] * (1.0 if dx == 0 else 0.4)
                    )

    def _draw_fish(self, out: np.ndarray) -> None:
        if not self._school or self._fish_spr is None:
            return
        frame = np.ascontiguousarray(out.transpose(1, 2, 0))
        for x, y, _sp, ph, d in self._school:
            wiggle = int(self._time * 6.0 + ph) % 2
            spr = self._fish_spr[0 if d > 0 else 1][wiggle]
            yy = y + 2.0 * math.sin(self._time * 1.3 + ph)
            blit_sprite(frame, spr, int(x) - 4, int(yy) - 2)
        out[:] = frame.transpose(2, 0, 1)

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
        self._draw_shafts(out)
        self._draw_kelp(out)
        self._draw_fish(out)
        self._draw_bubbles(out)
        np.clip(out, 0, 255, out=out)
        return np.ascontiguousarray(out.astype(np.uint8).transpose(1, 2, 0))


bubbles = _BubblesEffect()
