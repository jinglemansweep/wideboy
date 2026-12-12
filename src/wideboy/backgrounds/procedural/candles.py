"""Candles: a row of candles on a glossy table, with realistic flames and candlelight.

Clusters of pillar candles (with wax drips) and tall tapers in brass holders stand
among pine sprigs, holly and baubles. Each flame is an anti-aliased teardrop field
(blue base, white-yellow core, orange tip) that flickers, stretches and bends in the
air. The flames light the whole scene: wall, table, greenery and the candles
themselves, with a subsurface glow in the wax near each wick and a reflection in the
table. Every so often a draught runs along the row, bending each flame in turn and
sometimes blowing one out; a wisp of smoke curls up from the glowing wick until it
relights.
"""

from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

_WAX = [
    (236, 226, 204),  # ivory
    (200, 34, 40),  # deep red
    (226, 186, 90),  # gold
    (40, 110, 64),  # forest green
    (244, 238, 228),  # white
]
_FLAME_OUTER_LO = np.array([255, 176, 70], dtype=np.float32)  # luminous zone, low
_FLAME_OUTER_HI = np.array([255, 104, 28], dtype=np.float32)  # toward the tip
_FLAME_CORE = np.array([255, 246, 214], dtype=np.float32)
_FLAME_BLUE = np.array([70, 100, 255], dtype=np.float32)

# Particle kinds
_SMOKE, _SPARK = 0, 1

# Flame sample grid: pixel offsets around the wick tip, 2x2 supersampled
_OX = np.arange(-6, 7, dtype=np.float32)
_OY = np.arange(-16, 2, dtype=np.float32)
_L_MAX = 15.0  # longest flame that fits the sample box
# Flattened pixel layout (1, P), sampled at pixel centres; the soft edge ramp in the
# flame field does the anti-aliasing
_PIX_X = np.tile(_OX, len(_OY))  # (P,)
_PIX_Y = np.repeat(_OY, len(_OX))  # (P,)
_SAMP_X = (_PIX_X + 0.5)[None, :].astype(np.float32)
_SAMP_Y = (_PIX_Y + 0.5)[None, :].astype(np.float32)


def _smoothstep(a: float, b: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3 - 2 * t)


