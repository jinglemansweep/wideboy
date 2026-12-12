from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

_SQ3 = math.sqrt(3.0) / 2.0


def _design(
    rng: np.random.RandomState, radius: float
) -> list[tuple[float, float, float, float, float]]:
    """Generate one arm of a snowflake as segments (x0, y0, x1, y1, width).

    Coordinates are in units of the flake radius with the arm along +x. Every
    segment is later mirrored across the arm and repeated six times.
    """
    segs: list[tuple[float, float, float, float, float]] = []
    detail = min(1.0, max(0.0, (radius - 5.0) / 12.0))  # small flakes stay simple
    spine_w = rng.uniform(0.9, 1.6)
    segs.append((0.0, 0.0, 1.0, 0.0, spine_w))

    # Central hexagonal plate (one sixth of the hexagon per arm)
    if rng.random() < 0.6 * detail:
        for r0 in [rng.uniform(0.14, 0.34)] + (
            [rng.uniform(0.07, 0.12)] if rng.random() < 0.4 else []
        ):
            segs.append((r0 * _SQ3, -r0 * 0.5, r0 * _SQ3, r0 * 0.5, 1.0))

    # Ring connecting the arms part way out
    if rng.random() < 0.25 * detail:
        rr = rng.uniform(0.4, 0.6)
        segs.append((rr * _SQ3, -rr * 0.5, rr * _SQ3, rr * 0.5, 0.8))

    # Side branches at 60 degrees (sometimes 45)
    angle = math.radians(60 if rng.random() < 0.92 else 45)
    ca, sa = math.cos(angle), math.sin(angle)
    n_b = rng.randint(1, 3 + int(3 * detail))
    profile = rng.randint(3)
    positions = np.sort(rng.uniform(0.18, 0.88, n_b))
    for p in positions:
        if profile == 0:  # longest near the centre
            ln = (1.0 - p) * rng.uniform(0.45, 0.85)
        elif profile == 1:  # longest mid-arm (fern-like)
            ln = math.sin(p * math.pi) * rng.uniform(0.25, 0.45)
        else:  # short even spikes
            ln = rng.uniform(0.08, 0.2)
        ln = max(0.05, ln)
        x1, y1 = p + ln * ca, ln * sa
        segs.append((p, 0.0, x1, y1, rng.uniform(0.7, 1.2)))
        # Sub-branches growing off the branch, parallel to the spine
        if ln > 0.2 and rng.random() < 0.55 * detail:
            for q in rng.uniform(0.35, 0.8, rng.randint(1, 3)):
                bx, by = p + ln * q * ca, ln * q * sa
                sl = ln * (1 - q) * rng.uniform(0.4, 0.8)
                segs.append((bx, by, bx + sl, by, 0.7))
                if rng.random() < 0.5:
                    segs.append((bx, by, bx + sl * ca, by + sl * sa, 0.7))

    # Tip ornament
    tip = rng.randint(4) if radius > 9 else 3
    if tip == 0:  # small hexagon plate at the tip
        tr = rng.uniform(0.06, 0.11)
        cx = 1.0 - tr
        for k in range(6):
            a0 = k * math.pi / 3 + math.pi / 6
            a1 = a0 + math.pi / 3
            segs.append(
                (
                    cx + tr * math.cos(a0),
                    tr * math.sin(a0),
                    cx + tr * math.cos(a1),
                    tr * math.sin(a1),
                    0.8,
                )
            )
    elif tip == 1:  # forked tip
        f = rng.uniform(0.08, 0.15)
        segs.append((1.0 - f, 0.0, 1.0, f * 0.8, 0.8))
    elif tip == 2:  # diamond
        d = rng.uniform(0.05, 0.09)
        segs.append((1.0 - 2 * d, 0.0, 1.0 - d, d, 0.8))
        segs.append((1.0 - d, d, 1.0, 0.0, 0.8))
    return segs


