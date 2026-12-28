from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import box_blur, periodic_noise

# Return-stroke flicker of one strike: (time offset s, brightness)
_STROKES = ((0.0, 1.0), (0.07, 0.15), (0.12, 0.85), (0.2, 0.1), (0.26, 0.6), (0.34, 0.0))


def _midpoint(rng: np.random.RandomState, p0, p1, depth: int, rough: float) -> np.ndarray:
    """Jagged polyline (n, 2) between two points by midpoint displacement."""
    pts = np.array([p0, p1], dtype=np.float64)
    for _ in range(depth):
        a, b = pts[:-1], pts[1:]
        d = b - a
        seg = np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-6)
        off = rng.normal(0.0, 1.0, len(a)) * seg * rough
        normal = np.stack([-d[:, 1], d[:, 0]], axis=1) / seg[:, None]  # perpendicular
        mid = (a + b) * 0.5 + normal * off[:, None]
        nxt = np.empty((len(pts) * 2 - 1, 2))
        nxt[0::2] = pts
        nxt[1::2] = mid
        pts = nxt
    return pts


def _raster(pts: np.ndarray, w: int, h: int) -> tuple[np.ndarray, np.ndarray]:
    """Pixels along a polyline, all segments at once."""
    d = pts[1:] - pts[:-1]
    n = (np.maximum(np.abs(d[:, 0]), np.abs(d[:, 1])) + 1).astype(np.int64)
    seg = np.repeat(np.arange(len(d)), n)
    local = np.arange(int(n.sum())) - np.repeat(np.cumsum(n) - n, n)
    f = (local / n[seg])[:, None]
    xy = pts[:-1][seg] + d[seg] * f
    x = xy[:, 0].astype(np.int32)
    y = xy[:, 1].astype(np.int32)
    m = (x >= 0) & (x < w) & (y >= 0) & (y < h)
    return x[m], y[m]


