from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import box_blur, periodic_noise


class _AuroraEffect(Effect):
    """Aurora curtains over a pine forest at night.

    Three curtains hang from meandering lower edges: a sharp bright hem fading
    up into a taller, softer glow of a second colour, combed into vertical rays
    that drift and flicker. Folds where a curtain turns towards the viewer glow
    brighter. Stars twinkle behind and a dark treeline stands in front. Every
    so often a substorm rolls along one curtain, brightening it and setting
    its rays racing, and the odd shooting star crosses the sky.
    """

    name = "aurora"
    default_palette = "neon"
    tags = ("nature", "calm", "dark")

    # (base height of the hem as a fraction of h, curtain height in px at h=64,
    #  meander amplitude, ray drift px/s, brightness)
    _CURTAINS = (
        (0.40, 26.0, 5.0, 9.0, 0.85),
        (0.47, 20.0, 4.0, -14.0, 1.0),
        (0.30, 16.0, 3.5, 6.0, 0.6),
    )
    _STORM_MIN = 9.0
    _STORM_MAX = 16.0
    _STORM_LEN = 5.0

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
        k = len(self._CURTAINS)

        self._X = np.arange(w, dtype=np.float32)
        self._Y = np.arange(h, dtype=np.float32)[:, None]

        # Ray combs: spiky noise strips that scroll sideways under each curtain
        self._L = w * 2
        combs = []
        for _ in range(2 * k):
            r = rng.random_sample(self._L).astype(np.float32) ** 2.2
            r = box_blur(r[None, :], 1)[0]
            combs.append(r / max(1e-6, float(r.max())))
        self._combs = np.stack(combs)
        self._xi = np.arange(w, dtype=np.int64)

        # Vertical profiles per curtain, tabulated in half-pixel steps of the
        # distance from the hem: [hem colour weight, top colour weight]
        self._nd = int(4 * h) + 2
        self._off = int(2 * h)  # table index of the hem itself
        dd = (np.arange(self._nd, dtype=np.float32) - self._off) * 0.5  # +: below hem
        lows, highs = [], []
        for _, height, *_ in self._CURTAINS:
            hgt = height * sy
            up = np.clip(-dd, 0, None)
            below = np.exp(-np.clip(dd, 0, None) * 1.3)
            hem = np.where(dd >= 0, below, np.exp(-up / (0.13 * hgt)))
            top = np.where(dd >= 0, below * 0.3, np.exp(-(((up - 0.55 * hgt) / (0.38 * hgt)) ** 2)))
            fade = np.clip(1.0 - up / (1.15 * hgt), 0.0, 1.0)
            lows.append(hem * fade)
            highs.append(top * 0.75 * fade)
        self._prof_lo = np.concatenate(lows).astype(np.float32)
        self._prof_hi = np.concatenate(highs).astype(np.float32)

        # Meander phases and slow brightness patches along each curtain
        self._mph = rng.uniform(0, math.tau, (k, 3)).astype(np.float32)
        self._patch = np.stack(
            [
                periodic_noise(rng, w, [(1, 0.5), (2, 0.35), (5, 0.2)]).astype(np.float32)
                for _ in range(k)
            ]
        )
        self._ray_off = rng.uniform(0, self._L, 2 * k)
        self._patch_off = rng.uniform(0, w, k)
        self._patch_vel = np.array([4.0, -6.0, 3.0])[:k] * (w / 768.0)

        # Stars, the treeline and a cold ground
        n = max(10, int(w * h / 330))
        self._sx = rng.randint(0, w, n)
        self._sy = rng.randint(0, max(1, int(h * 0.75)), n)
        self._sb = rng.uniform(0.15, 1.0, n).astype(np.float32) ** 1.5
        self._sp = rng.uniform(0, math.tau, n).astype(np.float32)
        self._ss = rng.uniform(0.8, 3.0, n).astype(np.float32)
        ridge = h - (2.5 + 3.0 * sy) + periodic_noise(rng, w, [(2, 1.6 * sy), (7, 0.8 * sy)])
        tree_top = ridge.copy()
        x = 0
        while x < w:
            th = rng.uniform(5.0, 15.0) * sy
            half = max(1.5, th * rng.uniform(0.18, 0.28))
            cx = x + rng.uniform(0, 4)
            xs = np.arange(max(0, int(cx - half)), min(w, int(cx + half) + 1))
            prof = ridge[xs] - th * np.clip(1.0 - np.abs(xs - cx) / half, 0, 1)
            # Ragged branch tiers
            prof += (np.abs(xs - cx) % 3 == 0) * 0.8 * sy
            tree_top[xs] = np.minimum(tree_top[xs], prof)
            x += int(rng.uniform(2, 9) if rng.random_sample() < 0.8 else rng.uniform(14, 40))
        self._ground = (self._Y >= tree_top[None, :]).astype(np.float32)
        self._open = 1.0 - self._ground

        self._storm_k = -1
        self._storm_t = 0.0
        self._next_storm = rng.uniform(4.0, 7.0)
        self._storm_x = 0.0
        self._streak = None  # shooting star: [x, y, vx, vy, life]
        self._next_streak = rng.uniform(5.0, 12.0)
        self._time = 0.0
        self._last_t = None
        self._bg_key = None

    # ------------------------------------------------------------ simulation

    def _step(self, dt: float) -> None:
        self._time += dt
        storm_speed = np.ones(len(self._CURTAINS))
        if self._storm_k >= 0:
            self._storm_t += dt
            if self._storm_t >= self._STORM_LEN:
                self._storm_k = -1
            else:
                storm_speed[self._storm_k] = 1.0 + 5.0 * self._storm_env()
        for i, c in enumerate(self._CURTAINS):
            drift = c[3] * storm_speed[i]
            self._ray_off[2 * i] += drift * dt
            self._ray_off[2 * i + 1] -= drift * 0.6 * dt
        self._ray_off %= self._L
        self._patch_off = (self._patch_off + self._patch_vel * dt) % self._w
        self._mph += dt * np.array([0.11, -0.07, 0.23], dtype=np.float32)

        self._next_storm -= dt
        if self._next_storm <= 0:
            self._next_storm = self._rng.uniform(self._STORM_MIN, self._STORM_MAX)
            self._storm_k = int(self._rng.randint(len(self._CURTAINS)))
            self._storm_t = 0.0
            self._storm_x = float(self._rng.uniform(0, self._w))

        if self._streak is not None:
            s = self._streak
            s[0] += s[2] * dt
            s[1] += s[3] * dt
            s[4] -= dt
            if s[4] <= 0:
                self._streak = None
        self._next_streak -= dt
        if self._next_streak <= 0:
            self._next_streak = self._rng.uniform(8.0, 20.0)
            d = 1 if self._rng.random_sample() < 0.5 else -1
            self._streak = [
                float(self._rng.uniform(0.1, 0.9) * self._w),
                float(self._rng.uniform(0.05, 0.3) * self._h),
                d * float(self._rng.uniform(220, 320)),
                float(self._rng.uniform(25, 50)),
                0.55,
            ]

    def _storm_env(self) -> float:
        p = self._storm_t / self._STORM_LEN
        return math.sin(math.pi * min(1.0, p)) ** 2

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

        # Night sky (planar 3,h,w), a little lighter towards the horizon
        f = (np.arange(h, dtype=np.float32) / max(1, h - 1))[:, None]
        top = dim * 0.25
        horizon = dim * 0.38 + pri * 0.02
        sky = np.empty((3, h, w), dtype=np.float32)
        tree = dim * 0.12
        for c in range(3):
            sky[c] = (top[c] * (1 - f) + horizon[c] * f) * self._open + tree[c] * self._ground
        self._bg = sky
        self._hem_col = (pri * 0.85 + hi * 0.15) * 1.25
        self._top_col = (sec * 0.8 + acc * 0.2) * 1.3
        self._star_col = hi * 0.8 + acc * 0.2
        self._streak_col = hi

    # ------------------------------------------------------------------ draw

    def _curtains(self) -> tuple[np.ndarray, np.ndarray]:
        """Hem and top glow intensities (h, w) summed over the curtains."""
        h, w = self._h, self._w
        X, Y = self._X, self._Y
        lo = np.zeros((h, w), dtype=np.float32)
        hi = np.zeros((h, w), dtype=np.float32)
        sy = h / 64.0
        env = self._storm_env() if self._storm_k >= 0 else 0.0
        for i, (base, _hgt, amp, _drift, bright) in enumerate(self._CURTAINS):
            p = self._mph[i]
            hem = (
                base * h
                + amp * sy * np.sin(X * (math.tau * 3 / w) + p[0])
                + amp * sy * 0.6 * np.sin(X * (math.tau * 7 / w) + p[1])
                + amp * sy * 0.25 * np.sin(X * (math.tau * 17 / w) + p[2])
                + amp * sy * 0.12 * np.sin(X * (math.tau * 41 / w) - p[0] * 3.0)
            )
            # Folds face the viewer where the hem runs steep: brighter there
            slope = np.abs(np.diff(hem, append=hem[-1:]))
            fold = 0.7 + 0.9 * np.minimum(slope, 1.2)
            o1, o2 = self._ray_off[2 * i], self._ray_off[2 * i + 1]
            ray1 = self._combs[2 * i][(self._xi + int(o1)) % self._L]
            ray2 = self._combs[2 * i + 1][(self._xi + int(o2)) % self._L]
            rays = 0.06 + 1.1 * ray1 * (0.5 + 0.5 * ray2)
            hem = hem + ray1 * (2.5 * sy)  # bright rays reach lower: a ragged hem
            pn = self._patch[i][(self._xi + int(self._patch_off[i])) % w]
            patch = np.clip(0.2 + 1.25 * pn, 0.0, 1.0)  # curtains drift in and out
            a = rays * fold * patch * bright
            if i == self._storm_k:
                surge = np.exp(-(((X - self._storm_x) / (w * 0.18)) ** 2))
                a = a * (1.0 + env * (0.8 + 1.6 * surge))
            d = Y - hem[None, :]
            di = (d * 2.0).astype(np.int32) + self._off
            np.clip(di, 0, self._nd - 1, out=di)
            di += i * self._nd
            lo += np.take(self._prof_lo, di) * a
            hi += np.take(self._prof_hi, di) * a
        return lo * self._open, hi * self._open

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

        lo, hi = self._curtains()
        out = np.empty((3, h, w), dtype=np.float32)
        for c in range(3):
            out[c] = self._bg[c] + lo * self._hem_col[c] + hi * self._top_col[c]

        # Stars behind the aurora (hidden by trees)
        tw = self._sb * (0.55 + 0.45 * np.sin(self._time * self._ss + self._sp))
        tw *= self._open[self._sy, self._sx]
        for c in range(3):
            out[c][self._sy, self._sx] += tw * self._star_col[c]

        if self._streak is not None:
            x, y, vx, vy, life = self._streak
            n = 14
            f = np.linspace(0.0, 1.0, n, dtype=np.float32)
            px = (x - vx * 0.05 * f).astype(np.int32)
            py = (y - vy * 0.05 * f).astype(np.int32)
            m = (px >= 0) & (px < w) & (py >= 0) & (py < h)
            if m.any():
                a = (1.0 - f[m]) * min(1.0, life * 4.0) * self._open[py[m], px[m]]
                for c in range(3):
                    out[c][py[m], px[m]] += a * self._streak_col[c]

        np.clip(out, 0, 255, out=out)
        return np.ascontiguousarray(out.astype(np.uint8).transpose(1, 2, 0))


aurora = _AuroraEffect()
