"""Skeleton procedural effect. Copy to src/wideboy/backgrounds/procedural/<name>.py.

Rename _TemplateEffect / template, set name/default_palette/tags, then replace TODOs.
"""

from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import ramp_lut

# Particle kinds and per-kind physics (index by kind)
_SPARK, _SMOKE = 0, 1
_ADDITIVE = np.array([True, False])
_GRAVITY = np.array([30.0, -8.0], dtype=np.float32)
_DRAG = np.array([1.0, 1.5], dtype=np.float32)

# Colour ramp: index 0 = dying, last = fresh
_SPARK_RAMP = np.array(
    [[40, 10, 4], [220, 90, 20], [255, 200, 80], [255, 255, 220]],
    dtype=np.float32,
)


class _TemplateEffect(Effect):
    name = "template"  # TODO
    default_palette = "neon"  # TODO: neon muted ocean sunset forest mono
    tags = ("abstract",)  # TODO: reuse existing tags where possible

    _MAX_PARTICLES = 400
    _BEAT = 3.0  # seconds between beats

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        world = np.random.RandomState(1234)  # fixed: reproducible screenshots
        # TODO: build world / bake static layers / compile sprites with `world`
        self._stars = [
            (int(world.randint(0, w)), int(world.randint(0, h // 2)), world.uniform(0, math.tau))
            for _ in range(40)
        ]
        self._rng = np.random.RandomState(7)  # runtime events
        self._time = 0.0
        self._beat_timer = 1.0
        self._flash = 0.0
        self._bg_key = None

        n = self._MAX_PARTICLES
        self._p_x = np.zeros(n, dtype=np.float32)
        self._p_y = np.zeros(n, dtype=np.float32)
        self._p_vx = np.zeros(n, dtype=np.float32)
        self._p_vy = np.zeros(n, dtype=np.float32)
        self._p_life = np.zeros(n, dtype=np.float32)
        self._p_max = np.ones(n, dtype=np.float32)
        self._p_kind = np.zeros(n, dtype=np.int32)
        self._p_cursor = 0

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w

        def mix(base: tuple[float, float, float], col) -> np.ndarray:
            return np.array(base, dtype=np.float32) * 0.8 + np.array(col, dtype=np.float32) * 0.2

        top = mix((4, 4, 16), palette.dim)  # TODO: scene colours
        bottom = mix((24, 16, 48), palette.primary)
        f = (np.arange(h, dtype=np.float32) / max(1, h - 1))[:, None, None]
        self._bg = np.repeat(top * (1 - f) + bottom * f, w, axis=1).astype(np.float32)
        self._smoke_col = mix((70, 66, 74), palette.secondary)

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

    def _burst(self, x: float, y: float, n: int, kind: int, speed: float, life: float) -> None:
        rng = self._rng
        ang = rng.uniform(0, math.tau, n)
        sp = rng.uniform(speed * 0.2, speed, n)
        self._emit(
            x, y, np.cos(ang) * sp, np.sin(ang) * sp * 0.7, rng.uniform(life * 0.5, life, n), kind
        )

    def _update_particles(self, dt: float) -> None:
        alive = self._p_life > 0
        if not alive.any():
            return
        k = self._p_kind[alive]
        drag = 1.0 - np.minimum(1.0, _DRAG[k] * dt)
        self._p_vx[alive] *= drag
        self._p_vy[alive] = self._p_vy[alive] * drag + _GRAVITY[k] * dt
        self._p_x[alive] += self._p_vx[alive] * dt
        self._p_y[alive] += self._p_vy[alive] * dt
        self._p_life[alive] -= dt

    def _draw_particles(self, frame: np.ndarray, additive: bool) -> None:
        h, w = self._h, self._w
        sel = (self._p_life > 0) & (_ADDITIVE[self._p_kind] == additive)
        if not sel.any():
            return
        idx = np.flatnonzero(sel)
        a = self._p_life[idx] / self._p_max[idx]
        x = self._p_x[idx].astype(np.int32)
        y = self._p_y[idx].astype(np.int32)
        m = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        if not m.any():
            return
        if additive:
            np.add.at(frame, (y[m], x[m]), ramp_lut(_SPARK_RAMP, a[m]))
        else:
            alpha = (0.5 * a[m])[:, None]
            frame[y[m], x[m]] = frame[y[m], x[m]] * (1 - alpha) + self._smoke_col * alpha

    # ------------------------------------------------------------- simulation

    def _step(self, dt: float) -> None:
        self._time += dt
        self._beat_timer -= dt
        if self._beat_timer <= 0:  # TODO: replace with the effect's beats
            self._beat_timer = self._BEAT * float(self._rng.uniform(0.7, 1.3))
            x = float(self._rng.uniform(self._w * 0.1, self._w * 0.9))
            y = float(self._rng.uniform(self._h * 0.3, self._h * 0.7))
            self._burst(x, y, 40, _SPARK, 90.0, 0.8)
            self._burst(x, y, 12, _SMOKE, 15.0, 1.6)
            self._flash = min(1.0, self._flash + 0.4)
        self._flash *= math.exp(-dt * 6.0)
        self._update_particles(dt)

    # ----------------------------------------------------------------- render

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
        frame = self._bg.copy()

        for sx, sy, ph in self._stars:
            frame[sy, sx] += 60 + 60 * math.sin(self._time * 2.0 + ph)

        # TODO: draw passes back-to-front
        self._draw_particles(frame, additive=False)
        self._draw_particles(frame, additive=True)

        if self._flash > 0.02:
            frame += np.array([255, 220, 180], dtype=np.float32) * (self._flash * 0.25)

        return np.clip(frame, 0, 255).astype(np.uint8)


template = _TemplateEffect()
