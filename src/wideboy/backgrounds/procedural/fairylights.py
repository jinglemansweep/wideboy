"""Fairy lights: strings of Christmas bulbs draped across the panel.

Three depths of string hang in swaying catenaries over a dark room with soft bokeh.
Each string runs its own light-controller programme (steady, chase, alternate, wave,
twinkle, breathe) and crossfades between them. Every few seconds a surge runs along
the front string, overdriving each bulb as it passes and shedding glitter, and one
front bulb is faulty and flickers.
"""

from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import add_kernel, glow_kernel

# Classic bulb colours: red, green, blue, amber, pink
_CLASSIC = np.array(
    [[255, 36, 30], [30, 230, 70], [50, 110, 255], [255, 170, 20], [255, 70, 190]],
    dtype=np.float32,
)
_WARM_WHITE = np.array([255, 205, 140], dtype=np.float32)

# Bulb sprites as (dx, dy, weight) relative to the wire point. Weight < 0 is the
# socket (drawn dark); weight 2 is the specular highlight.
_BIG_BULB = [
    (0, 1, -1),
    (0, 2, -1),
    (-1, 3, 0.8),
    (0, 3, 1.0),
    (1, 3, 0.8),
    (-1, 4, 0.9),
    (0, 4, 2.0),
    (1, 4, 0.9),
    (-1, 5, 0.75),
    (0, 5, 1.0),
    (1, 5, 0.75),
    (0, 6, 0.7),
]
_SMALL_BULB = [(0, 1, -1), (0, 2, 1.0), (1, 2, 0.7), (0, 3, 0.9), (1, 3, 0.6)]

# Controller programmes
_STEADY, _CHASE, _ALTERNATE, _WAVE, _TWINKLE, _BREATHE = range(6)
_N_MODES = 6


def _bulb_offsets(spec):
    a = np.array(spec, dtype=np.float32)
    return a[:, 0].astype(np.int32), a[:, 1].astype(np.int32), a[:, 2]


