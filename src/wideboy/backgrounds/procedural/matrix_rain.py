from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import box_blur

_N_GLYPHS = 64
_N_RAMP = 64  # intensity steps in the colour ramp
_RAMP_MAX = 1.6  # intensity at the top of the ramp (heads exceed 1)


def _make_glyphs(rng: np.random.RandomState, n: int, gw: int, gh: int) -> np.ndarray:
    """Generate n angular, katakana-like glyphs on a gw x gh grid from strokes."""
    out = np.zeros((n, gh, gw), dtype=bool)
    mx, my = gw - 1, gh - 1
    for i in range(n):
        g = out[i]
        for _ in range(rng.randint(2, 5)):
            kind = rng.randint(6)
            if kind == 0:  # horizontal bar
                y = rng.choice([0, my // 2, my])
                x0, x1 = sorted(rng.randint(0, gw, 2))
                g[y, x0 : max(x1, x0 + 1) + 1] = True
            elif kind == 1:  # vertical bar
                x = rng.choice([0, mx // 2, mx])
                y0, y1 = sorted(rng.randint(0, gh, 2))
                g[y0 : max(y1, y0 + 2) + 1, x] = True
            elif kind == 2:  # long diagonal sweep (like a katakana tail)
                x, y = rng.randint(0, gw), rng.randint(0, gh // 2)
                d = -1 if x > mx / 2 else 1
                for _s in range(rng.randint(3, gh)):
                    if 0 <= x < gw and 0 <= y < gh:
                        g[y, x] = True
                    y += 1
                    if rng.random_sample() < 0.6:
                        x += d
            elif kind == 3:  # top hook
                g[0, :] = True
                g[: rng.randint(2, gh), mx] = True
            elif kind == 4:  # short tick
                x, y = rng.randint(0, gw), rng.randint(0, gh)
                g[y, x] = True
                if y + 1 < gh:
                    g[y + 1, min(mx, x + 1)] = True
            else:  # box corner
                g[my // 2, :] = True
                g[my // 2 :, 0] = True
        if g.sum() < 4:  # too sparse to read: add a spine
            g[:, mx // 2] = True
    return out


class _MatrixRainEffect(Effect):
    """Digital rain of glowing glyphs in two depths.

    Columns of angular glyphs fall in cell steps, each led by a white-hot head
    and trailing off into the palette colour, while glyphs flicker and
    change. A dimmer layer of smaller glyphs falls behind for depth, and the
    lit glyphs bloom. Every so often a cascade sweeps across the panel,
    launching a bright new drop in each column as it passes.
    """

    name = "matrix"
    default_palette = "forest"
    tags = ("retro", "dark")

    # (glyph w, glyph h, cell w, cell h, x offset, y offset, brightness, speed scale)
    _LAYERS = (
        (3, 5, 4, 6, 2, 3, 0.3, 0.6),  # back: small, dim, slow
        (5, 7, 6, 8, 0, 0, 1.0, 1.0),  # front
    )
    _SPEED = (5.0, 14.0)  # cells per second
    _FLICKER = 0.9  # glyph changes per cell per second (heads change faster)
    _AFTERGLOW = 3.2  # fade rate of glyphs once the trail has passed (1/s)
    _CASCADE_MIN = 10.0
    _CASCADE_MAX = 16.0
    _CASCADE_TIME = 1.8

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._lut_key: tuple | None = None

    # ------------------------------------------------------------------ init

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        rng = np.random.RandomState(1984)
        self._rng = np.random.RandomState(7)
        self._layers = []
        for gw, gh, cw, ch, ox, oy, bright, sp in self._LAYERS:
            cols = (w - ox) // cw + 1
            rows = (h - oy) // ch + 1
            atlas = np.zeros((_N_GLYPHS, ch, cw), dtype=np.float32)
            atlas[:, :gh, :gw] = _make_glyphs(rng, _N_GLYPHS, gw, gh)
            lay = {
                "cw": cw,
                "ch": ch,
                "ox": ox,
                "oy": oy,
                "bright": bright,
                "cols": cols,
                "rows": rows,
                "atlas": atlas,
                "glyph": rng.randint(0, _N_GLYPHS, (rows, cols)),
                "head": rng.uniform(-rows * 5.0, rows, cols).astype(np.float32),
                "speed": (rng.uniform(*self._SPEED, cols) * sp).astype(np.float32),
                "length": rng.randint(3, max(4, rows), cols).astype(np.float32),
                "boost": np.zeros(cols, dtype=np.float32),
                "glow": np.zeros((rows, cols), dtype=np.float32),
                "sp": sp,
                "ri": np.arange(rows, dtype=np.float32)[:, None],
            }
            self._layers.append(lay)
        self._cascade_t = -1.0
        self._next_cascade = rng.uniform(5.0, 8.0)
        self._cascade_dir = 1
        self._last_t = None
        self._lut_key = None

    # ------------------------------------------------------------ simulation

    def _step_layer(self, lay: dict, dt: float, front: float | None) -> None:
        rows, cols = lay["rows"], lay["cols"]
        rng = self._rng
        lay["head"] += lay["speed"] * dt
        done = lay["head"] - lay["length"] > rows
        n = int(done.sum())
        if n:
            lay["head"][done] = -rng.uniform(0.0, rows * 5.0, n)  # dark gaps between drops
            lay["speed"][done] = rng.uniform(*self._SPEED, n) * lay["sp"]
            lay["length"][done] = rng.randint(3, max(4, rows), n)
            lay["boost"][done] = 0.0

        # The cascade front launches a fresh bright drop in each column it passes
        if front is not None:
            cx = (np.arange(cols) * lay["cw"] + lay["ox"]) / max(1, self._w)
            if self._cascade_dir < 0:
                cx = 1.0 - cx
            hit = (cx <= front) & (lay["boost"] <= 0.0) & (lay["head"] > rows * 0.5)
            k = int(hit.sum())
            if k:
                lay["head"][hit] = 0.0
                lay["speed"][hit] = rng.uniform(14.0, 20.0, k) * lay["sp"]
                lay["length"][hit] = rows + 2
                lay["boost"][hit] = 1.0
        lay["boost"] = np.maximum(0.0, lay["boost"] - dt * 0.35)

        # Trail brightness per cell: head over 1, fading along the tail
        d = lay["head"][None, :] - lay["ri"]
        L = lay["length"][None, :]
        trail = np.where((d >= 0) & (d < L), 1.0 - d / L, 0.0)
        trail = np.where((d >= 0) & (d < 1), 1.45, trail * (0.95 + 0.35 * lay["boost"][None, :]))
        glow = lay["glow"]
        np.multiply(glow, math.exp(-dt * self._AFTERGLOW), out=glow)
        np.maximum(glow, trail.astype(np.float32), out=glow)

        # Glyphs flicker, and heads churn through glyphs fastest
        p = self._FLICKER * dt
        churn = rng.random_sample((rows, cols)) < np.where(trail > 1.0, p * 8.0, p)
        k = int(churn.sum())
        if k:
            lay["glyph"][churn] = rng.randint(0, _N_GLYPHS, k)

    def _step(self, dt: float) -> None:
        front = None
        if self._cascade_t >= 0:
            self._cascade_t += dt
            front = self._cascade_t / self._CASCADE_TIME
            if front > 1.05:
                self._cascade_t = -1.0
                front = None
        self._next_cascade -= dt
        if self._next_cascade <= 0:
            self._next_cascade = self._rng.uniform(self._CASCADE_MIN, self._CASCADE_MAX)
            self._cascade_t = 0.0
            self._cascade_dir = 1 if self._rng.random_sample() < 0.5 else -1
        for lay in self._layers:
            self._step_layer(lay, dt, front)

    # --------------------------------------------------------------- palette

    def _build_lut(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._lut_key:
            return
        self._lut_key = key
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)
        black = dim * 0.25
        stops = np.stack(
            [black, dim * 0.6 + pri * 0.15, pri * 0.6 + sec * 0.1, pri, pri * 0.4 + hi * 0.6, hi]
        )
        at = np.array([0.0, 0.12, 0.45, 0.9, 1.2, _RAMP_MAX])
        v = np.linspace(0.0, _RAMP_MAX, _N_RAMP)
        lut = np.stack([np.interp(v, at, stops[:, c]) for c in range(3)], axis=1)
        self._lut = np.clip(lut, 0, 255).astype(np.uint8)

    # ------------------------------------------------------------------ draw

    def _layer_intensity(self, lay: dict) -> np.ndarray:
        """Per-pixel intensity of one layer, cropped to the frame."""
        h, w = self._h, self._w
        rows, cols, ch, cw = lay["rows"], lay["cols"], lay["ch"], lay["cw"]
        tiles = lay["atlas"][lay["glyph"]] * lay["glow"][:, :, None, None]  # (r, c, ch, cw)
        img = tiles.transpose(0, 2, 1, 3).reshape(rows * ch, cols * cw)
        out = np.zeros((h, w), dtype=np.float32)
        oy, ox = lay["oy"], lay["ox"]
        hh, ww = min(h - oy, img.shape[0]), min(w - ox, img.shape[1])
        if hh > 0 and ww > 0:
            out[oy : oy + hh, ox : ox + ww] = img[:hh, :ww] * lay["bright"]
        return out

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

        back, front = (self._layer_intensity(lay) for lay in self._layers)
        inten = np.maximum(back, front)
        # Bloom at half resolution, nearest upsampled
        hh, ww = h // 2, w // 2
        if hh > 0 and ww > 0:
            small = front[: hh * 2, : ww * 2].reshape(hh, 2, ww, 2).mean(axis=(1, 3))
            small = box_blur(small, 2) * 0.4
            if h % 2 == 0 and w % 2 == 0:  # contiguous: add through a reshaped view
                inten.reshape(hh, 2, ww, 2)[...] += small[:, None, :, None]
            else:
                inten[: hh * 2, : ww * 2] += np.repeat(np.repeat(small, 2, axis=0), 2, axis=1)
        idx = np.minimum(inten * ((_N_RAMP - 1) / _RAMP_MAX), _N_RAMP - 1).astype(np.int32)
        return np.take(self._lut, idx, axis=0)


matrix_rain = _MatrixRainEffect()
