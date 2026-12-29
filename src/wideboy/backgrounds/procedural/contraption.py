from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import add_kernel, glow_kernel

# Module geometry is in design units: a 64 px tall panel. _Pen scales by h / 64.
_RY = 38.0  # port rail surface: every module takes and gives a marble here
_PY = _RY - 3.0  # marble centre on a rail
_FY = 58.0  # bench top
_MR = 2.4  # marble radius

# Particle kinds and per-kind physics (index by kind)
_DUST, _SMOKE, _CONF, _SPARK = range(4)
_ADDITIVE = np.array([False, False, False, True])
_GRAVITY = np.array([8.0, -14.0, 24.0, 70.0], dtype=np.float32)
_DRAG = np.array([3.0, 1.6, 2.6, 1.4], dtype=np.float32)
_ALPHA = np.array([0.5, 0.55, 1.0, 1.0], dtype=np.float32)
# Particle colour slots (see _build_bg): dust, smoke, 4 confetti, spark, fire
_C_DUST, _C_SMOKE, _C_CONF, _C_SPARK, _C_FIRE = 0, 1, 2, 6, 7

_GK = 8  # pre-rotated gear frames per tooth
_GEAR_CACHE: dict[tuple[int, int], list[tuple[np.ndarray, np.ndarray]]] = {}


def _mix(base: tuple[float, float, float], col, k: float = 0.2) -> np.ndarray:
    return np.array(base, dtype=np.float32) * (1 - k) + np.array(col, dtype=np.float32) * k


def _bright(col) -> np.ndarray:
    """Palette colour pushed to full brightness (so muted palettes still glow)."""
    c = np.array(col, dtype=np.float32)
    return c / max(1.0, float(c.max())) * 255.0


def _clamp(s: float) -> float:
    return 0.0 if s < 0.0 else (1.0 if s > 1.0 else s)


def _ease(s: float, e: int) -> float:
    s = _clamp(s)
    if e == 1:  # accelerate (falling, rolling downhill)
        return s * s
    if e == 2:  # decelerate
        return 1.0 - (1.0 - s) ** 2
    if e == 3:
        return s * s * (3.0 - 2.0 * s)
    return s


def _ramp(t: float, t0: float, t1: float, a: float, b: float, e: int = 0) -> float:
    return a + (b - a) * _ease((t - t0) / (t1 - t0), e)


def _kf(t: float, keys) -> tuple[float, float]:
    """Piecewise path: keys are (t, x, y, ease of the segment ending here)."""
    k = keys[0]
    if t <= k[0]:
        return k[1], k[2]
    for a, b in zip(keys, keys[1:]):
        if t <= b[0]:
            s = _ease((t - a[0]) / (b[0] - a[0]), b[3]) if b[0] > a[0] else 1.0
            return a[1] + (b[1] - a[1]) * s, a[2] + (b[2] - a[2]) * s
    k = keys[-1]
    return k[1], k[2]


def _arc(t: float, t0: float, t1: float, p0, p1, hgt: float) -> tuple[float, float]:
    s = _clamp((t - t0) / (t1 - t0))
    return p0[0] + (p1[0] - p0[0]) * s, p0[1] + (p1[1] - p0[1]) * s - 4 * hgt * s * (1 - s)


def _rot(x: float, y: float, a: float) -> tuple[float, float]:
    c, s = math.cos(a), math.sin(a)
    return x * c - y * s, x * s + y * c


def _gear_masks(r2: int, teeth: int) -> list[tuple[np.ndarray, np.ndarray]]:
    key = (r2, teeth)
    if key in _GEAR_CACHE:
        return _GEAR_CACHE[key]
    r = r2 / 2.0
    n = int(math.ceil(r)) + 1
    g = np.arange(-n, n + 1, dtype=np.float32)
    yy, xx = np.meshgrid(g, g, indexing="ij")
    d = np.hypot(xx, yy)
    th = np.arctan2(yy, xx)
    hole = d <= max(0.8, 0.26 * r)
    out = []
    for k in range(_GK):
        ph = k / _GK * math.tau / teeth
        body = (d <= 0.74 * r) | ((d <= r + 0.3) & (np.cos(teeth * (th - ph)) > -0.15))
        out.append((body & ~hole, hole))
    _GEAR_CACHE[key] = out
    return out