class _FairyLightsEffect(Effect):
    name = "fairylights"
    default_palette = "neon"
    tags = ("festive", "calm")

    _MAX_PARTICLES = 300
    _MODE_TIME = (7.0, 11.0)  # seconds per programme
    _FADE = 0.8  # programme crossfade
    _SURGE_GAP = (6.0, 10.0)
    _SURGE_SPEED = 260.0  # px/s
    _N_BOKEH = 18

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        world = np.random.RandomState(2512)
        self._rng = np.random.RandomState(24)
        self._time = 0.0
        self._bg_key = None

        # String layout as fractions of h so any panel height works.
        # (pin_y, sag, span, spacing, kind, colour set, sway phase)
        specs = [
            (0.06, 0.22, 0.17, 7, "dot", "warm", 0.0),
            (0.56, 0.24, 0.21, 7, "dot", "warm", 1.7),
            (0.10, 0.40, 0.25, 17, "small", "palette", 0.9),
            (0.26, 0.54, 0.30, 24, "big", "classic", 2.4),
        ]
        self._strings = []
        for pin_y, sag, span, spacing, kind, cols, phase in specs:
            span_px = max(24.0, span * w) if w >= 200 else max(16.0, w / 2)
            offset = float(world.uniform(0, span_px))
            bx = np.arange(spacing * 0.5 - offset % spacing, w + spacing, spacing, dtype=np.float32)
            bx = bx[(bx >= -2) & (bx < w + 2)]
            n = len(bx)
            self._strings.append(
                {
                    "pin_y": pin_y * h,
                    "sag": sag * h,
                    "span": span_px,
                    "offset": offset,
                    "kind": kind,
                    "cols": cols,
                    "phase": phase,
                    "bx": bx,
                    "ci": (np.arange(n) % (5 if cols != "palette" else 4)).astype(np.int32),
                    "idx": np.arange(n, dtype=np.float32),
                    "ph": world.uniform(0, math.tau, n).astype(np.float32),
                    "rate": world.uniform(1.5, 4.0, n).astype(np.float32),
                    "mode": int(world.randint(0, _N_MODES)),
                    "prev": _STEADY,
                    "mode_t": float(world.uniform(0, 4.0)),
                    "mode_len": float(world.uniform(*self._MODE_TIME)),
                    "b": np.zeros(n, dtype=np.float32),
                }
            )
        self._front = self._strings[-1]
        self._faulty = int(len(self._front["bx"]) * 0.62) if len(self._front["bx"]) else -1
        self._fault_level = 1.0

        self._big = _bulb_offsets(_BIG_BULB)
        self._small = _bulb_offsets(_SMALL_BULB)

        # Bokeh: big soft discs drifting very slowly behind everything
        nb = self._N_BOKEH
        self._bk_x = world.uniform(0, w, nb).astype(np.float32)
        self._bk_y = world.uniform(0, h, nb).astype(np.float32)
        self._bk_vx = world.uniform(-3, 3, nb).astype(np.float32)
        self._bk_r = world.randint(max(3, h // 9), max(4, h // 4), nb)
        self._bk_c = world.randint(0, 4, nb)
        self._bk_ph = world.uniform(0, math.tau, nb).astype(np.float32)

        self._surge_x: float | None = None
        self._surge_dir = 1
        self._surge_timer = 2.5
        self._flash = 0.0

        n = self._MAX_PARTICLES
        self._p_x = np.zeros(n, dtype=np.float32)
        self._p_y = np.zeros(n, dtype=np.float32)
        self._p_vx = np.zeros(n, dtype=np.float32)
        self._p_vy = np.zeros(n, dtype=np.float32)
        self._p_life = np.zeros(n, dtype=np.float32)
        self._p_max = np.ones(n, dtype=np.float32)
        self._p_col = np.zeros((n, 3), dtype=np.float32)
        self._p_cursor = 0

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w

        def mix(base, col, k=0.2) -> np.ndarray:
            return np.array(base, dtype=np.float32) * (1 - k) + np.array(col, dtype=np.float32) * k

        top = mix((2, 2, 8), palette.dim, 0.25)
        bottom = mix((10, 6, 18), palette.dim, 0.3)
        f = (np.arange(h, dtype=np.float32) / max(1, h - 1))[:, None, None]
        self._bg = np.repeat(top * (1 - f) + bottom * f, w, axis=1).astype(np.float32)

        roles = [palette.primary, palette.secondary, palette.accent, palette.highlight]
        pal = np.array(roles, dtype=np.float32)
        # Keep palette bulbs bright enough to read as lit glass
        peak = np.maximum(pal.max(axis=1, keepdims=True), 1.0)
        pal = pal * np.maximum(1.0, 220.0 / peak)
        classic = _CLASSIC * 0.8 + np.array(roles + [palette.primary], dtype=np.float32) * 0.2
        warm = mix(_WARM_WHITE, palette.highlight, 0.2)[None, :]
        self._colsets = {"classic": classic, "palette": np.clip(pal, 0, 255), "warm": warm}
        self._wire_col = mix((16, 34, 18), palette.dim, 0.2)
        self._wire_hi = mix((24, 44, 26), palette.secondary, 0.15)
        self._socket_col = mix((24, 50, 26), palette.dim, 0.15)

        self._glows = {
            name: [glow_kernel(r, c, fo) for c in cols]
            for name, cols, r, fo in (
                ("classic", classic, 10, 3.2),
                ("palette", self._colsets["palette"], 7, 2.4),
            )
        }
        # Bokeh discs: flat interior, soft rim
        self._bokeh = []
        for r in sorted(set(int(x) for x in self._bk_r)):
            g = np.arange(-r, r + 1, dtype=np.float32)
            d = np.sqrt(g[:, None] ** 2 + g[None, :] ** 2)
            disc = np.clip((r - d) / 1.5, 0, 1) * (0.55 + 0.45 * np.clip(d / r, 0, 1))
            self._bokeh.append((r, disc.astype(np.float32)))
        self._bokeh = dict(self._bokeh)
        self._bk_cols = pal * 0.07

    # --------------------------------------------------------------- geometry

    def _wire_y(self, s: dict, x: np.ndarray) -> np.ndarray:
        """Catenary-ish parabola between pins, with the sag breathing in a draught."""
        u = ((x + s["offset"]) % s["span"]) / s["span"]
        sway = 1.0 + 0.07 * math.sin(self._time * 0.6 + s["phase"])
        return s["pin_y"] + s["sag"] * sway * 4.0 * u * (1.0 - u)

    # -------------------------------------------------------------- programmes

    def _mode_b(self, s: dict, mode: int) -> np.ndarray:
        t = self._time
        i, ph = s["idx"], s["ph"]
        if mode == _STEADY:
            return 0.85 + 0.15 * np.sin(t * 3.0 + ph)
        if mode == _CHASE:
            return 0.1 + 0.9 * (0.5 + 0.5 * np.cos(math.tau * (i / 3.0 - t * 1.1))) ** 4
        if mode == _ALTERNATE:
            return 0.08 + 0.92 * (0.5 + 0.5 * np.sin(t * 2.4 + math.pi * (i % 2))) ** 2
        if mode == _WAVE:
            return 0.12 + 0.88 * (0.5 + 0.5 * np.sin(i * 0.45 - t * 3.0)) ** 2
        if mode == _TWINKLE:
            return 0.2 + 0.8 * np.clip(np.sin(t * s["rate"] + ph), 0, 1) ** 6
        # _BREATHE: colour groups breathe in turn
        return 0.12 + 0.88 * (0.5 + 0.5 * np.sin(t * 1.3 - s["ci"] * 1.3)) ** 2

    # -------------------------------------------------------------- particles

    def _emit(self, x, y, vx, vy, life, col) -> None:
        n = len(np.atleast_1d(life))
        idx = (self._p_cursor + np.arange(n)) % self._MAX_PARTICLES
        self._p_cursor = int((self._p_cursor + n) % self._MAX_PARTICLES)
        self._p_x[idx] = x
        self._p_y[idx] = y
        self._p_vx[idx] = vx
        self._p_vy[idx] = vy
        self._p_life[idx] = life
        self._p_max[idx] = life
        self._p_col[idx] = col

    def _update_particles(self, dt: float) -> None:
        alive = self._p_life > 0
        if not alive.any():
            return
        drag = 1.0 - min(1.0, 2.0 * dt)
        self._p_vx[alive] *= drag
        self._p_vy[alive] = self._p_vy[alive] * drag + 22.0 * dt
        self._p_x[alive] += self._p_vx[alive] * dt
        self._p_y[alive] += self._p_vy[alive] * dt
        self._p_life[alive] -= dt
        self._p_life[alive & (self._p_y > self._h + 1)] = 0

    def _draw_particles(self, frame: np.ndarray) -> None:
        idx = np.flatnonzero(self._p_life > 0)
        if not len(idx):
            return
        h, w = self._h, self._w
        a = self._p_life[idx] / self._p_max[idx]
        # Glitter glints: brightness flickers per particle
        glint = 0.5 + 0.5 * np.sin(self._time * 23.0 + idx * 1.7)
        x = self._p_x[idx].astype(np.int32)
        y = self._p_y[idx].astype(np.int32)
        m = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        if m.any():
            c = self._p_col[idx[m]] * (a[m] * (0.4 + 0.8 * glint[m]))[:, None]
            np.add.at(frame, (y[m], x[m]), c)

    # ------------------------------------------------------------- simulation

    def _step(self, dt: float) -> None:
        self._time += dt
        rng = self._rng

        for s in self._strings:
            s["mode_t"] += dt
            if s["mode_t"] >= s["mode_len"]:
                s["prev"] = s["mode"]
                s["mode"] = (s["mode"] + 1 + int(rng.randint(0, _N_MODES - 1))) % _N_MODES
                s["mode_t"] = 0.0
                s["mode_len"] = float(rng.uniform(*self._MODE_TIME))
            k = min(1.0, s["mode_t"] / self._FADE)
            b = self._mode_b(s, s["mode"])
            if k < 1.0:
                b = b * k + self._mode_b(s, s["prev"]) * (1 - k)
            s["b"] = b.astype(np.float32)

        # Surge along the front string
        front = self._front
        if self._surge_x is None:
            self._surge_timer -= dt
            if self._surge_timer <= 0:
                self._surge_dir = 1 if rng.rand() < 0.5 else -1
                self._surge_x = -40.0 if self._surge_dir > 0 else self._w + 40.0
        else:
            prev = self._surge_x
            self._surge_x += self._surge_dir * self._SURGE_SPEED * dt
            lo, hi = min(prev, self._surge_x), max(prev, self._surge_x)
            hit = np.flatnonzero((front["bx"] >= lo) & (front["bx"] < hi))
            if len(hit):
                cols = self._colsets["classic"][front["ci"][hit]]
                ys = self._wire_y(front, front["bx"][hit]) + 4
                for j in range(len(hit)):
                    n = 10
                    self._emit(
                        front["bx"][hit[j]] + rng.uniform(-1.5, 1.5, n),
                        ys[j] + rng.uniform(-1, 1, n),
                        rng.uniform(-25, 25, n) + self._surge_dir * 15,
                        rng.uniform(-30, 0, n),
                        rng.uniform(0.6, 1.6, n),
                        cols[j] * 1.1 + 60,
                    )
            if not (-60 <= self._surge_x <= self._w + 60):
                self._surge_x = None
                self._surge_timer = float(rng.uniform(*self._SURGE_GAP))
                self._flash = 1.0  # whole display blinks on as the surge lands
        if self._surge_x is not None:
            d = (front["bx"] - self._surge_x) / 28.0
            front["b"] = front["b"] + 1.6 * np.exp(-d * d)
        if self._flash > 0.01:
            if self.flash_enabled:  # every bulb blinks on together
                for s in self._strings:
                    s["b"] = np.maximum(s["b"], 1.15 * self._flash)
            self._flash *= math.exp(-dt * 3.5)

        # Faulty bulb: mostly fine, sometimes stutters and fizzes
        if self._faulty >= 0:
            if rng.rand() < dt * 0.35:
                self._fault_level = 0.0
            if self._fault_level < 1.0:
                self._fault_level = min(1.0, self._fault_level + dt * 0.5)
                on = rng.rand() < 0.35 + 0.6 * self._fault_level
                front["b"][self._faulty] *= 1.0 if on else 0.05
                if on and rng.rand() < dt * 6:
                    fx = float(front["bx"][self._faulty])
                    fy = float(self._wire_y(front, np.array([fx]))[0]) + 2
                    self._emit(
                        fx,
                        fy,
                        rng.uniform(-20, 20, 3),
                        rng.uniform(-20, 5, 3),
                        rng.uniform(0.2, 0.5, 3),
                        np.array([255, 230, 170], dtype=np.float32),
                    )

        self._bk_x = (self._bk_x + self._bk_vx * dt) % max(1, self._w)
        self._update_particles(dt)

    # ----------------------------------------------------------------- render

    def _draw_bokeh(self, frame: np.ndarray) -> None:
        h, w = self._h, self._w
        t = self._time
        for j in range(self._N_BOKEH):
            r = int(self._bk_r[j])
            disc = self._bokeh[r]
            cx, cy = int(self._bk_x[j]), int(self._bk_y[j])
            amp = 0.6 + 0.4 * math.sin(t * 0.5 + float(self._bk_ph[j]))
            col = self._bk_cols[self._bk_c[j]] * amp
            x0, y0 = cx - r, cy - r
            fx0, fy0 = max(0, x0), max(0, y0)
            fx1, fy1 = min(w, x0 + 2 * r + 1), min(h, y0 + 2 * r + 1)
            if fx1 > fx0 and fy1 > fy0:
                sub = disc[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0]
                frame[fy0:fy1, fx0:fx1] += sub[..., None] * col

    def _draw_wire(self, frame: np.ndarray, s: dict) -> None:
        h, w = self._h, self._w
        xs = np.arange(w, dtype=np.float32)
        y = self._wire_y(s, xs)
        y0 = np.floor(y).astype(np.int32)
        f = (y - y0)[:, None]
        col = np.where((np.arange(w) % 3 == 0)[:, None], self._wire_hi, self._wire_col)
        xi = np.arange(w)
        for yy, a in ((y0, 1 - f), (y0 + 1, f)):
            m = (yy >= 0) & (yy < h)
            frame[yy[m], xi[m]] = frame[yy[m], xi[m]] * (1 - a[m]) + col[m] * a[m]

    def _draw_string(self, frame: np.ndarray, s: dict) -> None:
        h, w = self._h, self._w
        bx = s["bx"]
        if not len(bx):
            return
        by = self._wire_y(s, bx)
        b = s["b"]
        cols = self._colsets[s["cols"]][s["ci"] % len(self._colsets[s["cols"]])]

        if s["kind"] == "dot":
            # Tiny warm LEDs on wire: one pixel plus a soft cross
            xi = bx.astype(np.int32)
            yi = (by + 1).astype(np.int32)
            lit = cols * np.clip(b, 0, 1.6)[:, None]
            for ox, oy, k in ((0, 0, 1.0), (-1, 0, 0.3), (1, 0, 0.3), (0, -1, 0.25), (0, 1, 0.3)):
                px, py = xi + ox, yi + oy
                m = (px >= 0) & (px < w) & (py >= 0) & (py < h)
                np.add.at(frame, (py[m], px[m]), lit[m] * k)
            return

        dx, dy, wt = self._big if s["kind"] == "big" else self._small
        xi = bx.astype(np.int32)[:, None] + dx[None, :]
        yi = by.astype(np.int32)[:, None] + dy[None, :]
        m = (xi >= 0) & (xi < w) & (yi >= 0) & (yi < h)
        bb = np.clip(b, 0, 2.0)[:, None]
        glass = np.maximum(wt, 0)[None, :]
        # Unlit glass keeps a hint of its colour; lit glass saturates toward white
        lum = (0.12 + 0.88 * np.minimum(bb, 1.0)) * np.minimum(glass, 1.0)
        pix = cols[:, None, :] * lum[..., None]
        # Overdrive brightens the glass in its own colour; only the glint goes white
        over = np.maximum(0, bb - 0.8) * np.minimum(glass, 1.0)
        pix = pix * (1 + 0.6 * over[..., None]) + 25.0 * over[..., None]
        pix = pix + 160.0 * (over * (wt[None, :] >= 2.0))[..., None]
        socket = (wt < 0)[None, :].repeat(len(bx), 0)
        pix[socket] = self._socket_col
        frame[yi[m], xi[m]] = pix[m]

        glows = self._glows[s["cols"]]
        gy = 4 if s["kind"] == "big" else 2
        for j in np.flatnonzero(b > 0.15):
            x = int(bx[j])
            if -10 <= x < w + 10:
                add_kernel(frame, glows[s["ci"][j] % len(glows)], x, int(by[j]) + gy, 0.75 * b[j])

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
        self._draw_bokeh(frame)
        for s in self._strings:  # back to front
            self._draw_wire(frame, s)
            self._draw_string(frame, s)
        self._draw_particles(frame)
        return np.clip(frame, 0, 255).astype(np.uint8)


fairylights = _FairyLightsEffect()