class _LightningEffect(Effect):
    """A thunderstorm rolling over dark hills.

    Two layers of cloud drift overhead while rain slants down. Every few
    seconds lightning strikes: a jagged, branching bolt flickers through its
    return strokes, glowing, lighting up the clouds and the hills around it,
    and fades through an afterglow. In between, sheet lightning flashes inside
    the clouds and the odd bolt arcs from cloud to cloud.
    """

    name = "lightning"
    default_palette = "neon"
    tags = ("energetic", "dark", "nature")
    capture_at = 28.85  # mid-strike, for the README screenshot

    _N_RAIN = 340
    _RAIN_VX = -60.0
    _RAIN_VY = 260.0
    _STRIKE_MIN = 2.5
    _STRIKE_MAX = 6.5
    _SHEET_RATE = 0.35  # sheet-lightning flashes per second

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
        self._cloud_base = max(2, int(h * 0.5))

        # Cloud density textures (alpha), wrap-padded for scrolling
        self._L = w * 2
        self._clouds = []
        for big, base, top_y in ((7, 0.5, 0.0), (4, 0.42, 0.12)):
            # Billows: heavily blurred noise plus a finer layer for texture
            raw = rng.random_sample((h, self._L)).astype(np.float32)
            coarse = box_blur(box_blur(raw, big), big)
            fine = box_blur(rng.random_sample((h, self._L)).astype(np.float32), 2)
            tex = coarse + (fine - 0.5) * 0.25 * float(coarse.std()) * 4
            tex = (tex - tex.min()) / max(1e-6, float(tex.max() - tex.min()))
            # Thicker at the top, ragged lower edge near the cloud base
            yy = np.arange(h, dtype=np.float32)[:, None]
            edge = self._cloud_base + periodic_noise(
                rng, self._L, [(3, 5 * sy), (7, 3 * sy), (19, 2 * sy)]
            )
            fall = np.clip((edge[None, :] - yy) / (6.0 * sy), 0.0, 1.0)
            dens = np.clip((tex - (1 - base)) * 2.6 + 0.35, 0.0, 1.0) * fall
            dens *= np.clip(1.0 - (top_y * h - yy) / 4.0, 0.0, 1.0)
            self._clouds.append(np.concatenate([dens, dens[:, :w]], axis=1).astype(np.float32))
        self._cloud_off = [0.0, float(w) * 0.6]
        self._cloud_vel = [5.0 * w / 768, 9.0 * w / 768]

        # Hills
        ridge = (
            h - (6.0 * sy) + periodic_noise(rng, w, [(2, 3.0 * sy), (5, 1.6 * sy), (17, 0.6 * sy)])
        )
        self._ridge = ridge.astype(np.float32)
        self._hill = (np.arange(h)[:, None] >= ridge[None, :]).astype(np.float32)

        # Rain drops
        n = self._N_RAIN
        self._rx = rng.uniform(0, w, n).astype(np.float32)
        self._ry = rng.uniform(0, h, n).astype(np.float32)
        self._rs = rng.uniform(0.7, 1.3, n).astype(np.float32)
        self._rb = rng.uniform(0.3, 1.0, n).astype(np.float32)

        self._bolts: list[dict] = []
        self._sheets: list[list[float]] = []  # [x, life, strength]
        self._next_strike = 1.5
        self._time = 0.0
        self._last_t = None
        self._bg_key = None

    # ------------------------------------------------------------- strikes

    def _spawn_strike(self) -> None:
        rng, w, h = self._rng, self._w, self._h
        cloud_to_cloud = rng.random_sample() < 0.22
        x0 = float(rng.uniform(0.06, 0.94) * w)
        y0 = float(rng.uniform(0.15, 0.35) * h)
        if cloud_to_cloud:
            d = rng.uniform(80, 220) * (1 if rng.random_sample() < 0.5 else -1)
            end = (x0 + d, float(rng.uniform(0.1, 0.4) * h))
            main = _midpoint(rng, (x0, y0), end, 6, 0.22)
        else:
            gx = x0 + rng.uniform(-50, 50)
            gy = float(self._ridge[int(np.clip(gx, 0, w - 1))]) + 1
            main = _midpoint(rng, (x0, y0), (gx, gy), 6, 0.2)
        xs, ys = _raster(main, w, h)
        parts_x, parts_y, parts_a = [xs], [ys], [np.ones(len(xs), dtype=np.float32)]
        for _ in range(rng.randint(2, 6)):
            if len(main) < 4:
                break
            i = rng.randint(1, len(main) - 2)
            a = main[i]
            ang = math.atan2(main[i + 1, 1] - a[1], main[i + 1, 0] - a[0]) + rng.uniform(-0.9, 0.9)
            ln = rng.uniform(8, 30) * h / 64.0 * (2.0 if cloud_to_cloud else 1.0)
            b = (a[0] + math.cos(ang) * ln, a[1] + abs(math.sin(ang)) * ln)
            a = (float(a[0]), float(a[1]))
            bx, by = _raster(_midpoint(rng, a, b, 4, 0.25), w, h)
            parts_x.append(bx)
            parts_y.append(by)
            parts_a.append(np.full(len(bx), 0.45, dtype=np.float32))
        self._bolts.append(
            {
                "x": np.concatenate(parts_x),
                "y": np.concatenate(parts_y),
                "a": np.concatenate(parts_a),
                "cx": float(np.mean(xs)) if len(xs) else x0,
                "age": 0.0,
                "ground": not cloud_to_cloud,
                "gx": int(xs[-1]) if len(xs) else int(x0),
            }
        )

    @staticmethod
    def _stroke(age: float) -> float:
        """Brightness of a strike at a given age, then a short afterglow."""
        level = 0.0
        for i, (t0, b) in enumerate(_STROKES):
            t1 = _STROKES[i + 1][0] if i + 1 < len(_STROKES) else t0
            if t0 <= age < t1:
                f = (age - t0) / (t1 - t0)
                level = b * (1.0 - 0.5 * f)  # each stroke flares then sags
        end = _STROKES[-1][0]
        if age >= end:
            level = 0.12 * math.exp(-(age - end) * 4.0)
        return level

    # ------------------------------------------------------------ simulation

    def _step(self, dt: float) -> None:
        self._time += dt
        for i in range(2):
            self._cloud_off[i] = (self._cloud_off[i] + self._cloud_vel[i] * dt) % self._L
        # Rain
        self._ry += self._RAIN_VY * self._rs * dt
        self._rx += self._RAIN_VX * self._rs * dt
        wrap = self._ry >= self._h
        self._ry[wrap] -= self._h + 4
        self._rx[wrap] = self._rng.uniform(0, self._w + 30, int(wrap.sum()))
        self._rx %= self._w

        for b in self._bolts:
            b["age"] += dt
        self._bolts = [b for b in self._bolts if b["age"] < 1.4]
        for s in self._sheets:
            s[1] -= dt
        self._sheets = [s for s in self._sheets if s[1] > 0]

        self._next_strike -= dt
        if self._next_strike <= 0:
            self._next_strike = self._rng.uniform(self._STRIKE_MIN, self._STRIKE_MAX)
            self._spawn_strike()
            if self._rng.random_sample() < 0.25:  # double strike
                self._spawn_strike()
                self._bolts[-1]["age"] = -self._rng.uniform(0.15, 0.4)
        if self._rng.random_sample() < self._SHEET_RATE * dt:
            self._sheets.append(
                [float(self._rng.uniform(0, self._w)), 0.35, float(self._rng.uniform(0.3, 0.7))]
            )

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w

        def mix(base, col) -> np.ndarray:
            return np.array(base, dtype=np.float32) * 0.8 + np.array(col, dtype=np.float32) * 0.2

        f = (np.arange(h, dtype=np.float32) / max(1, h - 1))[:, None]
        top, low = mix((4, 5, 12), palette.dim), mix((14, 16, 30), palette.dim)
        hill = mix((3, 4, 6), palette.dim)
        bg = np.empty((3, h, w), dtype=np.float32)
        for c in range(3):
            bg[c] = (top[c] * (1 - f) + low[c] * f) * (1 - self._hill) + hill[c] * self._hill
        self._bg = bg
        self._cloud_cols = [mix((24, 26, 36), palette.dim), mix((40, 42, 54), palette.dim)]
        hi = np.array(palette.highlight, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        self._bolt_col = hi
        self._glow_col = hi * 0.4 + pri * 0.6
        self._lit_col = hi * 0.6 + pri * 0.4  # clouds/hills lit by the flash
        self._rain_col = mix((90, 100, 130), palette.primary)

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

        # Light from strikes and sheet flashes, as a profile along x
        X = np.arange(w, dtype=np.float32)
        light = np.zeros(w, dtype=np.float32)
        levels = []
        for b in self._bolts:
            lv = self._stroke(b["age"]) if b["age"] >= 0 else 0.0
            levels.append(lv)
            if lv > 0:
                # The 0.25 lifts the whole sky: a full-screen flash, so it's optional
                base = 0.25 if self.flash_enabled else 0.0
                light += lv * (base + np.exp(-(((X - b["cx"]) / (w * 0.12)) ** 2)))
        for sx, life, strength in self._sheets:
            p = life / 0.35
            light += strength * math.sin(math.pi * p) * np.exp(-(((X - sx) / (w * 0.08)) ** 2))

        out = self._bg.copy()
        # Clouds: two scrolling layers, lit from within by the flashes
        lit_any = float(light.max()) > 0.01
        for i, tex in enumerate(self._clouds):
            o = int(self._cloud_off[i])
            a = tex[:, o : o + w]
            cc = self._cloud_cols[i]
            for c in range(3):
                out[c] += a * (cc[c] - out[c])
                if lit_any:
                    out[c] += a * light[None, :] * (self._lit_col[c] * 0.55)
        if lit_any:  # hills catch the light, faintly
            for c in range(3):
                out[c] += self._hill * light[None, :] * (self._lit_col[c] * 0.12)

        # Rain streaks (dimmed behind nothing, lit a little by flashes)
        n = 4
        f = np.arange(n, dtype=np.float32)[:, None] / n
        px = (self._rx[None, :] - self._RAIN_VX * self._rs[None, :] * f * 0.012).astype(np.int32)
        py = (self._ry[None, :] - self._RAIN_VY * self._rs[None, :] * f * 0.012).astype(np.int32)
        m = (px >= 0) & (px < w) & (py >= 0) & (py < h)
        wgt = np.broadcast_to(self._rb[None, :] * (1.0 - f * 0.6), m.shape)[m]
        flat = (py * w + px)[m]
        rain = np.bincount(flat, weights=wgt, minlength=h * w).astype(np.float32).reshape(h, w)
        rain *= 0.35 + 0.65 * (1.0 - self._hill)
        if lit_any:
            rain *= 1.0 + light[None, :] * 1.5
        for c in range(3):
            out[c] += rain * (self._rain_col[c] * 0.55)

        # Bolts: white core over a coloured glow
        if any(lv > 0 for lv in levels):
            core = np.zeros(h * w, dtype=np.float32)
            for b, lv in zip(self._bolts, levels):
                if lv <= 0:
                    continue
                np.add.at(core, b["y"] * w + b["x"], b["a"] * lv)
                if b["ground"]:  # splash of light where it hits
                    gx = b["gx"]
                    x0, x1 = max(0, gx - 12), min(w, gx + 13)
                    for c in range(3):
                        out[c, -4:, x0:x1] += self._lit_col[c] * lv * 0.35
            core = np.minimum(core.reshape(h, w), 1.0)
            for c in range(3):
                out[c] += core * self._bolt_col[c]
            # Glow at half resolution
            hh, ww = h // 2, w // 2
            if hh > 0 and ww > 0:
                small = core[: hh * 2, : ww * 2].reshape(hh, 2, ww, 2).mean(axis=(1, 3))
                glow = box_blur(small, 1) * 2.4
                glow += box_blur(glow, 2) * 0.9
                for c in range(3):
                    g = glow * self._glow_col[c]
                    if h % 2 == 0 and w % 2 == 0:
                        out[c].reshape(hh, 2, ww, 2)[...] += g[:, None, :, None]
                    else:
                        out[c, : hh * 2, : ww * 2] += np.repeat(np.repeat(g, 2, 0), 2, 1)

        np.clip(out, 0, 255, out=out)
        return np.ascontiguousarray(out.astype(np.uint8).transpose(1, 2, 0))


lightning = _LightningEffect()