class _CandlesEffect(Effect):
    name = "candles"
    default_palette = "sunset"
    tags = ("festive", "calm")

    _MAX_PARTICLES = 400
    _GUST_GAP = (8.0, 15.0)
    _GUST_SPEED = 170.0
    # Candlelight falloff as a sum of separable Gaussians: (sigma_x, sigma_y, weight)
    _LIGHT = ((7.0, 6.0, 0.75), (26.0, 20.0, 0.3))

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        world = np.random.RandomState(1608)
        self._rng = np.random.RandomState(5)
        self._time = 0.0
        self._bg_key = None
        self._T = T = min(h - 1, max(2, int(round(h * 0.84))))  # table line

        # Candle layout: clusters of 2-4 separated by greenery
        cands = []
        x = 10 + int(world.randint(0, 10))
        greens = []
        max_body = max(3, T - 20)
        while x < w - 14:
            for _ in range(int(world.randint(2, 4))):
                taper = world.rand() < 0.3
                if taper:
                    cw = 3
                    holder = 5
                    body = int(world.uniform(0.55, 1.0) * max(3, max_body - holder))
                else:
                    cw = int(world.choice([9, 11, 13]))
                    holder = 0
                    body = int(world.uniform(0.25, 0.85) * max_body)
                body = max(3, body)
                cx0 = x
                if cx0 + max(cw, 9) >= w - 2:
                    break
                off = (9 - cw) // 2 if taper else 0
                bx0 = cx0 + off
                top = T - holder - body
                cands.append(
                    {
                        "x0": bx0,
                        "x1": bx0 + cw,
                        "top": top,
                        "body": body,
                        "holder": holder,
                        "hx0": cx0,
                        "taper": taper,
                        "wax": int(world.randint(0, len(_WAX))),
                        "wick_x": bx0 + cw // 2,
                        "L": float(
                            world.uniform(8.5, 10.0) if taper else world.uniform(10.0, 13.0)
                        ),
                        "R": float(1.9 if taper else world.uniform(2.3, 2.7)),
                        "ph": world.uniform(0, math.tau, 3),
                        "fr": world.uniform(0.8, 1.25, 3),
                        "noise": 0.0,
                        "lit": 1.0,
                        "out_t": 0.0,
                        "flare": 0.0,
                        "drips": [
                            (int(world.randint(0, cw)), int(world.randint(2, 7)))
                            for _ in range(0 if taper else int(world.randint(1, 4)))
                        ],
                    }
                )
                x = cx0 + max(cw, 9) + int(world.randint(3, 7))
            gx0 = x
            x += int(world.randint(48, 80))
            greens.append((gx0, min(w, x - 2)))
        self._cands = cands
        self._greens = greens

        # Per-candle state as arrays so the frame never loops over candles
        n = len(cands)
        self._n = n
        self._wick_x = np.array([c["wick_x"] for c in cands], dtype=np.float32)
        self._wick_y = np.array([c["top"] - 2 for c in cands], dtype=np.float32)
        self._L0 = np.array([c["L"] for c in cands], dtype=np.float32)
        self._R0 = np.array([c["R"] for c in cands], dtype=np.float32)
        self._ph = np.array([c["ph"] for c in cands], dtype=np.float32).reshape(n, 3)
        self._fr = np.array([c["fr"] for c in cands], dtype=np.float32).reshape(n, 3)
        self._noise = np.zeros(n, dtype=np.float32)
        self._lit = np.ones(n, dtype=np.float32)
        self._flare = np.zeros(n, dtype=np.float32)
        self._out_t = np.zeros(n, dtype=np.float32)
        self._relight = np.zeros(n, dtype=np.float32)
        self._ys = np.arange(h, dtype=np.float32)
        # Horizontal light profiles are fixed per candle (the light doesn't follow the
        # flame's few-pixel bend), so only the vertical profiles change per frame.
        xs = np.arange(w, dtype=np.float32)
        dx2 = (xs[None, :] - (self._wick_x + 0.5)[:, None]) ** 2 * -0.5
        # Exponents clamped so far tails stay out of float32 denormals (slow matmul)
        self._gx = np.ascontiguousarray(
            np.concatenate(
                [np.exp(np.maximum(dx2 / (sx * sx), -20)) for sx, _, _ in self._LIGHT], 0
            ).astype(np.float32)
        )

        self._gust_x: float | None = None
        self._gust_dir = 1
        self._gust_timer = 4.0
        self._gust_victim = -1
        self._sputter_timer = 3.0

        m = self._MAX_PARTICLES
        self._p_x = np.zeros(m, dtype=np.float32)
        self._p_y = np.zeros(m, dtype=np.float32)
        self._p_vx = np.zeros(m, dtype=np.float32)
        self._p_vy = np.zeros(m, dtype=np.float32)
        self._p_life = np.zeros(m, dtype=np.float32)
        self._p_max = np.ones(m, dtype=np.float32)
        self._p_kind = np.zeros(m, dtype=np.int32)
        self._p_ph = np.zeros(m, dtype=np.float32)
        self._p_cursor = 0

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w, T = self._h, self._w, self._T
        world = np.random.RandomState(31)

        def mix(base, col, k=0.2) -> np.ndarray:
            return np.array(base, dtype=np.float32) * (1 - k) + np.array(col, dtype=np.float32) * k

        alb = np.zeros((h, w, 3), dtype=np.float32)
        ys = np.arange(h, dtype=np.float32)[:, None]
        xs = np.arange(w)
        # Wall: warm plaster with faint mottling; table: dark polished wood
        wall = mix((120, 92, 78), palette.dim, 0.25)
        mott = 0.94 + 0.06 * np.sin(xs * 0.045)[None, :] * (0.7 + 0.3 * np.sin(ys * 0.21))
        alb[:T] = wall * mott[:T, :, None]
        wood = mix((92, 50, 28), palette.primary, 0.1)
        grain = 0.85 + 0.15 * np.sin(xs * 0.05 + np.sin(xs * 0.011) * 3)[None, :]
        alb[T:] = wood * grain[..., None]
        if T < h:
            alb[T] = wood * 1.5  # front edge catches the light

        def put(x, y, c):
            if 0 <= x < w and 0 <= y < h:
                alb[y, x] = c

        # Greenery between clusters: pine sprigs, holly, baubles
        needle = mix((34, 92, 46), palette.secondary, 0.12)
        holly = mix((24, 100, 44), palette.secondary, 0.08)
        berry = mix((220, 30, 40), palette.accent, 0.15)
        self._baubles = []
        for gx0, gx1 in self._greens:
            if gx1 - gx0 < 6:
                continue
            for _ in range(3):  # sprigs lying along the table, angled up
                sx = world.uniform(gx0, gx1)
                ln = world.uniform(10, 18)
                ang = world.uniform(-0.45, 0.45)
                for i in range(int(ln)):
                    px = sx + (i - ln / 2) * math.cos(ang)
                    py = T - 2 - abs(i - ln / 2) * 0.25 - (i * math.sin(ang)) * 0.4
                    put(int(px), int(py), needle * 0.6)
                    for s in (-1, 1):
                        for j in (1, 2):
                            shade = 0.8 + 0.4 * (j == 2)
                            put(int(px + j * 0.6), int(py + s * j), needle * shade)
            for _ in range(2):  # holly leaves and berries
                hx, hy = int(world.uniform(gx0 + 3, gx1 - 3)), T - 3
                for dx, dy in (
                    (-3, 0),
                    (-2, -1),
                    (-1, -1),
                    (-2, 1),
                    (1, -1),
                    (2, -1),
                    (3, 0),
                    (2, 1),
                ):
                    put(hx + dx, hy + dy, holly)
                put(hx - 2, hy, holly * 1.3)
                put(hx + 2, hy, holly * 1.3)
                for dx, dy in ((0, -1), (-1, 0), (0, 0), (1, 0)):
                    put(hx + dx, hy + dy - 1, berry)
            bx = int(world.uniform(gx0 + 4, max(gx0 + 5, gx1 - 4)))
            br = int(world.randint(2, 4))
            bc = [(230, 180, 60), (200, 30, 50), (190, 196, 210)][int(world.randint(0, 3))]
            bc = mix(bc, palette.highlight, 0.15)
            cy = T - br - 1
            for yy in range(-br, br + 1):
                for xx in range(-br, br + 1):
                    d = math.hypot(xx, yy)
                    if d <= br + 0.3:
                        put(bx + xx, cy + yy, bc * (1.1 - 0.5 * d / (br + 0.3) + 0.2 * (xx < 0)))
            put(bx, cy - br - 1, (170, 150, 90))
            self._baubles.append((bx - 1, cy - 1))
        bb = [(x, y) for x, y in self._baubles if 0 <= x < w and 0 <= y < h]
        self._bb_x = np.array([b[0] for b in bb], dtype=np.int32)
        self._bb_y = np.array([b[1] for b in bb], dtype=np.int32)

        # Candles: cylinder shading, rims, drips, holders, wicks
        brass = mix((200, 150, 60), palette.highlight, 0.1)
        sss = np.zeros((h, w, 3), dtype=np.float32)
        for c in self._cands:
            x0, x1, top = c["x0"], c["x1"], c["top"]
            cw = x1 - x0
            wax = mix(_WAX[c["wax"]], palette.primary, 0.12)
            u = (np.arange(cw, dtype=np.float32) - (cw - 1) / 2) / max(1.0, cw / 2)
            cyl = (0.5 + 0.5 * np.sqrt(np.clip(1 - u * u, 0, 1)))[:, None]
            yb = top + c["body"]
            for y in range(max(0, top), min(h, yb)):
                xa, xb = max(0, x0), min(w, x1)
                if xb > xa:
                    alb[y, xa:xb] = wax[None, :] * cyl[xa - x0 : xb - x0]
            if not c["taper"]:
                for xx in range(x0 + 1, x1 - 1):  # melted pool: bright rim, slightly sunken
                    put(xx, top, wax * 0.78)
                put(x0, top, wax * 1.1)
                put(x1 - 1, top, wax * 0.9)
                for dx, ln in c["drips"]:
                    for yy in range(ln):
                        put(x0 + dx, top + 1 + yy, wax * 1.08)
                    put(x0 + dx, top + 1 + ln, wax * 0.85)
            else:
                hx0 = c["hx0"]
                for xx in range(hx0, hx0 + 9):  # dish
                    put(xx, T - 1, brass * (0.7 + 0.3 * math.sin((xx - hx0) * 0.5)))
                for xx in range(hx0 + 1, hx0 + 8):
                    put(xx, T - 2, brass * 0.9)
                for yy in range(T - c["holder"], T - 2):  # stem + cup
                    put(hx0 + 4, yy, brass)
                for xx in range(x0 - 1, x1 + 1):
                    put(xx, T - c["holder"], brass * 1.15)
            for yy in (top - 1, top - 2):
                put(c["wick_x"], yy, (30, 24, 20))
            # Subsurface glow profile for the top of the candle
            depth = np.arange(min(8, c["body"]), dtype=np.float32)
            prof = np.exp(-depth / 2.6)[:, None] * cyl[:, 0][None, :]
            y0, y1 = top + 1, min(h, top + 1 + len(depth))
            xa, xb = max(0, x0), min(w, x1)
            if y1 > max(0, y0) and xb > xa:
                glow = prof[..., None] * wax * np.array([1.0, 0.75, 0.5], dtype=np.float32)
                sss[max(0, y0) : y1, xa:xb] = glow[max(0, y0) - y0 : y1 - y0, xa - x0 : xb - x0]

        self._alb = alb
        alb_p = np.ascontiguousarray(alb.transpose(2, 0, 1))
        self._amb = mix((24, 22, 30), palette.dim, 0.2) / 255.0
        self._warm = mix((1.0, 0.64, 0.32), np.array(palette.highlight) / 255.0, 0.12) * 1.9
        self._halo_col = mix((255, 150, 60), palette.highlight, 0.1)
        self._smoke_col = mix((150, 145, 150), palette.dim, 0.15)
        # Wax near a lit wick glows from within: translucency rides on the light map
        sss_p = sss.transpose(2, 0, 1) * 1.1
        self._alb_warm = (alb_p * self._warm[:, None, None] + sss_p).astype(np.float32)
        self._alb_amb = (alb_p * self._amb[:, None, None]).astype(np.float32)
        self._halo_p = (self._halo_col * 0.12)[:, None, None].astype(np.float32)

    # -------------------------------------------------------------- particles

    def _emit(self, x, y, vx, vy, life, kind) -> None:
        n = len(np.atleast_1d(life))
        idx = (self._p_cursor + np.arange(n)) % self._MAX_PARTICLES
        self._p_cursor = int((self._p_cursor + n) % self._MAX_PARTICLES)
        self._p_x[idx] = x
        self._p_y[idx] = y
        self._p_vx[idx] = vx
        self._p_vy[idx] = vy
        self._p_life[idx] = life
        self._p_max[idx] = life
        self._p_kind[idx] = kind
        self._p_ph[idx] = self._rng.uniform(0, math.tau, n)

    def _update_particles(self, dt: float) -> None:
        alive = self._p_life > 0
        if not alive.any():
            return
        smoke = alive & (self._p_kind == _SMOKE)
        spark = alive & (self._p_kind == _SPARK)
        if smoke.any():
            age = self._p_max[smoke] - self._p_life[smoke]
            curl = np.sin(self._time * 2.2 + self._p_ph[smoke] + self._p_y[smoke] * 0.35)
            self._p_vx[smoke] = curl * (2 + 5 * age) + self._wind * 6
            self._p_vy[smoke] = self._p_vy[smoke] * (1 - min(1.0, 0.4 * dt))
        if spark.any():
            self._p_vy[spark] += 40 * dt
        self._p_x[alive] += self._p_vx[alive] * dt
        self._p_y[alive] += self._p_vy[alive] * dt
        self._p_life[alive] -= dt

    def _draw_particles(self, frame: np.ndarray) -> None:
        idx = np.flatnonzero(self._p_life > 0)
        if not len(idx):
            return
        h, w = self._h, self._w
        a = self._p_life[idx] / self._p_max[idx]
        x = self._p_x[idx].astype(np.int32)
        y = self._p_y[idx].astype(np.int32)
        m = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        kind = self._p_kind[idx]
        sm = m & (kind == _SMOKE)
        if sm.any():
            al = (0.32 * a[sm] * np.minimum(1.0, (1 - a[sm]) * 6))[:, None]
            frame[y[sm], x[sm]] = frame[y[sm], x[sm]] * (1 - al) + self._smoke_col * al
        sp = m & (kind == _SPARK)
        if sp.any():
            np.add.at(frame, (y[sp], x[sp]), np.array([255, 200, 90], np.float32) * a[sp, None])

    # ------------------------------------------------------------- simulation

    def _step(self, dt: float) -> None:
        self._time += dt
        t = self._time
        rng = self._rng
        n = self._n
        # Ambient air movement: slow, mostly tiny
        self._wind = 0.35 * math.sin(t * 0.31) + 0.25 * math.sin(t * 0.83 + 1.3)

        # Draught travelling along the row
        if self._gust_x is None:
            self._gust_timer -= dt
            if self._gust_timer <= 0 and n:
                self._gust_dir = 1 if rng.rand() < 0.5 else -1
                self._gust_x = -60.0 if self._gust_dir > 0 else self._w + 60.0
                lit = np.flatnonzero(self._lit >= 1.0)
                self._gust_victim = int(rng.choice(lit)) if len(lit) and rng.rand() < 0.45 else -1
        else:
            self._gust_x += self._gust_dir * self._GUST_SPEED * dt
            v = self._gust_victim
            if v >= 0 and (self._gust_x - self._wick_x[v]) * self._gust_dir > 6:
                self._lit[v] = 0.0
                self._out_t[v] = 0.0
                self._relight[v] = float(rng.uniform(3.5, 6.5))
                self._gust_victim = -1
            if not -80 <= self._gust_x <= self._w + 80:
                self._gust_x = None
                self._gust_timer = float(rng.uniform(*self._GUST_GAP))

        # Random sputter
        self._sputter_timer -= dt
        if self._sputter_timer <= 0 and n:
            self._sputter_timer = float(rng.uniform(2.5, 6.0))
            i = int(rng.randint(0, n))
            if self._lit[i] >= 1.0:
                self._flare[i] = 1.0
                self._emit(
                    self._wick_x[i] + 0.5,
                    self._wick_y[i] - 3,
                    rng.uniform(-12, 12, 2),
                    rng.uniform(-30, -15, 2),
                    rng.uniform(0.3, 0.6, 2),
                    _SPARK,
                )

        # Ornstein-Uhlenbeck flicker noise, flare decay
        self._noise += -self._noise * 3.0 * dt + rng.normal(0, 0.55, n).astype(
            np.float32
        ) * math.sqrt(dt)
        np.maximum(self._flare - dt * 2.5, 0, out=self._flare)

        # Snuffed candles: smoke from the dying wick, then relight
        for i in np.flatnonzero(self._lit < 1.0):
            self._out_t[i] += dt
            if self._out_t[i] < 1.8 and rng.rand() < dt * 30:
                self._emit(
                    self._wick_x[i] + 0.5 + rng.uniform(-0.3, 0.3),
                    self._wick_y[i] - 1,
                    0.0,
                    float(rng.uniform(-11, -7)),
                    float(rng.uniform(1.8, 3.0)),
                    _SMOKE,
                )
            if self._out_t[i] > self._relight[i]:
                self._lit[i] = min(1.0, self._lit[i] + dt * 1.8)
                if self._lit[i] >= 1.0:
                    self._flare[i] = 0.6
        self._update_particles(dt)

    # ----------------------------------------------------------------- render

    def _flame_params(self):
        """Per-candle flame length, radius, bend and brightness for this frame."""
        t = self._time
        ph, fr = self._ph, self._fr
        flick = (
            0.06 * np.sin(t * 9.0 * fr[:, 0] + ph[:, 0])
            + 0.04 * np.sin(t * 15.7 * fr[:, 1] + ph[:, 1])
            + 0.12 * self._noise
        )
        if self._gust_x is not None:
            d = (self._wick_x - self._gust_x) / 45.0
            gust = np.exp(-d * d) * self._gust_dir
        else:
            gust = np.zeros_like(flick)
        ag = np.abs(gust)
        lit, flare = self._lit, self._flare
        grow = lit**0.7
        L = np.minimum(_L_MAX, self._L0 * (1 + flick + 0.25 * flare - 0.18 * ag) * grow)
        R = self._R0 * (1 + 0.5 * flick + 0.2 * flare) * (0.6 + 0.4 * grow)
        bend = np.clip(
            self._wind
            + 0.35 * np.sin(t * 2.1 * fr[:, 2] + ph[:, 2])
            + 0.8 * self._noise
            + 4.5 * gust * (1 + 0.4 * np.sin(t * 23 + ph[:, 0])),
            -5.5,
            5.5,
        )
        bright = lit * (1 + 0.8 * flick + 0.35 * flare - 0.15 * ag)
        f32 = np.float32
        return L.astype(f32), R.astype(f32), bend.astype(f32), bright.astype(f32)

    def _light_map(self, cy, wts) -> np.ndarray:
        """Candlelight from every flame: separable Gaussian sum as one small matmul."""
        dy2 = (self._ys[:, None] - cy[None, :]) ** 2 * -0.5  # (h, n)
        gy = np.concatenate(
            [np.exp(np.maximum(dy2 / (sy * sy), -20)) * (wt * wts) for _, sy, wt in self._LIGHT],
            1,
        ).astype(np.float32)
        return gy @ self._gx

    def _draw_flames(self, frame: np.ndarray, L, R, bend, bright) -> None:
        h, w = self._h, self._w
        on = np.flatnonzero(L > 0.8)
        if not len(on):
            return
        wx = self._wick_x[on]
        wy = self._wick_y[on]
        Ls, Rs, Bs, Br = L[on], R[on], bend[on], bright[on]
        # Samples (n, 1, P) relative to the wick pixel's top-left corner
        n_ = (slice(None), None, None)
        v = (0.6 - _SAMP_Y[None]) / Ls[n_]  # 0 at the flame base above the wick, 1 at the tip
        vc = np.clip(v, 0, None)
        dx = np.abs(_SAMP_X[None] - (0.5 + Bs[n_] * vc * vc))
        rv = np.where(v < 0.3, np.clip(v + 0.06, 0, None) / 0.36, np.clip((1 - v) / 0.7, 0, None))
        r = Rs[n_] * np.sqrt(np.clip(rv, 0, 1))
        inside = np.clip((r - dx) * (1 / 0.9) + 0.5, 0, 1)
        rel = dx / np.maximum(r, 1e-3)
        core = np.clip(1 - rel, 0, 1) * _smoothstep(0.06, 0.2, v) * (1 - _smoothstep(0.45, 0.8, v))
        blue = (1 - _smoothstep(0.0, 0.16, v)) * np.clip(rel * 1.4 - 0.3, 0, 1) * 0.7
        a = inside * (1 - _smoothstep(0.7, 1.02, v)) * (v > -0.08)
        # Colour is linear in these fields: average them per pixel, then colour once
        a1 = a * (1 - core)
        a1 *= 1 - blue
        f_lo = a1.mean(axis=1)
        f_hi = (a1 * np.minimum(vc, 1)).mean(axis=1)
        f_core = (a * core * (1 - blue)).mean(axis=1)
        f_blue = (a * blue).mean(axis=1)
        gain = np.minimum(1.25, Br)[:, None, None]
        rgb = (
            f_lo[..., None] * _FLAME_OUTER_LO
            + f_hi[..., None] * (_FLAME_OUTER_HI - _FLAME_OUTER_LO)
            + f_core[..., None] * _FLAME_CORE
            + f_blue[..., None] * _FLAME_BLUE
        ) * gain  # (n, P, 3)
        px = wx.astype(np.int32)[:, None] + _PIX_X.astype(np.int32)[None, :]
        py = wy.astype(np.int32)[:, None] + _PIX_Y.astype(np.int32)[None, :]
        m = (px >= 0) & (px < w) & (py >= 0) & (py < h) & (f_lo + f_core + f_blue > 0.004)
        np.add.at(frame, (py[m], px[m]), rgb[m])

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
        T = self._T
        L, R, bend, bright = self._flame_params()

        # Candlelight map from every flame, centred a little above each wick
        light = self._light_map(self._wick_y - L * 0.35, np.maximum(bright, 0))

        # Shade in planar (3, h, w) layout: long inner loops instead of 3-wide ones
        planar = self._alb_warm * light[None]
        planar += self._alb_amb
        # Air glow around the flames: strongest where the light is
        planar += (light * light)[None] * self._halo_p
        frame = planar.transpose(1, 2, 0)

        # Glowing ember on snuffed wicks
        for i in np.flatnonzero((self._lit < 1.0) & (self._out_t < 2.5)):
            ex, ey = int(self._wick_x[i]), int(self._wick_y[i])
            if 0 <= ex < w and 0 <= ey < h:
                fade = max(0.0, 1 - float(self._out_t[i]) / 2.5)
                frame[ey, ex] += np.array([255, 90, 20], np.float32) * fade

        # Bauble glints catch the nearby light
        if len(self._bb_x):
            gl = np.minimum(1.0, light[self._bb_y, self._bb_x] * 0.9) * 255
            frame[self._bb_y, self._bb_x] += gl[:, None]

        self._draw_particles(frame)
        self._draw_flames(frame, L, R, bend, bright)

        # Glossy table: fading mirror of what stands on it
        rows = h - T - 1
        if rows > 0 and T - rows >= 0:
            src = frame[T - rows : T][::-1]
            fade = (0.28 * (1 - np.arange(rows, dtype=np.float32) / (rows + 2)))[:, None, None]
            frame[T + 1 :] += src * fade
        np.clip(planar, 0, 255, out=planar)
        # (h, w, 3) view of planar data; make_surface copies any strides
        return planar.astype(np.uint8).transpose(1, 2, 0)


candles = _CandlesEffect()