class _Pen:
    """Draws design-unit shapes into an (h, w, 3) array, offset ox px, clipped."""

    __slots__ = ("a", "u", "w", "h", "ox")

    def __init__(self, a: np.ndarray, u: float, ox: int = 0) -> None:
        self.a = a
        self.u = u
        self.h, self.w = a.shape[:2]
        self.ox = ox

    def rect(self, x0: float, y0: float, x1: float, y1: float, col) -> None:
        u = self.u
        X0 = int(round(self.ox + x0 * u))
        X1 = max(X0 + 1, int(round(self.ox + x1 * u)))
        Y0 = int(round(y0 * u))
        Y1 = max(Y0 + 1, int(round(y1 * u)))
        X0, X1 = max(0, X0), min(self.w, X1)
        Y0, Y1 = max(0, Y0), min(self.h, Y1)
        if X1 > X0 and Y1 > Y0:
            self.a[Y0:Y1, X0:X1] = col

    def dot(self, x: float, y: float, col) -> None:
        X = int(round(self.ox + x * self.u))
        Y = int(round(y * self.u))
        if 0 <= X < self.w and 0 <= Y < self.h:
            self.a[Y, X] = col

    def seg(self, x0: float, y0: float, x1: float, y1: float, col) -> None:
        u = self.u
        X0, X1 = self.ox + x0 * u, self.ox + x1 * u
        Y0, Y1 = y0 * u, y1 * u
        n = int(min(2000.0, max(abs(X1 - X0), abs(Y1 - Y0)))) + 2
        xs = np.rint(np.linspace(X0, X1, n)).astype(np.int32)
        ys = np.rint(np.linspace(Y0, Y1, n)).astype(np.int32)
        m = (xs >= 0) & (xs < self.w) & (ys >= 0) & (ys < self.h)
        if m.any():
            self.a[ys[m], xs[m]] = col

    def rail(self, x0: float, y0: float, x1: float, y1: float, col, dark) -> None:
        self.seg(x0, y0 + 1, x1, y1 + 1, dark)
        self.seg(x0, y0, x1, y1, col)

    def ellipse(self, cx: float, cy: float, rx: float, ry: float, col) -> None:
        u = self.u
        CX, CY = self.ox + cx * u, cy * u
        RX, RY = max(0.5, rx * u), max(0.5, ry * u)
        X0, X1 = max(0, int(math.floor(CX - RX))), min(self.w, int(math.ceil(CX + RX)) + 1)
        Y0, Y1 = max(0, int(math.floor(CY - RY))), min(self.h, int(math.ceil(CY + RY)) + 1)
        if X1 <= X0 or Y1 <= Y0:
            return
        xs = (np.arange(X0, X1, dtype=np.float32) - CX) / RX
        ys = (np.arange(Y0, Y1, dtype=np.float32) - CY) / RY
        m = ys[:, None] ** 2 + xs[None, :] ** 2 <= 1.08
        self.a[Y0:Y1, X0:X1][m] = col

    def disc(self, cx: float, cy: float, r: float, col) -> None:
        self.ellipse(cx, cy, r, r, col)

    def box(self, cx: float, cy: float, hw: float, hh: float, ang: float, col) -> None:
        """Rectangle of half-size (hw, hh) rotated by ang (clockwise on screen)."""
        u = self.u
        CX, CY, HW, HH = self.ox + cx * u, cy * u, max(0.5, hw * u), max(0.5, hh * u)
        c, s = math.cos(ang), math.sin(ang)
        ex = abs(HW * c) + abs(HH * s)
        ey = abs(HW * s) + abs(HH * c)
        X0, X1 = max(0, int(math.floor(CX - ex))), min(self.w, int(math.ceil(CX + ex)) + 1)
        Y0, Y1 = max(0, int(math.floor(CY - ey))), min(self.h, int(math.ceil(CY + ey)) + 1)
        if X1 <= X0 or Y1 <= Y0:
            return
        dx = (np.arange(X0, X1, dtype=np.float32) - CX)[None, :]
        dy = (np.arange(Y0, Y1, dtype=np.float32) - CY)[:, None]
        lu = dx * c + dy * s
        lv = dy * c - dx * s
        m = (np.abs(lu) <= HW + 0.25) & (np.abs(lv) <= HH + 0.25)
        self.a[Y0:Y1, X0:X1][m] = col

    def gear(self, cx: float, cy: float, r: float, teeth: int, phase: float, col, hole) -> None:
        u = self.u
        r2 = max(4, int(round(r * u * 2)))
        masks = _gear_masks(r2, teeth)
        k = int(round(phase / (math.tau / teeth) * _GK)) % _GK
        body, holem = masks[k]
        n = body.shape[0] // 2
        X, Y = int(round(self.ox + cx * u)) - n, int(round(cy * u)) - n
        a0, b0 = max(0, -X), max(0, -Y)
        a1, b1 = min(body.shape[1], self.w - X), min(body.shape[0], self.h - Y)
        if a1 <= a0 or b1 <= b0:
            return
        sub = self.a[Y + b0 : Y + b1, X + a0 : X + a1]
        np.copyto(sub, col, where=body[b0:b1, a0:a1, None])
        np.copyto(sub, hole, where=holem[b0:b1, a0:a1, None])

    def wheel(self, cx: float, cy: float, r: float, phase: float, col, dark) -> None:
        self.disc(cx, cy, r, col)
        self.disc(cx, cy, r * 0.62, dark)
        for k in range(2):
            dx, dy = (
                math.cos(phase + k * math.pi / 2) * r * 0.8,
                math.sin(phase + k * math.pi / 2) * r * 0.8,
            )
            self.seg(cx - dx, cy - dy, cx + dx, cy + dy, col)

    def stamp(self, spr, cx: float, cy: float) -> None:
        dy, dx, cs = spr
        X = int(round(self.ox + cx * self.u))
        Y = int(round(cy * self.u))
        ys, xs = dy + Y, dx + X
        m = (xs >= 0) & (xs < self.w) & (ys >= 0) & (ys < self.h)
        if m.any():
            self.a[ys[m], xs[m]] = cs[m]


# ---------------------------------------------------------------- gizmos
#
# Each gizmo takes the marble at (0, _PY) and hands one on at (mw, _PY) when its
# local time tau reaches D. tau < 0 means waiting. draw() must depend only on
# tau, so the ready and spent states can be baked. Gizmos that keep moving after
# D (a swinging cradle) set `settle` to the extra time.


class _Mod:
    mw = 100.0
    D = 2.0
    settle = 0.0
    events: tuple = ()

    def __init__(self, rng: np.random.RandomState) -> None:
        pass

    def bake(self, p: _Pen, C: dict) -> None:
        pass

    def draw(self, p: _Pen, tau: float, C: dict, marble) -> None:
        pass

    def tick(self, fx: _ContraptionEffect, x0: float, t0: float, t1: float) -> None:
        pass


class _Elevator(_Mod):
    """Bucket elevator up the left, then down three zigzag ramps."""

    mw = 92.0
    D = 5.6
    events = ((3.5, "clack", 82.0, 19.0), (4.6, "clack", 35.0, 30.0))
    _R = ((25, 9, 76, 14), (88, 19, 40, 24), (30, 30, 92, 38))
    _KEYS = (
        (0.0, 0.0, _PY, 0),
        (0.4, 19.0, _PY, 0),
        (2.0, 19.0, 5.0, 3),
        (2.2, 27.0, 6.2, 2),
        (3.3, 76.0, 11.0, 1),
        (3.5, 82.0, 16.6, 1),
        (4.4, 40.0, 21.0, 1),
        (4.6, 35.0, 27.65, 1),
        (5.6, 92.0, _PY, 1),
    )

    def bake(self, p, C):
        p.rail(0, _RY, 16, _RY, C["rail"], C["rail_dk"])
        p.rect(8, _RY + 1, 9, _FY, C["post"])
        for x in (72, 86, 60):
            p.rect(x, 14, x + 1, _FY, C["post"])
        p.rect(14, 1, 15, _FY, C["metal_dk"])
        p.rect(23, 1, 24, _FY, C["metal_dk"])
        p.seg(17, 3, 17, 52, C["dark"])
        p.seg(21, 3, 21, 52, C["dark"])
        for x0, y0, x1, y1 in self._R:
            p.rail(x0, y0, x1, y1, C["rail"], C["rail_dk"])

    def _lift(self, tau: float) -> float:
        return _ramp(tau, 0.4, 2.0, _RY, 8.0, 3)

    def draw(self, p, tau, C, marble):
        y_lift = self._lift(max(0.0, tau))
        ph = (y_lift - 8.0) / 2.5
        p.wheel(19, 3, 2.6, ph, C["metal"], C["metal_dk"])
        p.wheel(19, 52, 2.6, ph, C["metal"], C["metal_dk"])
        for k in range(4):
            y = 5.0 + (y_lift - 5.0 + k * 12.0) % 47.0
            p.rect(16, y, 22, y + 1, C["wood"])
            p.rect(16, y - 2, 17, y, C["wood"])
            p.rect(21, y - 2, 22, y, C["wood"])
        if 0 <= tau < self.D:
            p.stamp(marble, *_kf(tau, self._KEYS))


