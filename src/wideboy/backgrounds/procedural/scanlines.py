from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import box_blur, glow_kernel

# Glitch kinds
_TEAR, _ROLL, _STATIC, _BLIP = range(4)
_GLITCH_LEN = (0.45, 0.8, 0.45, 0.6)


def _hash(n: np.ndarray) -> np.ndarray:
    """Cheap deterministic 0..1 noise from integers."""
    v = np.sin(n.astype(np.float64) * 12.9898 + 78.233) * 43758.5453
    return (v - np.floor(v)).astype(np.float32)


class _ScanlinesEffect(Effect):
    """An old phosphor oscilloscope seen through a CRT.

    A beam sweeps across the tube drawing three signals (a drifting sine, a
    heartbeat and a sample-and-hold digital line) that fade with phosphor
    persistence and bloom. Scanlines, a rolling hum bar, faint grain and a
    vignette sit over everything, and every few seconds the set misbehaves: a
    horizontal tear, a vertical-hold roll, a burst of static or a power blip.
    """

    name = "scanlines"
    default_palette = "neon"
    tags = ("retro", "dark")

    _SWEEP = 560.0  # beam speed in px/s
    _PERSIST = 1.3  # phosphor decay rate (1/s)
    _HUM_PERIOD = 4.5  # seconds for the hum bar to roll down the screen
    _BEAT_MIN = 4.0
    _BEAT_MAX = 9.0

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
        self._buf = np.zeros((h, w, 3), dtype=np.float32)
        self._Yi = np.arange(h, dtype=np.float32)[:, None]
        self._beam = 0.0
        self._lasty: list[float | None] = [None, None, None]
        self._time = 0.0

        # Faint film of grain: a baked noise strip, windowed at a random offset
        self._grain = (rng.random_sample((h, w * 2)).astype(np.float32) - 0.5) * 2.0

        # Row and column gains: scanlines + vignette towards the tube edges
        scan = np.where(np.arange(h) % 2 == 0, 1.0, 0.58).astype(np.float32)
        ey = np.abs(np.arange(h, dtype=np.float32) / max(1, h - 1) * 2 - 1)
        ex = np.abs(np.arange(w, dtype=np.float32) / max(1, w - 1) * 2 - 1)
        self._row_gain = scan * (1.0 - 0.25 * ey**4)
        self._col_gain = 1.0 - 0.55 * np.clip((ex - 0.82) / 0.18, 0.0, 1.0) ** 2

        self._grain_off = 0
        self._glitch = -1
        self._glitch_t = 0.0
        self._glitch_seed = 0.0
        self._next_beat = rng.uniform(2.5, 4.0)
        self._last_t = None
        self._bg_key = None

    # --------------------------------------------------------------- signals

    def _signal(self, k: int, tc: np.ndarray) -> np.ndarray:
        """Vertical beam position of trace k at times tc."""
        h = self._h
        amp = h * 0.15
        if k == 0:  # drifting sine with a slow swell in amplitude and pitch
            env = 0.65 + 0.35 * np.sin(tc * 0.37)
            ph = tc * 27.0 + 4.0 * np.sin(tc * 0.21)
            v = np.sin(ph) * env + 0.25 * np.sin(ph * 3.0 + tc)
            c = h * 0.24
        elif k == 1:  # heartbeat: P wave, sharp QRS spike, T wave
            p = np.mod(tc, 0.9) / 0.9
            v = (
                0.18 * np.exp(-(((p - 0.18) / 0.035) ** 2))
                - 0.25 * np.exp(-(((p - 0.36) / 0.012) ** 2))
                + 1.0 * np.exp(-(((p - 0.40) / 0.014) ** 2))
                - 0.45 * np.exp(-(((p - 0.44) / 0.014) ** 2))
                + 0.28 * np.exp(-(((p - 0.66) / 0.05) ** 2))
            )
            v = -(v * 1.6 - 0.25)
            c = h * 0.52
        else:  # sample-and-hold digital line with a little ringing on each step
            slot = np.floor(tc * 9.0)
            lvl = np.floor(_hash(slot) * 5.0) / 2.0 - 1.0
            since = tc * 9.0 - slot
            ring = 0.25 * np.exp(-since * 9.0) * np.cos(since * 40.0)
            v = lvl + ring
            c = h * 0.80
        return c + v * amp

    # ------------------------------------------------------------ simulation

    def _sweep(self, dt: float) -> None:
        """Advance the beam and burn the newly swept columns into the phosphor."""
        w = self._w
        x0 = self._beam
        x1 = x0 + self._SWEEP * dt
        self._beam = x1 % w
        c0, c1 = int(math.floor(x0)), int(math.floor(x1))
        if c1 <= c0:
            return
        cols = np.arange(c0, c1)
        tc = self._time - dt + (cols - x0 + 0.5) / self._SWEEP
        wrap = cols >= w  # the beam flies back and starts a new sweep
        cols = cols % w
        Y = self._Yi
        for k in range(3):
            ys = self._signal(k, tc).astype(np.float32)
            prev = np.empty_like(ys)
            last = self._lasty[k]
            prev[0] = ys[0] if last is None else last
            prev[1:] = ys[:-1]
            prev[wrap & (cols == 0)] = ys[wrap & (cols == 0)]
            self._lasty[k] = float(ys[-1])
            lo = np.minimum(prev, ys) - 1.0
            hi = np.maximum(prev, ys) + 1.0
            core = ((Y >= lo) & (Y <= hi)).astype(np.float32)
            # Vertical strokes are dimmer: the beam moves fast there
            core *= (1.0 / np.maximum(1.0, (hi - lo - 1.0) * 0.3))[None, :]
            col = self._trace_cols[k]
            sub = self._buf[:, cols]
            np.maximum(sub, core[..., None] * col, out=sub)
            self._buf[:, cols] = sub

    def _step(self, dt: float) -> None:
        self._time += dt
        np.multiply(self._buf, math.exp(-dt * self._PERSIST), out=self._buf)
        self._sweep(dt)

        if self._glitch >= 0:
            self._glitch_t += dt
            if self._glitch_t >= _GLITCH_LEN[self._glitch]:
                self._glitch = -1
        self._next_beat -= dt
        if self._next_beat <= 0.0:
            self._next_beat = self._rng.uniform(self._BEAT_MIN, self._BEAT_MAX)
            self._glitch = int(self._rng.randint(4))
            self._glitch_t = 0.0
            self._glitch_seed = float(self._rng.uniform(0, 1000))
        self._grain_off = int(self._rng.randint(0, self._w))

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

        # Dark tube face with a dotted graticule and brighter centre axes
        bg = np.empty((h, w, 3), dtype=np.float32)
        bg[:] = dim * 0.55
        grid = pri * 0.10 + dim * 0.3
        div_x = max(8, w // 24)
        div_y = max(4, h // 8)
        xs = np.arange(w)
        ys = np.arange(h)
        for y in range(0, h, div_y):
            bg[y, xs % 4 == 0] += grid
        for x in range(0, w, div_x):
            bg[ys % 3 == 0, x] += grid
        bg[h // 2, xs % 2 == 0] += grid * 0.8
        bg[ys % 2 == 0, w // 2] += grid * 0.8
        self._bg = bg

        self._trace_cols = [pri, sec, acc]
        self._head = glow_kernel(4, hi * 0.6 + pri * 0.2, 1.4)
        self._grain_col = (hi * 0.5 + dim) / 1.5
        self._blip_col = hi * 0.8 + pri * 0.2

    # ------------------------------------------------------------------ draw

    def _draw_heads(self, frame: np.ndarray) -> None:
        h, w = self._h, self._w
        x = int(self._beam) % w
        r = self._head.shape[0] // 2
        for k in range(3):
            last = self._lasty[k]
            if last is None:
                continue
            y = int(last)
            x0, y0 = x - r, y - r
            fx0, fy0 = max(0, x0), max(0, y0)
            fx1, fy1 = min(w, x0 + 2 * r + 1), min(h, y0 + 2 * r + 1)
            if fx1 > fx0 and fy1 > fy0:
                frame[fy0:fy1, fx0:fx1] += self._head[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0]

    def _draw_glitch(self, frame: np.ndarray) -> np.ndarray:
        g = self._glitch
        if g < 0:
            return frame
        h, w = self._h, self._w
        p = self._glitch_t / _GLITCH_LEN[g]
        env = math.sin(math.pi * min(1.0, p))
        seed = self._glitch_seed
        if g == _TEAR:
            # A band of rows slews sideways, worst in the middle of the band
            c = (seed % 1.0) * h
            band = max(4.0, h * 0.35)
            for y in range(h):
                f = 1.0 - abs(y - c) / band
                if f <= 0:
                    continue
                dx = int(env * f * (22 + 12 * math.sin(y * 0.7 + self._time * 40)))
                if dx:
                    frame[y] = np.roll(frame[y], dx, axis=0)
            frame[..., 0] = np.roll(frame[..., 0], 1, axis=1)
            frame[..., 2] = np.roll(frame[..., 2], -1, axis=1)
        elif g == _ROLL:
            # Vertical hold slips: the picture rolls once with a black blanking bar
            oy = int(p * h) % h
            frame = np.roll(frame, oy, axis=0)
            for d in range(3):
                frame[(oy - 1 - d) % h] *= 0.1
        elif g == _STATIC:
            noise = np.abs(self._grain[:, self._grain_off : self._grain_off + w])
            frame *= 1.0 - 0.5 * env
            frame += noise[..., None] * (self._grain_col * 1.1 * env)
        elif g == _BLIP:
            # Power blip: the picture collapses to a bright line and springs back
            s = max(0.04, 1.0 - env * 0.97)
            c = (h - 1) / 2.0
            src = np.clip(np.round(c + (np.arange(h) - c) / s), 0, h - 1).astype(np.int32)
            inside = np.abs(np.arange(h) - c) <= s * h / 2 + 0.5
            frame = frame[src] * inside[:, None, None]
            frame *= 1.0 + 2.5 * env * (1.0 - s)
            yc = int(c)  # the collapsed raster glows white-hot
            frame[yc] += self._blip_col * env**3
            for dy in (-1, 1):
                if 0 <= yc + dy < h:
                    frame[yc + dy] += self._blip_col * (0.35 * env**3)
        return frame

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        self._build_bg(palette)
        if self._last_t is None or t < self._last_t:
            dt = 1 / 30
        else:
            dt = min(0.1, t - self._last_t)
        self._last_t = t
        if dt > 0:
            self._step(dt)

        frame = self._bg + self._buf
        # Phosphor bloom at half resolution
        small = box_blur(self._buf[::2, ::2], 2)
        frame += np.repeat(np.repeat(small, 2, axis=0), 2, axis=1)[:h, :w] * 1.1
        self._draw_heads(frame)
        frame = self._draw_glitch(frame)

        # Rolling hum bar, scanlines and vignette in one multiply
        hp = (self._time / self._HUM_PERIOD) % 1.0 * (h + 24) - 12
        hum = 1.0 + 0.22 * np.exp(-(((np.arange(h) - hp) / 6.0) ** 2))
        gain = (self._row_gain * hum).astype(np.float32)[:, None] * self._col_gain[None, :]
        frame *= gain[..., None]
        off = self._grain_off
        frame += self._grain[:, off : off + w, None] * (self._grain_col * 0.05)
        return np.clip(frame, 0, 255).astype(np.uint8)


scanlines = _ScanlinesEffect()