def _sample(
    segs: list[tuple[float, float, float, float, float]], radius: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Turn an arm design into a full six-fold point cloud in pixel units."""
    xs, ys, ws = [], [], []
    for x0, y0, x1, y1, width in segs:
        x0, y0, x1, y1 = x0 * radius, y0 * radius, x1 * radius, y1 * radius
        length = math.hypot(x1 - x0, y1 - y0)
        n = max(2, int(length * 1.6))
        t = np.linspace(0.0, 1.0, n, dtype=np.float32)
        px = x0 + (x1 - x0) * t
        py = y0 + (y1 - y0) * t
        offsets = [0.0] if width < 1.1 else [-0.35 * width, 0.35 * width]
        nx, ny = (-(y1 - y0) / length, (x1 - x0) / length) if length > 0 else (0.0, 1.0)
        for o in offsets:
            for mirror in (1.0, -1.0):
                xs.append(px + nx * o)
                ys.append((py + ny * o) * mirror)
                ws.append(np.full(n, 0.58 / len(offsets), dtype=np.float32))
    ax = np.concatenate(xs)
    ay = np.concatenate(ys)
    aw = np.concatenate(ws)
    out_x, out_y = [], []
    for k in range(6):
        a = k * math.pi / 3
        c, s = math.cos(a), math.sin(a)
        out_x.append(ax * c - ay * s)
        out_y.append(ax * s + ay * c)
    return (
        np.concatenate(out_x).astype(np.float32),
        np.concatenate(out_y).astype(np.float32),
        np.tile(aw, 6).astype(np.float32),
    )


def _box_blur(a: np.ndarray, r: int) -> np.ndarray:
    """Separable box blur with edge padding (two passes approximate a gaussian)."""
    for axis in (0, 1):
        pad = [(0, 0), (0, 0)]
        pad[axis] = (r + 1, r)
        c = np.cumsum(np.pad(a, pad, mode="edge"), axis=axis)
        if axis == 0:
            a = (c[2 * r + 1 :] - c[: -2 * r - 1]) / (2 * r + 1)
        else:
            a = (c[:, 2 * r + 1 :] - c[:, : -2 * r - 1]) / (2 * r + 1)
    return a


class _SnowflakesEffect(Effect):
    name = "snowflakes"
    default_palette = "ocean"
    tags = ("festive", "calm", "nature")

    # (count, radius range, fall speed range, brightness) per depth layer, far to near
    _LAYERS = (
        (12, (4.0, 7.0), (3.0, 5.0), 0.45),
        (7, (9.0, 15.0), (5.0, 8.0), 0.75),
        (5, (17.0, 28.0), (7.0, 11.0), 1.0),
    )
    _N_DUST = 140

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None

    def _new_flake(self, layer: int, y: float | None = None) -> dict:
        rng = self._rng
        _, (r0, r1), (v0, v1), bright = self._LAYERS[layer]
        radius = float(rng.uniform(r0, r1))
        x, yy, wt = _sample(_design(rng, radius), radius)
        return {
            "layer": layer,
            "r": radius,
            "px": x,
            "py": yy,
            "pw": wt * bright,
            "x": float(rng.uniform(-radius, self._w + radius)),
            "y": float(-radius - 2) if y is None else y,
            "vy": float(rng.uniform(v0, v1)),
            "rot": float(rng.uniform(0, math.tau)),
            "spin": float(rng.uniform(0.08, 0.35) * rng.choice([-1, 1])),
            "tumble": float(rng.uniform(0, math.tau)),
            "tumble_rate": float(rng.uniform(0.2, 0.6)),
            "sway": float(rng.uniform(0, math.tau)),
            "sway_amp": float(rng.uniform(3, 10)),
            "glint": -1.0,
            "glint_arm": 0,
        }

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._rng = np.random.RandomState(2512)
        self._flakes: list[dict] = []
        for layer, (count, _, _, _) in enumerate(self._LAYERS):
            for _ in range(count):
                r = self._LAYERS[layer][1][1]
                self._flakes.append(self._new_flake(layer, y=float(self._rng.uniform(-r, h + r))))
        rng = self._rng
        self._dx = rng.uniform(0, w, self._N_DUST).astype(np.float32)
        self._dy = rng.uniform(0, h, self._N_DUST).astype(np.float32)
        self._dv = rng.uniform(1.5, 4.0, self._N_DUST).astype(np.float32)
        self._dph = rng.uniform(0, math.tau, self._N_DUST).astype(np.float32)
        self._time = 0.0
        self._bg_key: tuple | None = None

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)
        f = (np.arange(h, dtype=np.float32) / (h - 1))[:, None, None]
        top = dim * 0.6
        bottom = dim * 0.7 + pri * 0.18
        bg = top * (1 - f) + bottom * f
        # Soft cold light pooling low on the display
        xx = np.arange(w, dtype=np.float32)[None, :, None]
        pool = np.exp(-(((xx - w * 0.5) / (w * 0.45)) ** 2)) * f**2
        self._bg = (np.repeat(bg, w, axis=1) + pool * acc * 0.08).astype(np.float32)
        white = np.array([255, 255, 255], dtype=np.float32)
        self._core_col = white * 0.55 + hi * 0.45
        self._glow_col = acc * 0.55 + pri * 0.45
        # Distant flakes sink into the blue; near ones are crisp and white
        self._layer_cols = [
            self._core_col * 0.35 + self._glow_col * 0.35,
            self._core_col * 0.65 + self._glow_col * 0.2,
            self._core_col,
        ]
        self._mix_cols = np.array(self._layer_cols + [self._glow_col], dtype=np.float32)

    def _step(self, dt: float) -> None:
        rng = self._rng
        w, h = self._w, self._h
        self._time += dt
        t = self._time
        wind = 4.0 * math.sin(t * 0.07) + 2.0 * math.sin(t * 0.19 + 1.3)
        keep = []
        counts = [0, 0, 0]
        for f in self._flakes:
            depth = 0.5 + 0.5 * f["layer"]
            f["y"] += f["vy"] * dt
            f["x"] += (wind * depth + f["sway_amp"] * 0.6 * math.cos(t * 0.5 + f["sway"])) * dt
            f["rot"] += f["spin"] * dt
            f["tumble"] += f["tumble_rate"] * dt
            if f["x"] < -f["r"] - 4:
                f["x"] += w + 2 * f["r"] + 8
            elif f["x"] > w + f["r"] + 4:
                f["x"] -= w + 2 * f["r"] + 8
            if f["glint"] >= 0:
                f["glint"] += dt
                if f["glint"] > 0.5:
                    f["glint"] = -1.0
            elif f["layer"] > 0 and rng.random() < 0.12 * dt:
                f["glint"] = 0.0
                f["glint_arm"] = int(rng.randint(6))
            if f["y"] - f["r"] > h + 1:
                continue
            counts[f["layer"]] += 1
            keep.append(f)
        for layer, (count, _, _, _) in enumerate(self._LAYERS):
            # Stagger respawns so flakes don't arrive in clumps
            if counts[layer] < count and rng.random() < 1.5 * dt:
                keep.append(self._new_flake(layer))
        keep.sort(key=lambda f: f["layer"])
        self._flakes = keep

        self._dy += self._dv * dt
        self._dx += (wind * 0.3 + 1.5 * np.sin(t * 0.8 + self._dph)) * dt
        self._dx %= w
        wrap = self._dy >= h
        self._dy[wrap] -= h
        self._dx[wrap] = rng.uniform(0, w, int(wrap.sum()))

    def _splat(self) -> np.ndarray:
        w, h = self._w, self._h
        xs, ys, ws, ls = [], [], [], []
        for f in self._flakes:
            c, s = math.cos(f["rot"]), math.sin(f["rot"])
            squash = 0.78 + 0.22 * math.cos(f["tumble"])
            px = f["px"] * squash
            py = f["py"]
            xs.append(f["x"] + px * c - py * s)
            ys.append(f["y"] + px * s + py * c)
            ws.append(f["pw"])
            ls.append(np.full(len(f["pw"]), f["layer"] * h * w, dtype=np.int64))
        n_layers = len(self._LAYERS)
        if not xs:
            return np.zeros((n_layers, h, w), dtype=np.float32)
        x = np.concatenate(xs)
        y = np.concatenate(ys)
        wt = np.concatenate(ws)
        base = np.concatenate(ls)
        # Splat into a buffer with a 1px border so off-screen points need no masking
        pw, ph = w + 2, h + 2
        x0 = np.clip(np.floor(x), -1, w).astype(np.int64) + 1
        y0 = np.clip(np.floor(y), -1, h).astype(np.int64) + 1
        fx = np.clip(x + 1 - x0, 0.0, 1.0).astype(np.float32)
        fy = np.clip(y + 1 - y0, 0.0, 1.0).astype(np.float32)
        x1 = np.minimum(x0 + 1, pw - 1)
        y1 = np.minimum(y0 + 1, ph - 1)
        base = base // (h * w) * (ph * pw)
        r0 = base + y0 * pw
        r1 = base + y1 * pw
        idx = np.concatenate([r0 + x0, r0 + x1, r1 + x0, r1 + x1])
        gx = 1 - fx
        gy = 1 - fy
        wts = np.concatenate([wt * gx * gy, wt * fx * gy, wt * gx * fy, wt * fx * fy])
        acc = np.bincount(idx, wts, minlength=n_layers * ph * pw)
        return acc.reshape(n_layers, ph, pw)[:, 1:-1, 1:-1].astype(np.float32)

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

        layers = self._splat()
        # Glow: blur the summed flakes at half resolution, then upsample
        total = layers.sum(axis=0)
        if h % 2 == 0 and w % 2 == 0:
            half = total.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))
            glow = _box_blur(_box_blur(half, 1), 1)
            glow = np.repeat(np.repeat(glow, 2, axis=0), 2, axis=1)
        else:
            glow = _box_blur(_box_blur(total, 2), 2)
        stack = np.empty((len(layers) + 1, h, w), dtype=np.float32)
        np.multiply(layers, -1.4, out=stack[:-1])
        np.exp(stack[:-1], out=stack[:-1])
        np.subtract(1.0, stack[:-1], out=stack[:-1])
        stack[-1] = glow * 0.85
        frame = self._bg + np.tensordot(stack, self._mix_cols, axes=(0, 0))

        # Background snow dust
        # Wrap the integer indices: float32 `x % w` can round up to exactly w
        # for tiny negative x, which would index one past the edge.
        dx = self._dx.astype(np.int32) % w
        dy = self._dy.astype(np.int32) % h
        tw = 50 + 40 * np.sin(self._time * 2.0 + self._dph)
        frame[dy, dx] += tw[:, None] * np.array([0.8, 0.9, 1.0], dtype=np.float32)

        # Glints sparkling at arm tips
        for f in self._flakes:
            if f["glint"] < 0:
                continue
            k = math.sin(math.pi * f["glint"] / 0.5)
            a = f["rot"] + f["glint_arm"] * math.pi / 3
            squash = 0.78 + 0.22 * math.cos(f["tumble"])
            gx = int(round(f["x"] + f["r"] * math.cos(a) * squash))
            gy = int(round(f["y"] + f["r"] * math.sin(a)))
            arm = 2 + int(f["r"] / 9)
            for d in range(-arm, arm + 1):
                fall = (1 - abs(d) / (arm + 1)) * k
                for px, py in ((gx + d, gy), (gx, gy + d)):
                    if 0 <= px < w and 0 <= py < h:
                        frame[py, px] += 255 * fall
        return np.clip(frame, 0, 255).astype(np.uint8)


snowflakes = _SnowflakesEffect()