class _Dominoes(_Mod):
    """A row of dominoes topples; the last knocks a marble off the shelf."""

    _SP, _H, _T, _X0 = 8.0, 13.0, 3.0, 26.0

    def __init__(self, rng):
        self.n = int(rng.randint(7, 10))
        self.last = self._X0 + (self.n - 1) * self._SP + self._T
        self.ex = self.last + self._H + _MR + 0.5
        self.mw = self.ex + 16.0
        self.t_hit = 0.55 + (self.n - 1) * 0.2 + 0.25
        self.D = self.t_hit + 0.6
        self.events = ((self.t_hit, "clack", self.ex - 2, _RY - 2),)
        self.a0 = math.asin((self._SP - self._T) / self._H)
        self.cols = rng.randint(0, 3, self.n)

    def bake(self, p, C):
        p.rail(0, _RY, self.mw, _RY, C["rail"], C["rail_dk"])
        for x in (12, self.mw * 0.5, self.mw - 10):
            p.rect(x, _RY + 1, x + 1, _FY, C["post"])

    def draw(self, p, tau, C, marble):
        n, H, T = self.n, self._H, self._T
        own = []
        for i in range(n):
            target = 1.48 if i == n - 1 else self.a0
            own.append(target * _ease((tau - 0.55 - i * 0.2) / 0.25, 1))
        ang = list(own)
        for i in range(n - 2, -1, -1):
            ang[i] = own[i] + 0.5 * ang[i + 1] * (own[i] / self.a0)
        dom = (C["domino"], C["domino_a"], C["domino_b"])
        for i in range(n):
            px, a = self._X0 + i * self._SP + T, ang[i]
            ox, oy = _rot(-T / 2, -H / 2, a)
            p.box(px + ox, _RY + oy, T / 2, H / 2, a, dom[self.cols[i]])
            for f in (0.27, 0.73):
                ox, oy = _rot(-T / 2, -H * f, a)
                p.dot(px + ox, _RY + oy, C["dark"])
        if tau >= 0:
            p.stamp(marble, *_kf(tau, ((0, 0, _PY, 0), (0.55, self._X0 - _MR - 0.3, _PY, 0))))
        if tau < self.D:
            x = _ramp(tau, self.t_hit, self.D, self.ex, self.mw, 2)
            p.stamp(marble, x, _PY)


class _Seesaw(_Mod):
    """The marble drops on a seesaw, flinging another into a funnel."""

    mw = 114.0
    D = 2.7
    events = ((0.86, "clack", 26.0, 57.0), (1.9, "clack", 98.0, 14.0))
    _P, _TH, _D = (44.0, 52.0), 0.3, 17.0

    def _theta(self, tau: float) -> float:
        return _ramp(tau, 0.72, 0.86, self._TH, -self._TH, 1)

    def _on(self, d: float, th: float) -> tuple[float, float]:
        px, py = self._P
        return px + d * math.cos(th) + 3 * math.sin(th), py + d * math.sin(th) - 3 * math.cos(th)

    def bake(self, p, C):
        p.rail(0, _RY, 22, _RY, C["rail"], C["rail_dk"])
        p.rect(10, _RY + 1, 11, _FY, C["post"])
        px, py = self._P
        p.seg(px - 4, _FY, px, py, C["metal_dk"])
        p.seg(px + 4, _FY, px, py, C["metal_dk"])
        p.seg(90, 10, 96, 17, C["metal"])
        p.seg(106, 10, 100, 17, C["metal"])
        p.rect(96, 17, 97, 32, C["metal"])
        p.rect(100, 17, 101, 32, C["metal"])
        p.rect(105, 11, 106, _RY, C["post"])
        p.rail(94, _RY, self.mw, _RY, C["rail"], C["rail_dk"])

    def draw(self, p, tau, C, marble):
        t = max(0.0, tau)
        th = self._theta(t)
        px, py = self._P
        p.box(px, py, 20, 0.9, th, C["wood"])
        for d in (-19.5, 19.5):
            ex, ey = _rot(d, -1.2, th)
            p.box(px + ex, py + ey, 0.6, 1.3, th, C["wood"])
        p.dot(px, py, C["chrome"])
        if tau >= 0:
            if tau < 0.72:
                land = self._on(-self._D, self._TH)
                pos = _kf(tau, ((0, 0, _PY, 0), (0.5, 23, _PY, 0), (0.72, *land, 1)))
            else:
                pos = self._on(-self._D, th)
            p.stamp(marble, *pos)
        if tau < self.D:
            if t < 0.86:
                pos = self._on(self._D, th)
            elif t < 1.9:
                pos = _arc(t, 0.86, 1.9, self._on(self._D, -self._TH), (98.0, 14.0), 25.0)
            else:
                pos = _kf(t, ((1.9, 98, 14, 0), (2.25, 98, _PY, 1), (self.D, self.mw, _PY, 0)))
            p.stamp(marble, *pos)


class _Pulley(_Mod):
    """The marble sinks a bucket, whose rope lifts a gate."""

    mw = 96.0
    D = 2.2
    events = ((1.7, "clunk", 26.0, 57.0),)

    def _by(self, tau: float) -> float:
        return _ramp(tau, 0.75, 1.7, 39.0, 50.0, 1)

    def bake(self, p, C):
        p.rail(0, _RY, 18, _RY, C["rail"], C["rail_dk"])
        p.rect(9, _RY + 1, 10, _FY, C["post"])
        p.rect(22, 0, 80, 1.5, C["metal_dk"])
        p.rect(49, 1, 50.5, _FY, C["post"])
        p.seg(29, 1, 29, 6, C["metal_dk"])
        p.seg(71, 1, 71, 6, C["metal_dk"])
        p.rect(72, 10, 72.8, _RY, C["metal_dk"])
        p.rect(76.2, 10, 77, _RY, C["metal_dk"])
        p.rail(60, _RY, self.mw, _RY, C["rail"], C["rail_dk"])
        p.rect(86, _RY + 1, 87, _FY, C["post"])

    def draw(self, p, tau, C, marble):
        t = max(0.0, tau)
        by = self._by(t)
        lift = by - 39.0
        gy = 26.0 - lift
        p.seg(26, by - 2, 26, 6, C["rope"])
        p.seg(29, 3, 71, 3, C["rope"])
        p.seg(74, 6, 74, gy, C["rope"])
        p.wheel(29, 6, 3.0, lift / 3.0, C["metal"], C["metal_dk"])
        p.wheel(71, 6, 3.0, lift / 3.0, C["metal"], C["metal_dk"])
        p.rect(73, gy, 76, gy + 12, C["wood"])
        p.rect(73, gy, 76, gy + 1, C["chrome"])
        if tau >= 0:
            if tau < 0.62:
                pos = _kf(tau, ((0, 0, _PY, 0), (0.45, 20, _PY, 0), (0.62, 26, by + 3.6, 1)))
            else:
                pos = (26.0, by + 3.6)
            p.stamp(marble, *pos)
        p.seg(22, by, 26, by - 2, C["metal_dk"])
        p.seg(30, by, 26, by - 2, C["metal_dk"])
        p.rect(21.5, by, 22.5, by + 7, C["metal"])
        p.rect(29.5, by, 30.5, by + 7, C["metal"])
        p.rect(21.5, by + 6, 30.5, by + 7, C["metal"])
        if tau < self.D:
            p.stamp(marble, _ramp(t, 1.45, self.D, 70.5, self.mw, 1), _PY)


