from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

_N_ALPHA = 256  # bird density -> opacity LUT
_N_LOBES = 3


class _BoidsEffect(Effect):
    """A starling murmuration over the reeds at dusk.

    Over a thousand starlings wheel across a sunset sky as one shape-shifting
    cloud. The flock is made of a few morphing lobes (drifting centres,
    breathing radii, a slow tilt, waves rippling through), and each bird
    chases its own spot in its lobe on an underdamped spring, so laggards
    trail in streams and changes ripple through the mass. Every 9-16 s the
    flock regroups (merging into one cloud or splitting), with birds changing
    over at staggered times so they stream between lobes. Every 14-24 s a
    hawk dives through the busiest lobe and the birds burst away around it.
    """

    name = "boids"
    default_palette = "sunset"
    tags = ("nature", "calm", "particle")

    _N = 1300
    _VMAX = 110.0  # px/s at h=64
    _HAWK_MIN = 14.0
    _HAWK_MAX = 24.0
    _HORIZON = 0.80

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ init

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._s = h / 64.0
        rng = np.random.RandomState(1984)
        self._rng = np.random.RandomState(7)
        n = self._N
        self._yh = max(1, int(round(h * self._HORIZON)))
        # Each bird's home spot in its lobe (unit disc, denser in the middle)
        r = rng.random_sample(n) ** 0.7
        a = rng.uniform(0, math.tau, n)
        self._hu = (r * np.cos(a)).astype(np.float32)
        self._hv = (r * np.sin(a)).astype(np.float32)
        self._k = rng.uniform(3.0, 7.5, n).astype(np.float32)  # spring stiffness: laggards trail
        self._lobe = (np.arange(n) % 2).astype(np.int32)
        self._lobe_next = self._lobe.copy()
        self._switch_at = np.zeros(n, dtype=np.float32)
        self._lobe_ph = rng.uniform(0, 100, (_N_LOBES, 6))
        self._next_regroup = 6.0
        self._px = np.zeros(n, dtype=np.float32)
        self._py = np.zeros(n, dtype=np.float32)
        self._time = 0.0
        tx, ty = self._targets()
        self._px[:] = tx
        self._py[:] = ty
        self._vx = np.zeros(n, dtype=np.float32)
        self._vy = np.zeros(n, dtype=np.float32)
        self._flap = rng.uniform(0, math.tau, n).astype(np.float32)
        self._flap_f = rng.uniform(9.0, 13.0, n).astype(np.float32)
        self._hawk = None  # [x, y, vx, vy, flock y]
        self._next_hawk = 9.0
        self._time = 0.0
        self._bake_land(rng)
        for _ in range(90):
            self._step(1 / 30)
        self._time = 0.0
        self._last_t = None
        self._bg_key = None

    def _bake_land(self, rng: np.random.RandomState) -> None:
        h, w, s = self._h, self._w, self._s
        x = np.arange(w, dtype=np.float32)
        yh = self._yh
        Y = np.arange(h, dtype=np.float32)[:, None]
        # Low hills on the far shore, standing on the horizon
        hill = yh - (1.2 + np.sin(x * 0.011 + 1) * 1.0 + np.sin(x * 0.037) * 0.6 + 0.8) * s
        far = np.clip(Y - hill[None, :] + 1.0, 0.0, 1.0) * (Y <= yh + 0.5)
        # Reed bed in the foreground: blades of varying height, some bending
        base = h - 3.0 * s
        blade = rng.random_sample(w) ** 2.2 * 7.0 * s
        clumps = 0.5 + 0.5 * np.sin(x * 0.045 + rng.uniform(0, 6)) * np.sin(x * 0.013)
        reeds = base - blade * (0.4 + 0.8 * clumps)
        near = np.clip(Y - reeds[None, :] + 1.0, 0.0, 1.0)
        self._land = np.maximum(far, near).astype(np.float32)
        self._water = (Y[:, 0] > yh) & (Y[:, 0] < base)

    # ------------------------------------------------------------ simulation

    def _lobes(self, t: float) -> tuple:
        """Centre, radii and tilt of each lobe of the murmuration."""
        w, h, s = self._w, self._h, self._s
        p = self._lobe_ph
        cx = w * (0.5 + 0.36 * np.sin(t * 0.037 + p[:, 0]) + 0.08 * np.sin(t * 0.11 + p[:, 1]))
        cy = h * (0.34 + 0.11 * np.sin(t * 0.19 + p[:, 2]))
        ra = s * (46.0 + 26.0 * np.sin(t * 0.23 + p[:, 3]))
        rb = s * (10.0 + 3.5 * np.sin(t * 0.31 + p[:, 4]))
        tilt = 0.28 * np.sin(t * 0.13 + p[:, 5])
        return cx, cy, ra, rb, tilt

    def _targets(self) -> tuple[np.ndarray, np.ndarray]:
        t = self._time
        cx, cy, ra, rb, tilt = self._lobes(t)
        k = self._lobe
        u, v = self._hu, self._hv
        # Waves run through the flock and fold its edges
        v = v + 0.35 * np.sin(u * 3.1 - t * 2.3) + 0.2 * np.sin(u * 7.0 + t * 1.3)
        u = u + 0.12 * np.sin(v * 4.0 + t * 1.7)
        x = u * ra[k]
        y = v * rb[k]
        c, sn = np.cos(tilt[k]), np.sin(tilt[k])
        return cx[k] + x * c - y * sn, cy[k] + x * sn + y * c

    def _step(self, dt: float) -> None:
        self._time += dt
        s, w, h = self._s, self._w, self._h
        px, py, vx, vy = self._px, self._py, self._vx, self._vy
        rng = self._rng
        n = self._N

        # Every so often the flock regroups: merge into one, or split; birds
        # change over at staggered times so they stream between lobes
        self._next_regroup -= dt
        if self._next_regroup <= 0:
            self._next_regroup = rng.uniform(9.0, 16.0)
            mode = rng.randint(0, 3)
            if mode == 0:
                nxt = np.full(n, rng.randint(0, _N_LOBES), dtype=np.int32)
            elif mode == 1:
                a, b = rng.choice(_N_LOBES, 2, replace=False)
                nxt = np.where(self._hu > rng.uniform(-0.3, 0.3), a, b).astype(np.int32)
            else:
                nxt = (np.floor((self._hu + 1.0) * 1.5).clip(0, 2)).astype(np.int32) % _N_LOBES
            self._lobe_next = nxt
            self._switch_at = (self._time + rng.uniform(0.0, 4.0, n)).astype(np.float32)
        due = (self._switch_at <= self._time) & (self._lobe != self._lobe_next)
        self._lobe[due] = self._lobe_next[due]

        # Each bird chases its spot on an underdamped spring
        tx, ty = self._targets()
        k = self._k
        damp = 2.0 * np.sqrt(k) * 0.55
        ax = k * (tx - px) - damp * vx
        ay = k * (ty - py) - damp * vy
        ax += rng.normal(0, 8.0 * s, n)
        ay += rng.normal(0, 5.0 * s, n)

        # The hawk: everything near it bolts
        self._next_hawk -= dt
        if self._hawk is None and self._next_hawk <= 0:
            big = int(np.argmax(np.bincount(self._lobe, minlength=_N_LOBES)))
            m = self._lobe == big
            cx, cy = float(np.mean(px[m])), float(np.mean(py[m]))
            side = -1.0 if rng.random_sample() < 0.5 else 1.0
            sx = cx - side * 70.0 * s
            sy = -4.0 * s
            d = math.hypot(cx - sx, cy - sy) + 1e-3
            sp = 120.0 * s
            self._hawk = [sx, sy, (cx - sx) / d * sp, (cy - sy) / d * sp, cy]
        if self._hawk is not None:
            hk = self._hawk
            if hk[1] > hk[4]:  # through the flock: pull up and away
                hk[3] -= 260.0 * s * dt
            hk[0] += hk[2] * dt
            hk[1] += hk[3] * dt
            dx = px - hk[0]
            dy = py - hk[1]
            d2 = dx * dx + dy * dy
            r = 26.0 * s
            m = d2 < r * r
            if m.any():
                d = np.sqrt(d2[m]) + 0.5
                f = (1.0 - d / r) * 2600.0 * s / d
                ax[m] += dx[m] * f
                ay[m] += dy[m] * f
            if hk[0] < -30 or hk[0] > w + 30 or (hk[3] < 0 and hk[1] < -8 * s) or hk[1] > h + 10:
                self._hawk = None
                self._next_hawk = rng.uniform(self._HAWK_MIN, self._HAWK_MAX)

        vx += ax * dt
        vy += ay * dt
        sp = np.sqrt(vx * vx + vy * vy) + 1e-6
        lim = np.minimum(1.0, self._VMAX * s * (1.8 if self._hawk else 1.0) / sp)
        vx *= lim
        vy *= lim
        px += vx * dt
        py += vy * dt
        np.clip(px, -20, w + 20, out=px)
        np.clip(py, -10, h, out=py)
        self._flap += self._flap_f * dt
        self._flap %= math.tau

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

        def mix(base, col, f=0.3) -> np.ndarray:
            return np.array(base, dtype=np.float32) * (1 - f) + col * f

        yh = self._yh
        Y = np.arange(h, dtype=np.float32)[:, None]
        X = np.arange(w, dtype=np.float32)[None, :]
        g = np.clip(Y / max(1, yh), 0, 1)
        top = mix((22, 26, 70), dim * 0.5 + sec * 0.5)
        mid = mix((150, 70, 110), pri)
        low = mix((255, 150, 70), acc)
        sky = np.where(
            (g < 0.55)[..., None],
            top + (mid - top) * np.clip(g / 0.55, 0, 1)[..., None] ** 1.3,
            mid + (low - mid) * np.clip((g - 0.55) / 0.45, 0, 1)[..., None] ** 0.9,
        ).astype(np.float32)
        # The sun has just set: a hot glow on the horizon
        sx = w * 0.68
        glow = np.exp(-(((X - sx) / (w * 0.18)) ** 2) - ((Y - yh) / (h * 0.35)) ** 2)
        sky = np.broadcast_to(sky, (h, w, 3)).copy()
        sky += glow[..., None] * mix((255, 200, 120), hi, 0.2) * 0.55
        # Water mirrors the sky above the horizon, darker and streaky
        if self._water.any():
            rows = np.nonzero(self._water)[0]
            for y in rows:
                src = max(0, 2 * yh - y)
                streak = 0.75 + 0.25 * np.sin(X[0] * 0.08 + y * 1.7)
                sky[y] = sky[min(h - 1, src)] * 0.55 * streak[:, None]
        land_col = mix((14, 10, 20), dim, 0.4)
        a = self._land[..., None]
        self._sky = (sky * (1 - a) + land_col * a).astype(np.float32)
        self._bird = mix((16, 12, 22), dim, 0.3)
        self._hawk_col = mix((10, 8, 14), dim, 0.3)
        # Opacity per bird density (a pixel with 1 bird ~ 0.6 opaque)
        dens = np.arange(_N_ALPHA, dtype=np.float32) / 32.0
        self._alpha = (1.0 - np.exp(-dens * 1.6)).astype(np.float32)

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

        # Bilinear splat of the flock; wingbeats make it shimmer
        px, py = self._px, self._py
        wgt = 0.75 + 0.25 * np.sin(self._flap)
        x0 = np.floor(px)
        y0 = np.floor(py)
        fx = px - x0
        fy = py - y0
        xi = x0.astype(np.int32)
        yi = y0.astype(np.int32)
        idx, ws = [], []
        for dy, wy in ((0, 1 - fy), (1, fy)):
            for dx, wx in ((0, 1 - fx), (1, fx)):
                X = xi + dx
                Y = yi + dy
                m = (X >= 0) & (X < w) & (Y >= 0) & (Y < h)
                idx.append((Y * w + X)[m])
                ws.append((wy * wx * wgt)[m])
        dens = np.bincount(np.concatenate(idx), weights=np.concatenate(ws), minlength=h * w)
        q = np.minimum(dens * 32.0, _N_ALPHA - 1).astype(np.int32)
        a = np.take(self._alpha, q).reshape(h, w)
        # Birds behind the reeds are hidden
        a *= 1.0 - self._land
        frame = self._sky - (self._sky - self._bird) * a[..., None]
        self._draw_hawk(frame)
        np.clip(frame, 0, 255, out=frame)
        return frame.astype(np.uint8)

    def _draw_hawk(self, frame: np.ndarray) -> None:
        if self._hawk is None:
            return
        h, w = self._h, self._w
        x, y = self._hawk[0], self._hawk[1]
        ix, iy = int(round(x)), int(round(y))
        flap = math.sin(self._time * 9.0) > 0
        span = max(2, int(round(3 * self._s)))
        pts = [(0, 0), (0, 1)]
        for i in range(1, span + 1):
            dy = -1 if flap and i > span // 2 else 0
            pts += [(-i, dy + (1 if i == 1 else 0)), (i, dy + (1 if i == 1 else 0))]
        for dx, dy in pts:
            xx, yy = ix + dx, iy + dy
            if 0 <= xx < w and 0 <= yy < h:
                frame[yy, xx] = self._hawk_col


boids = _BoidsEffect()