class _Cradle(_Mod):
    """The marble strikes a Newton's cradle; the far ball knocks the next one on."""

    mw = 92.0
    D = 1.25
    settle = 14.0
    events = ((0.5, "clack", 31.0, 35.0), (0.9, "clack", 28.0, 57.0))
    _L, _BR, _A, _TH = 22.0, 3.2, 0.5, 0.42

    def bake(self, p, C):
        p.rail(0, _RY, 26, _RY, C["rail"], C["rail_dk"])
        p.rect(12, _RY + 1, 13, _FY, C["post"])
        p.rect(47.5, 13, 48.5, _FY, C["metal_dk"])
        p.rect(30, 11, 67, 13, C["metal"])
        p.rect(30, 11, 67, 11.6, C["chrome"])
        p.rect(40, 55, 56, _FY, C["metal_dk"])
        p.rect(23, 51, 24, _FY, C["wood"])
        p.rect(32, 51, 33, _FY, C["wood"])
        p.rail(64, _RY, self.mw, _RY, C["rail"], C["rail_dk"])
        p.rect(82, _RY + 1, 83, _FY, C["post"])

    def draw(self, p, tau, C, marble):
        s = min(40.0, max(0.0, tau - 0.5))
        th = [0.0] * 5
        if tau > 0.5:
            n = int(s / self._TH)
            amp = self._A * math.exp(-0.22 * s)
            a = amp * math.sin(math.pi * (s - n * self._TH) / self._TH)
            if n % 2 == 0:
                th[4] = a
            else:
                th[0] = -a
        for i in range(5):
            x = 34.0 + 7.0 * i
            bx, by = x + self._L * math.sin(th[i]), 13 + self._L * math.cos(th[i])
            p.seg(x, 13, bx, by, C["rope"])
            p.disc(bx, by, self._BR, C["chrome"])
            p.dot(bx - 1, by - 1, C["glint"])
        if tau >= 0:
            p.stamp(
                marble,
                *_kf(
                    tau,
                    ((0, 0, _PY, 0), (0.5, 28.4, _PY, 0), (0.6, 28.8, _PY, 0), (0.9, 28, 54.6, 1)),
                ),
            )
        if tau < self.D:
            p.stamp(marble, _ramp(tau, 0.52, self.D, 67.6, self.mw, 2), _PY)


class _Bell(_Mod):
    """The marble trips a pin, dropping a hammer onto a bell."""

    mw = 100.0
    D = 2.0
    settle = 3.5
    events = ((1.15, "ding", 72.0, 21.0), (1.22, "spark", 89.0, 37.0))
    _PIV = (52.0, 6.0)
    _HL = 24.0

    def _theta(self, t: float) -> float:
        if t < 1.15:
            return _ramp(t, 0.7, 1.15, -1.25, 0.476, 1)
        if t < 1.5:
            return _ramp(t, 1.15, 1.5, 0.476, -0.35, 2)
        s = t - 1.5
        return -0.35 * math.exp(-2.0 * s) * math.cos(math.tau * s)

    def bake(self, p, C):
        p.rail(0, _RY, 34, _RY, C["rail"], C["rail_dk"])
        p.rect(12, _RY + 1, 13, _FY, C["post"])
        p.rect(44, 2, 90, 3.5, C["metal_dk"])
        p.rect(43.5, 2, 45, _FY, C["post"])
        p.seg(72, 3, 72, 13, C["metal_dk"])
        p.seg(52, 3, 52, 6, C["metal_dk"])
        p.rail(78, _RY, self.mw, _RY, C["rail"], C["rail_dk"])
        p.rect(88, _RY + 1, 91, _RY + 4, C["box"])
        p.rect(94, _RY + 1, 95, _FY, C["post"])

    def draw(self, p, tau, C, marble):
        t = max(0.0, tau)
        phi = _ramp(t, 0.6, 0.72, 0.0, 0.9, 1)
        tx, ty = 33.5 + 7 * math.sin(phi), 37 - 7 * math.cos(phi)
        p.seg(33.5, 37, tx, ty, C["metal"])
        th = self._theta(t)
        px, py = self._PIV
        hx, hy = px + self._HL * math.sin(th), py + self._HL * math.cos(th)
        if t < 0.7:
            p.seg(tx, ty, hx, hy, C["rope"])
        p.seg(px, py, hx, hy, C["wood"])
        p.box(hx, hy, 3.4, 2.2, -th, C["iron"])
        p.dot(px, py, C["chrome"])
        wob = 1.6 * math.exp(-2.5 * (t - 1.15)) * math.sin(30 * (t - 1.15)) if t > 1.15 else 0.0
        bx = 72.0 + wob
        p.disc(bx, 19, 5.5, C["bell"])
        p.rect(bx - 6, 19, bx + 6, 25, C["bell"])
        p.rect(bx - 3.5, 16, bx - 2.5, 24, C["bell_hi"])
        p.rect(bx - 7, 24, bx + 7, 25.5, C["bell_dk"])
        p.dot(bx, 13.4, C["bell_hi"])
        sy = _ramp(t, 1.2, 1.32, 31.0, 38.0, 0)
        if sy < 37.9:
            p.rect(88.5, sy, 90, 38, C["metal"])
        if tau >= 0:
            p.stamp(marble, *_kf(tau, ((0, 0, _PY, 0), (0.6, 30.3, _PY, 0))))
        if tau < self.D:
            p.stamp(marble, _ramp(t, 1.3, self.D, 86.0, self.mw, 1), _PY)


class _Balloon(_Mod):
    """A lever flicks a dart into a balloon; its basket drops a marble out."""

    mw = 104.0
    D = 2.1
    events = ((1.05, "pop", 70.0, 11.0), (1.35, "clack", 70.0, 38.0))
    _P, _TH = (42.0, 44.0), 0.3

    def _theta(self, t: float) -> float:
        return _ramp(t, 0.62, 0.72, self._TH, -self._TH, 1)

    def _on(self, d: float, th: float, off: float = 3.0) -> tuple[float, float]:
        px, py = self._P
        return px + d * math.cos(th) + off * math.sin(th), py + d * math.sin(th) - off * math.cos(
            th
        )

    def _dart(self, t: float) -> tuple[float, float]:
        if t < 0.72:
            return self._on(12, self._theta(t), 1.5)
        return _arc(t, 0.72, 1.05, self._on(12, -self._TH, 1.5), (68.0, 18.0), 6.0)

    def bake(self, p, C):
        p.rail(0, _RY, 26, _RY, C["rail"], C["rail_dk"])
        p.rect(10, _RY + 1, 11, _FY, C["post"])
        px, py = self._P
        p.seg(px - 3, _FY, px, py, C["metal_dk"])
        p.seg(px + 3, _FY, px, py, C["metal_dk"])
        p.rail(60, _RY, self.mw, _RY, C["rail"], C["rail_dk"])
        p.rect(92, _RY + 1, 93, _FY, C["post"])

    def draw(self, p, tau, C, marble):
        t = max(0.0, tau)
        th = self._theta(t)
        px, py = self._P
        p.box(px, py, 14, 0.8, th, C["wood"])
        p.dot(px, py, C["chrome"])
        popped = t >= 1.05
        by = _ramp(t, 1.05, 1.35, 24.0, 33.0, 1)
        if not popped:
            p.seg(70, 17.5, 70, by - 1, C["rope"])
            p.ellipse(70, 11, 5.5, 6.5, C["balloon"])
            p.ellipse(68.5, 8.5, 1.2, 1.8, C["balloon_hi"])
            p.dot(70, 17.6, C["balloon"])
            dx, dy = self._dart(t)
            if t < 0.72:
                ux, uy = 0.5, -0.87
            else:
                ex, ey = self._dart(t - 0.03)
                ln = max(1e-3, math.hypot(dx - ex, dy - ey))
                ux, uy = (dx - ex) / ln, (dy - ey) / ln
            p.seg(dx - 4 * ux, dy - 4 * uy, dx, dy, C["metal"])
            p.dot(dx, dy, C["glint"])
            p.dot(dx - 4 * ux, dy - 4 * uy, C["balloon"])
        else:
            p.seg(70, by - 1, 69, by - 5, C["rope"])
            p.dot(69, by - 6, C["balloon"])
        if tau < self.D:
            x = _ramp(t, 1.45, self.D, 70.0, self.mw, 1)
            p.stamp(marble, x, by + 1.6 if t < 1.45 else _PY)
        p.seg(66, by + 1.5, 70, by - 1, C["metal_dk"])
        p.seg(74, by + 1.5, 70, by - 1, C["metal_dk"])
        p.rect(65.5, by + 4, 74.5, by + 5, C["wood"])
        p.rect(65.5, by + 2, 66.5, by + 5, C["wood"])
        p.rect(73.5, by + 2, 74.5, by + 5, C["wood"])
        if tau >= 0:
            if t < 0.62:
                land = self._on(-12, self._TH)
                pos = _kf(t, ((0, 0, _PY, 0), (0.5, 26.5, _PY, 0), (0.62, *land, 1)))
            else:
                pos = self._on(-12, th)
            p.stamp(marble, *pos)


class _Cannon(_Mod):
    """The marble rolls into a cannon, which fires it through a hoop."""

    mw = 128.0
    D = 2.6
    events = ((1.3, "boom", 0.0, 0.0), (1.8, "hoop", 74.0, 10.0), (2.3, "clack", 112.0, 38.0))
    _P, _ANG = (28.0, 50.0), -1.0
    _HOOP = (74.0, 10.0, 2.2, 6.5)

    def __init__(self, rng):
        c, s = math.cos(self._ANG), math.sin(self._ANG)
        px, py = self._P
        self.muzzle = (px + 14 * c, py + 14 * s)
        self.events = ((1.3, "boom", *self.muzzle),) + self.events[1:]
        self.hgt = (self.muzzle[1] + _PY) / 2 - 10.0
        self.fuse = (px - 2 * c + 3.2 * s, py - 2 * s - 3.2 * c)

    def _recoil(self, t: float) -> float:
        s = t - 1.3
        if s < 0:
            return 0.0
        if s < 0.06:
            return -3.0 * s / 0.06
        return -3.0 * math.exp(-4.0 * (s - 0.06))

    def _fuse_tip(self, t: float) -> tuple[float, float]:
        f = _ramp(t, 0.55, 1.3, 1.0, 0.0)
        return self.fuse[0] - 2 * f, self.fuse[1] - 3 * f

    def bake(self, p, C):
        p.rail(0, _RY, 14, _RY, C["rail"], C["rail_dk"])
        p.rail(14, _RY, 21, 45, C["rail"], C["rail_dk"])
        p.rect(7, _RY + 1, 8, _FY, C["post"])
        hx, hy, rx, ry = self._HOOP
        p.rect(hx - 0.5, hy + ry, hx + 0.5, _FY, C["post"])
        self._ring(p, C, front=None)
        p.seg(98, 32, 100, 38, C["rail"])
        p.rail(100, _RY, self.mw, _RY, C["rail"], C["rail_dk"])
        p.rect(116, _RY + 1, 117, _FY, C["post"])

    def _ring(self, p, C, front) -> None:
        hx, hy, rx, ry = self._HOOP
        for k in range(28):
            a = k / 28 * math.tau
            x = hx + rx * math.cos(a)
            if front is None or x > hx:
                p.dot(x, hy + ry * math.sin(a), C["hoop"])

    def draw(self, p, tau, C, marble):
        t = max(0.0, tau)
        rc = self._recoil(t)
        px, py = self._P[0] + rc, self._P[1]
        if tau >= 0 and tau < 0.55:
            p.stamp(marble, *_kf(tau, ((0, 0, _PY, 0), (0.35, 14, _PY, 0), (0.55, 20.5, 42, 1))))
        a = self._ANG
        c, s = math.cos(a), math.sin(a)
        p.box(px + 5 * c, py + 5 * s, 9, 3.2, a, C["iron"])
        p.box(px + 5 * c - 1.6 * s, py + 5 * s + 1.6 * c, 8, 0.6, a, C["iron_hi"])
        p.box(px + 13.5 * c, py + 13.5 * s, 1.0, 3.8, a, C["iron_hi"])
        p.disc(px - 4.5 * c, py - 4.5 * s, 1.8, C["iron"])
        if t < 1.3:
            fx, fy = self._fuse_tip(t)
            p.seg(self.fuse[0] + rc, self.fuse[1], fx + rc, fy, C["rope"])
        p.wheel(27 + rc, 53, 4.6, rc / 4.6, C["wood"], C["post"])
        p.dot(27 + rc, 53, C["iron_hi"])
        if 1.3 <= tau < self.D:
            if t < 2.3:
                pos = _arc(t, 1.3, 2.3, self.muzzle, (112.0, _PY), self.hgt)
            else:
                pos = _kf(t, ((2.3, 112, _PY, 0), (self.D, self.mw, _PY, 0)))
            p.stamp(marble, *pos)
            self._ring(p, C, front=True)

    def tick(self, fx, x0, t0, t1):
        if t1 > 0.55 and t0 < 1.3:
            tx, ty = self._fuse_tip(t1)
            fx.sparks(x0 + tx * fx._u, ty * fx._u, (t1 - t0) * 50.0, 25.0)


_KINDS = (_Elevator, _Dominoes, _Seesaw, _Pulley, _Cradle, _Bell, _Balloon, _Cannon)


class _Slot:
    """A gizmo placed in the world: position (world px), timing and bake caches."""

    __slots__ = ("mod", "kind", "x0", "pw", "tau", "bakes", "key")

    def __init__(self, mod: _Mod, kind: int, x0: int, pw: int) -> None:
        self.mod = mod
        self.kind = kind
        self.x0 = x0
        self.pw = pw
        self.tau: float | None = None
        self.bakes: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self.key: tuple | None = None


class _ContraptionEffect(Effect):
    """An endless Rube Goldberg-style chain reaction on a workshop bench.

    The camera pans along a machine assembled at random from gizmos: a bucket
    elevator and zigzag ramps, toppling dominoes, a seesaw catapult, a pulley
    and gate, a Newton's cradle, a hammer and bell, a dart and balloon, and a
    cannon firing through a hoop. Each passes a marble on to the next. Spent
    gizmos stay in their end state on the left, ready ones wait on the right.
    The bell, the balloon and the cannon flash, burst and shake.
    """

    name = "contraption"
    default_palette = "sunset"
    tags = ("energetic", "nostalgic")

    _PACE = 0.85  # gizmo time per effect second
    _FOCUS = 0.42  # where the action sits across the width
    _FOLLOW = 2.2  # camera follow rate, 1/s
    _REBASE = 100_000.0
    _MAX_PARTICLES = 600

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._bg_key = None
        u = h / 64.0
        self._u = u
        self._fy = min(h - 1, int(round(_FY * u)))
        world = np.random.RandomState(1984)

        # Far wall: pegboard panels, pipes and big gears, scrolling at half speed
        L = max(8, (2 * w) // 4 * 4)
        self._L = L
        panels = np.zeros(L, dtype=bool)
        x = int(world.randint(0, 20))
        while x < L:
            pw = int(world.randint(int(50 * u) + 4, int(140 * u) + 8))
            panels[x : min(L, x + pw)] = True
            x += pw + int(world.randint(3, 8))
        self._panels = panels
        self._vpipes = [int(world.randint(0, L)) for _ in range(max(1, L // 300))]
        self._flanges = [int(world.randint(0, L)) for _ in range(max(1, L // 90))]
        gears = []
        for _ in range(max(1, L // 260)):
            gx = float(world.uniform(0, L))
            gy = float(world.uniform(0.15, 0.6)) * 64
            r1 = float(world.uniform(8, 14))
            r2 = float(world.uniform(4.5, 7.5))
            om = float(world.choice([-1, 1])) * float(world.uniform(0.25, 0.5))
            a = float(world.uniform(0, math.tau))
            gears.append((gx, gy, r1, max(6, int(r1 * 0.8)), om))
            gears.append(
                (
                    gx + (r1 + r2 - 1.2) * math.cos(a) * u,
                    gy + (r1 + r2 - 1.2) * math.sin(a),
                    r2,
                    max(5, int(r2 * 0.8)),
                    -om * r1 / r2,
                )
            )
        self._far_gears = gears

        # Bench: planks with seams, period P
        self._P = max(8, int(round(96 * u)))
        self._grain = 1.0 + 0.1 * (world.rand(self._P) - 0.5)

        self._rng = np.random.RandomState(7)  # runtime: chain and particles
        self._time = 0.0
        self._flash = 0.0
        self._flash_col = np.zeros(3, dtype=np.float32)
        self._shake = 0.0
        self._rings: list[list[float]] = []
        self._glows: list[list[float]] = []

        n = self._MAX_PARTICLES
        self._p_x = np.zeros(n, dtype=np.float64)
        self._p_y = np.zeros(n, dtype=np.float32)
        self._p_vx = np.zeros(n, dtype=np.float32)
        self._p_vy = np.zeros(n, dtype=np.float32)
        self._p_life = np.zeros(n, dtype=np.float32)
        self._p_max = np.ones(n, dtype=np.float32)
        self._p_kind = np.zeros(n, dtype=np.int32)
        self._p_ci = np.zeros(n, dtype=np.int32)
        self._p_ph = np.zeros(n, dtype=np.float32)
        self._p_cursor = 0

        # The chain: start with a few spent gizmos to the left of the action
        self._slots: list[_Slot] = []
        self._next_x = 0
        self._cam = 0.0
        self._far = 0.0
        while self._next_x < 0.3 * w or len(self._slots) < 2:
            self._add_slot()
        self._ai = len(self._slots) - 1
        for s in self._slots[:-1]:
            s.tau = s.mod.D + s.mod.settle + 1.0
        self._slots[-1].tau = 0.0
        self._cam = self._slots[-1].x0 - self._FOCUS * w
        self._ensure()

    def _add_slot(self) -> None:
        recent = [s.kind for s in self._slots[-3:]]
        choices = [k for k in range(len(_KINDS)) if k not in recent]
        kind = int(choices[int(self._rng.randint(0, len(choices)))])
        mod = _KINDS[kind](self._rng)
        pw = max(4, int(math.ceil(mod.mw * self._u)))
        self._slots.append(_Slot(mod, kind, self._next_x, pw))
        self._next_x += pw

    def _ensure(self) -> None:
        w = self._w
        while self._next_x < self._cam + 2 * w:
            self._add_slot()
        while len(self._slots) > 1 and self._ai > 0:
            s = self._slots[0]
            if s.x0 + s.pw >= self._cam - w:
                break
            self._slots.pop(0)
            self._ai -= 1

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w, u, L = self._h, self._w, self._u, self._L

        # Far wall
        top = _mix((24, 20, 28), palette.dim, 0.3)
        bot = _mix((9, 8, 11), palette.dim, 0.3)
        f = (np.arange(h, dtype=np.float32) / max(1, h - 1))[:, None, None]
        wall = np.repeat(top * (1 - f) + bot * f, L, axis=1)
        ys = np.arange(h)
        py0, py1 = int(0.14 * h), int(0.82 * h)
        board = np.zeros((h, L), dtype=bool)
        board[py0:py1, :] = self._panels[None, :]
        wall[board] *= 1.35
        hole = board & ((ys % 4 == 2)[:, None]) & ((np.arange(L) % 4 == 2)[None, :])
        wall[hole] *= 0.45
        pipe = _mix((54, 50, 56), palette.primary, 0.12)
        p0, p1 = max(0, int(round(2 * u))), max(1, int(round(5 * u)))
        wall[p0:p1, :] = pipe
        wall[p0, :] = pipe * 1.4
        wall[p1 - 1, :] = pipe * 0.6
        for fx in self._flanges:
            wall[max(0, p0 - 1) : p1 + 1, fx : fx + max(1, int(2 * u))] = pipe * 1.2
        for vx in self._vpipes:
            vw = max(2, int(round(3 * u)))
            wall[p0:, vx : vx + vw] = pipe * 0.85
            wall[p0:, vx : vx + 1] = pipe * 1.2
        self._wall = np.ascontiguousarray(np.concatenate([wall, wall[:, :w]], axis=1)).astype(
            np.float32
        )
        self._gear_col = _mix((31, 28, 35), palette.secondary, 0.1)
        self._gear_hole = bot

        # Bench
        hb = max(1, h - self._fy)
        bench = _mix((84, 54, 32), palette.secondary, 0.15)
        P = self._P
        tex = np.repeat((bench * self._grain[:, None])[None], hb, axis=0)
        tex *= np.linspace(1.0, 0.55, hb, dtype=np.float32)[:, None, None]
        tex[0] = bench * 1.5
        tex[1:, 0] *= 0.45
        tex[1:, P // 2] *= 0.7
        reps = int(math.ceil((P + w) / P))
        self._bench = np.ascontiguousarray(np.tile(tex, (1, reps, 1))[:, : P + w]).astype(
            np.float32
        )

        # Gizmo colours
        metal = _mix((122, 126, 136), palette.primary, 0.12)
        rail = _mix((150, 150, 160), palette.primary, 0.3)
        bell = _mix((230, 178, 60), palette.accent, 0.15)
        iron = _mix((58, 60, 68), palette.dim, 0.15)
        C = {
            "rail": rail,
            "rail_dk": rail * 0.4,
            "post": _mix((72, 52, 38), palette.secondary, 0.15),
            "wood": _mix((156, 104, 58), palette.secondary, 0.2),
            "metal": metal,
            "metal_dk": metal * 0.5,
            "chrome": _mix((206, 210, 220), palette.highlight, 0.2),
            "glint": _bright(palette.highlight),
            "rope": _mix((178, 152, 110), palette.secondary, 0.1),
            "dark": np.array((16, 14, 18), dtype=np.float32),
            "domino": _mix((228, 224, 212), palette.highlight, 0.15),
            "domino_a": _bright(palette.primary) * 0.85,
            "domino_b": _bright(palette.secondary) * 0.85,
            "bell": bell,
            "bell_hi": np.minimum(255, bell * 1.3),
            "bell_dk": bell * 0.6,
            "balloon": _bright(palette.primary) * 0.95,
            "balloon_hi": np.minimum(255, _bright(palette.primary) * 0.5 + 140),
            "iron": iron,
            "iron_hi": iron * 1.9,
            "hoop": _bright(palette.secondary) * 0.9,
            "box": _mix((44, 46, 54), palette.dim, 0.2),
            "lamp_off": _bright(palette.accent) * 0.16,
            "lamp_on": _bright(palette.accent),
            "lamp_done": _bright(palette.secondary) * 0.6,
        }
        self._C = C
        self._lamp_glow = glow_kernel(max(2, int(4 * u)), C["lamp_on"], 1.4 * u)
        self._muzzle_glow = glow_kernel(max(3, int(9 * u)), (255, 190, 110), 2.6 * u)
        self._ring_col = _bright(palette.highlight)

        # Marble stamp: a lit sphere with a glint
        mc = _bright(palette.accent) * 0.9
        rp = _MR * u
        n = int(math.ceil(rp))
        dy, dx = np.mgrid[-n : n + 1, -n : n + 1]
        m = dx * dx + dy * dy <= rp * rp + 0.2
        dy, dx = dy[m].astype(np.int32), dx[m].astype(np.int32)
        light = np.clip(0.5 - (dx + dy) / (2.8 * max(1.0, rp)), 0, 1)
        cs = mc[None, :] * (0.5 + 0.75 * light)[:, None]
        g = int(round(0.4 * rp))
        cs[(dx == -g) & (dy == -g)] = _bright(palette.highlight)
        self._marble = (dy, dx, np.minimum(255, cs).astype(np.float32))

        self._pcol = np.array(
            [
                _mix((112, 100, 90), palette.secondary, 0.1),
                _mix((96, 94, 102), palette.dim, 0.1),
                _bright(palette.primary),
                _bright(palette.secondary),
                _bright(palette.accent),
                _bright(palette.highlight),
                _bright(palette.highlight) * 0.9,
                np.array((255, 150, 60), dtype=np.float32),
            ],
            dtype=np.float32,
        )

    # -------------------------------------------------------------- particles

    def _emit(self, x, y, vx, vy, life, kind, ci) -> None:
        n = len(np.atleast_1d(life))
        if n == 0:
            return
        idx = (self._p_cursor + np.arange(n)) % self._MAX_PARTICLES
        self._p_cursor = int((self._p_cursor + n) % self._MAX_PARTICLES)
        self._p_x[idx] = x
        self._p_y[idx] = y
        self._p_vx[idx] = vx
        self._p_vy[idx] = vy
        self._p_life[idx] = life
        self._p_max[idx] = life
        self._p_kind[idx] = kind
        self._p_ci[idx] = ci
        self._p_ph[idx] = self._rng.uniform(0, math.tau, n)

    def _burst(self, x, y, n, kind, speed, life, ci, vy_bias=0.0) -> None:
        rng, u = self._rng, self._u
        ang = rng.uniform(0, math.tau, n)
        sp = rng.uniform(speed * 0.2, speed, n) * u
        self._emit(
            x + rng.uniform(-1, 1, n) * u,
            y + rng.uniform(-1, 1, n) * u,
            np.cos(ang) * sp,
            np.sin(ang) * sp * 0.8 + vy_bias * u,
            rng.uniform(life * 0.5, life, n),
            kind,
            ci,
        )

    def sparks(self, x: float, y: float, rate: float, speed: float) -> None:
        n = int(rate + self._rng.rand())
        if n > 0:
            self._burst(x, y, n, _SPARK, speed, 0.35, _C_SPARK, vy_bias=-speed * 0.5)

    def _update_particles(self, dt: float) -> None:
        alive = self._p_life > 0
        if not alive.any():
            return
        k = self._p_kind[alive]
        drag = 1.0 - np.minimum(1.0, _DRAG[k] * dt)
        self._p_vx[alive] *= drag
        self._p_vy[alive] = self._p_vy[alive] * drag + _GRAVITY[k] * self._u * dt
        conf = alive & (self._p_kind == _CONF)
        flutter = np.sin(self._time * 9.0 + self._p_ph[conf]) * 14.0 * self._u
        self._p_x[alive] += self._p_vx[alive] * dt
        self._p_x[conf] += flutter * dt
        self._p_y[alive] += self._p_vy[alive] * dt
        self._p_life[alive] -= dt

    def _draw_particles(self, frame: np.ndarray, icam: int, additive: bool) -> None:
        h, w = self._h, self._w
        sel = (self._p_life > 0) & (_ADDITIVE[self._p_kind] == additive)
        if not sel.any():
            return
        idx = np.flatnonzero(sel)
        a = self._p_life[idx] / self._p_max[idx]
        x = np.floor(self._p_x[idx]).astype(np.int64) - icam
        y = np.floor(self._p_y[idx]).astype(np.int64)
        m = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        if not m.any():
            return
        x, y, a, idx = x[m], y[m], a[m], idx[m]
        col = self._pcol[self._p_ci[idx]]
        if additive:
            np.add.at(frame, (y, x), col * a[:, None])
            return
        kind = self._p_kind[idx]
        al = (_ALPHA[kind] * np.where(kind == _CONF, np.minimum(1.0, a * 3.0), a))[:, None]
        conf = kind == _CONF
        if conf.any():
            col[conf] *= (0.45 + 0.55 * np.abs(np.sin(self._time * 11.0 + self._p_ph[idx[conf]])))[
                :, None
            ]
        frame[y, x] = frame[y, x] * (1 - al) + col * al
        big = kind == _SMOKE
        if big.any():
            for ox, oy in ((1, 0), (0, 1), (1, 1)):
                xs, ys = x[big] + ox, y[big] + oy
                mm = (xs < w) & (ys < h)
                ab = al[big][mm] * 0.8
                frame[ys[mm], xs[mm]] = frame[ys[mm], xs[mm]] * (1 - ab) + col[big][mm] * ab

    # ------------------------------------------------------------- simulation

    def _event(self, kind: str, x: float, y: float) -> None:
        if kind == "clack":
            self._burst(x, y, 6, _DUST, 14.0, 0.6, _C_DUST, vy_bias=-6)
        elif kind == "clunk":
            self._burst(x, y, 12, _DUST, 22.0, 0.8, _C_DUST, vy_bias=-8)
            self._shake = max(self._shake, 0.5)
        elif kind == "spark":
            self._burst(x, y, 10, _SPARK, 40.0, 0.4, _C_SPARK, vy_bias=-20)
        elif kind == "ding":
            self._rings.append([x, y, 0.0])
            self._burst(x, y, 16, _SPARK, 50.0, 0.5, _C_SPARK)
            self._flash = min(1.0, self._flash + 0.45)
            self._flash_col = self._C["bell_hi"]
        elif kind == "pop":
            ci = _C_CONF + self._rng.randint(0, 4, 80)
            self._burst(x, y, 80, _CONF, 70.0, 2.2, ci, vy_bias=-25)
            self._rings.append([x, y, 0.15])
            self._flash = min(1.0, self._flash + 0.3)
            self._flash_col = self._pcol[_C_CONF + 3]
        elif kind == "boom":
            self._burst(x, y, 30, _SMOKE, 30.0, 1.6, _C_SMOKE, vy_bias=-12)
            self._burst(x, y, 36, _SPARK, 80.0, 0.5, _C_FIRE, vy_bias=-40)
            self._glows.append([x, y, 0.0])
            self._flash = min(1.0, self._flash + 0.6)
            self._flash_col = self._pcol[_C_FIRE]
            self._shake = max(self._shake, 1.0)
        elif kind == "hoop":
            self._burst(x, y, 14, _SPARK, 35.0, 0.45, _C_SPARK)

    def _run(self, s: _Slot, t0: float, t1: float) -> None:
        u = self._u
        for et, kind, ex, ey in s.mod.events:
            if t0 < et <= t1:
                self._event(kind, s.x0 + ex * u, ey * u)
        s.mod.tick(self, s.x0, t0, t1)

    def _step(self, dt: float) -> None:
        self._time += dt
        d = dt * self._PACE
        act = self._slots[self._ai]
        for s in self._slots:
            if s.tau is not None and s is not act:
                s.tau += d
        t0 = act.tau or 0.0
        act.tau = t0 + d
        self._run(act, t0, act.tau)
        while act.tau >= act.mod.D:
            over = act.tau - act.mod.D
            if self._ai + 1 >= len(self._slots):
                self._add_slot()
            self._ai += 1
            act = self._slots[self._ai]
            act.tau = over
            self._run(act, -1e-9, over)

        # Camera: follow the action, never backwards
        focus = act.x0 + act.pw * _clamp(act.tau / act.mod.D)
        target = focus - self._FOCUS * self._w
        cam = self._cam + (target - self._cam) * (1.0 - math.exp(-dt * self._FOLLOW))
        if cam > self._cam:
            self._far = (self._far + (cam - self._cam) * 0.5) % self._L
            self._cam = cam
        if self._cam > self._REBASE:
            r = int(self._cam // self._P) * self._P
            self._cam -= r
            self._next_x -= r
            for s in self._slots:
                s.x0 -= r
            self._p_x -= r
            for ring in self._rings + self._glows:
                ring[0] -= r
        self._ensure()

        for ring in self._rings:
            ring[2] += dt
        self._rings = [r for r in self._rings if r[2] < 0.6]
        for g in self._glows:
            g[2] += dt
        self._glows = [g for g in self._glows if g[2] < 0.3]
        self._update_particles(dt)
        self._flash *= math.exp(-dt * 7.0)
        self._shake *= math.exp(-dt * 6.0)

    # ----------------------------------------------------------------- render

    def _bake(self, s: _Slot, state: str) -> tuple[np.ndarray, np.ndarray]:
        if s.key != self._bg_key:
            s.bakes.clear()
            s.key = self._bg_key
        b = s.bakes.get(state)
        if b is None:
            canvas = np.full((self._h, s.pw + 1, 3), -1.0, dtype=np.float32)
            p = _Pen(canvas, self._u)
            self._bake_base(p)
            s.mod.bake(p, self._C)
            if state != "static":
                tau = -1.0 if state == "ready" else s.mod.D + s.mod.settle
                self._draw_mod(p, s, tau)
            mask = canvas[..., 0] >= 0
            canvas[~mask] = 0
            b = (canvas, mask)
            s.bakes[state] = b
        return b

    def _bake_base(self, p: _Pen) -> None:
        C = self._C
        p.rect(2, 51, 10, _FY, C["box"])
        p.rect(2, 51, 10, 51.8, C["box"] * 1.6)
        p.rect(3.5, 54, 6.5, 56, C["dark"])

    def _draw_mod(self, p: _Pen, s: _Slot, tau: float) -> None:
        C = self._C
        ph = 4.0 * min(max(0.0, tau), s.mod.D)
        p.gear(7.5, 47.2, 3.6, 7, ph, C["metal"], C["metal_dk"])
        s.mod.draw(p, tau, C, self._marble)

    def _draw_far(self, frame: np.ndarray) -> None:
        w, L, u = self._w, self._L, self._u
        s0 = int(self._far) % L
        frame[:] = self._wall[:, s0 : s0 + w]
        p = _Pen(frame, u)
        for gx, gy, r, teeth, om in self._far_gears:
            sx = (gx - self._far) % L
            if sx > w + r * u + 2:
                sx -= L
            if -r * u - 2 < sx < w + r * u + 2:
                p.ox = int(round(sx))
                p.gear(0, gy, r, teeth, om * self._time, self._gear_col, self._gear_hole)

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        for dt in self._steps(t):
            self._step(dt)
        self._build_bg(palette)

        frame = np.empty((h, w, 3), dtype=np.float32)
        self._draw_far(frame)
        icam = int(math.floor(self._cam))
        b0 = icam % self._P
        frame[self._fy :] = self._bench[:, b0 : b0 + w]

        C, u = self._C, self._u
        pen = _Pen(frame, u)
        for i, s in enumerate(self._slots):
            sx = s.x0 - icam
            if sx >= w or sx + s.pw + 1 <= 0:
                continue
            settled = s.tau is not None and s.tau >= s.mod.D + s.mod.settle
            state = "ready" if s.tau is None else ("done" if settled else "static")
            canvas, mask = self._bake(s, state)
            a0, a1 = max(0, -sx), min(canvas.shape[1], w - sx)
            if a1 > a0:
                np.copyto(frame[:, sx + a0 : sx + a1], canvas[:, a0:a1], where=mask[:, a0:a1, None])
            pen.ox = sx
            if state == "static":
                self._draw_mod(pen, s, s.tau or 0.0)
            # Status lamp: dim waiting, blinking while firing, steady once spent
            if i == self._ai:
                on = int(self._time * 6.0) % 2 == 0
                pen.rect(4, 54.5, 6, 55.8, C["lamp_on"] if on else C["lamp_off"])
                if on:
                    add_kernel(frame, self._lamp_glow, sx + int(5 * u), int(55 * u), 0.5)
            elif s.tau is not None:
                pen.rect(4, 54.5, 6, 55.8, C["lamp_done"])
            else:
                pen.rect(4, 54.5, 6, 55.8, C["lamp_off"])

        self._draw_particles(frame, icam, additive=False)
        self._draw_particles(frame, icam, additive=True)
        for gx, gy, age in self._glows:
            add_kernel(frame, self._muzzle_glow, int(gx) - icam, int(gy), 1.4 * (1 - age / 0.3))
        for rx, ry, age in self._rings:
            r = (3.0 + age * 40.0) * u
            n = int(16 + r * 3)
            ang = np.linspace(0, math.tau, n, endpoint=False)
            xs = (rx - icam + r * np.cos(ang)).astype(np.int64)
            ys = (ry + r * np.sin(ang) * 0.8).astype(np.int64)
            m = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
            frame[ys[m], xs[m]] += self._ring_col * (0.8 * (1 - age / 0.6))

        if self.flash_enabled and self._flash > 0.02:
            frame += self._flash_col * (self._flash * 0.22)
        if self.shake_enabled and self._shake > 0.1 and w > 4:
            k = int(round(self._shake * 2.5 * math.sin(self._time * 60.0)))
            if k:
                frame = np.roll(frame, k, axis=1)
        np.clip(frame, 0, 255, out=frame)
        return frame.astype(np.uint8)


contraption = _ContraptionEffect()
