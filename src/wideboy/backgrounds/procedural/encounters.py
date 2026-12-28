"""Encounters: a vast mothership hovers over a landing site, trading a five-note tune.

The ship's underside fills the top of the panel: stepped decks studded with
twinkling lights, a central bulge, and a chain of coloured light pods along its
lower edge that bathe the hull, sky and ground in light. A mesa-like tower and the
landing site sit below. Two light boards on the ground play the five-note motif
(Re, Mi, Do, low Do, Sol), each note a colour, and pulses of light rise to the ship.
The ship echoes each phrase back sector by sector, with a deep shudder on the low
note. The exchange speeds up over a few rounds, then breaks into a free-form jam
with colour runs chasing round the rim, and builds to a blinding flare before
settling back to an idle shimmer.
"""

from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

# The motif, as indices into the note colours: Re Mi Do Do(low) Sol
_MOTIF = (0, 1, 2, 3, 4)
_NOTE_BASE = np.array(
    [
        (255, 60, 170),  # Re: pink
        (255, 140, 30),  # Mi: orange
        (255, 226, 60),  # Do: yellow
        (40, 170, 255),  # low Do: blue
        (180, 100, 255),  # Sol: violet
    ],
    dtype=np.float32,
)
_LOW_NOTE = 3
_WHITE = np.array([255, 245, 230], dtype=np.float32)

# Sequencer event kinds
_HUMAN, _SHIP, _FLARE, _END = 0, 1, 2, 3

# Scene materials (baked per pixel, coloured per palette)
_M_SKY, _M_ROCK, _M_GROUND, _M_PAD, _M_FRAME, _M_HULL, _M_FIGURE = range(7)
_M_COUNT = 7


class _EncountersEffect(Effect):
    name = "encounters"
    default_palette = "neon"
    tags = ("calm", "nostalgic", "retro")

    _POD_SPACING = 12
    _MAX_HEADS = 10
    _MAX_PULSES = 48
    _ROUND_NOTE = (0.55, 0.4, 0.28)  # note length per call/echo round
    _JAM = 12.0
    _REST = 4.0
    # Light sources as separable Gaussians: (sigma_x, sigma_y, y offset, weight)
    _POD_GLOW = (4.0, 2.5, 1.0, 0.5)
    _POD_HAZE = (20.0, 9.0, 7.0, 0.13)
    _CELL_GLOW = (7.0, 4.0, 0.0, 0.5)

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        world = np.random.RandomState(1977)
        self._rng = np.random.RandomState(5)
        self._time = 0.0
        self._bg_key = None

        xs = np.arange(w, dtype=np.float32)
        cx = w * 0.5
        # Hull silhouette: a wide shallow rim with a deeper central bulge
        rim = h * 0.30 + h * 0.13 * (1 - ((xs - cx) / (w * 0.56)) ** 2)
        a = w * 0.21
        u = np.clip(1 - ((xs - cx) / a) ** 2, 0.0, 1.0)
        rim_c = h * 0.43
        bulge = np.where(u > 0, rim_c + h * 0.22 * u**0.75, 0.0)
        self._hull_yf = np.maximum(rim, bulge).astype(np.float32)
        self._hull_y = self._hull_yf.astype(np.int32)  # first non-hull row per column
        self._bulge_a = a
        self._G = G = max(0, min(h - 1, h - 6))  # ground line

        # Light pods along the lower edge of the hull
        n = max(8, w // self._POD_SPACING)
        self._n = n
        px = ((np.arange(n) + 0.5) * w / n).astype(np.int32)
        py = np.maximum(1, self._hull_y[px] - 1)
        self._pod_x, self._pod_y = px, py
        self._pod_sector = np.minimum(4, (px * 5) // w)
        self._pod_val = np.zeros(n, dtype=np.float32)
        self._pod_col = np.tile(_WHITE, (n, 1))
        self._pod_ph = (np.arange(n) * 0.35).astype(np.float32)
        # Pod core pixels: 3 wide x 2 tall, centre brightest
        ox = np.array([-1, 0, 1, -1, 0, 1])
        oy = np.array([-1, -1, -1, 0, 0, 0])
        self._core_x = np.clip(px[:, None] + ox[None, :], 0, w - 1)
        self._core_y = np.clip(py[:, None] + oy[None, :], 0, h - 1)
        self._core_w = np.array([0.5, 0.8, 0.5, 0.8, 1.0, 0.8], dtype=np.float32)

        # Light boards: 5 note columns x 2 rows (top: ground notes, bottom: ship), two boards
        cw, ch = 8, 3
        bw = 5 * (cw + 1) - 1
        bx0s = [int(w * 0.15), w - int(w * 0.15) - bw]
        top = G - 2 * (ch + 1)
        self._cells = []  # (board, row, note, x0, y0, x1, y1)
        for b, bx in enumerate(bx0s):
            for row in range(2):
                for note in range(5):
                    x0 = bx + note * (cw + 1)
                    y0 = top + row * (ch + 1)
                    # Clamped to the frame so tiny canvases never wrap or overrun
                    cx0, cx1 = min(max(0, x0), w), min(max(0, x0 + cw), w)
                    cy0, cy1 = min(max(0, y0), h), min(max(0, y0 + ch), h)
                    self._cells.append((b, row, note, cx0, cy0, cx1, cy1))
        self._board_box = [
            (max(0, bx - 1), min(max(0, top - 1), h), min(w, bx + bw + 1), G) for bx in bx0s
        ]
        self._board_val = np.zeros((2, 5), dtype=np.float32)  # 0 ship, 1 ground notes

        # Horizontal light profiles: pod glow and haze, and board cells (per board)
        def gauss_x(x0: float, sx: float, x: np.ndarray) -> np.ndarray:
            # Exponents clamped so far tails stay out of float32 denormals
            return np.exp(np.maximum(-0.5 * ((x - x0) / sx) ** 2, -20)).astype(np.float32)

        self._gx_glow = np.array([gauss_x(x, self._POD_GLOW[0], xs) for x in px])
        self._gx_haze = np.array([gauss_x(x, self._POD_HAZE[0], xs) for x in px])

        # Twinkling hull lights (unique pixels) and stars in the visible sky
        yy, xx = np.mgrid[0:h, 0:w]
        hull = yy < self._hull_y[None, :]
        v = self._hull_y[None, :] - yy  # rows above the lower edge
        seams = hull & np.isin(v, (3, 8, 14, 21))
        scatter = hull & (v > 2) & (world.rand(h, w) < 0.011)
        hidx = np.flatnonzero((seams & (world.rand(h, w) < 0.3) | scatter).ravel())
        k = len(hidx)
        pick = world.choice(hidx, k, replace=False) if k else np.array([], dtype=np.int64)
        self._hl_y, self._hl_x = np.divmod(pick, w)
        warm = world.rand(k) < 0.6
        self._hl_col = np.where(
            warm[:, None], np.array([255, 170, 80.0]), np.array([210, 225, 255.0])
        ).astype(np.float32)
        self._hl_amp = world.uniform(0.12, 0.45, k).astype(np.float32)
        self._hl_ph = world.uniform(0, math.tau, k).astype(np.float32)
        self._hl_fr = world.uniform(0.5, 3.0, k).astype(np.float32)

        sky = (~hull) & (yy < G - 4)
        sidx = np.flatnonzero(sky.ravel())
        k = min(len(sidx), w // 10)
        pick = world.choice(sidx, k, replace=False) if k else np.array([], dtype=np.int64)
        self._st_y, self._st_x = np.divmod(pick, w)
        self._st_ph = world.uniform(0, math.tau, k).astype(np.float32)
        self._st_amp = world.uniform(20, 70, k).astype(np.float32)

        # Mesa tower on the left, a lower butte on the right
        self._mesas = [
            (int(w * 0.055), int(h * 0.34), 0.013, 0.036),
            (int(w * 0.94), int(h * 0.66), 0.028, 0.05),
        ]
        # Landing pad markers along the ground under the ship
        self._pad_x = np.arange(int(w * 0.33), int(w * 0.67), 16, dtype=np.int32)
        n_people = w // 60
        lo, hi = int(w * 0.36), int(w * 0.64)
        self._people = (
            [int(x) for x in world.randint(lo, hi, n_people)] if n_people and hi > lo else []
        )

        self._bake_scene()
        self._bake_light()

        # Sequencer
        self._events: list[tuple[float, int, int]] = []
        self._ev_i = 0
        self._ct = 0.0
        self._new_cycle()

        self._flash = 0.0
        self._shake = 0.0
        self._haze_boost = 0.0
        self._jam = 0.0
        m = self._MAX_HEADS
        self._hd_pos = np.zeros(m, dtype=np.float32)
        self._hd_vel = np.zeros(m, dtype=np.float32)
        self._hd_life = np.zeros(m, dtype=np.float32)
        self._hd_note = np.zeros(m, dtype=np.int32)
        m = self._MAX_PULSES
        self._pl_x = np.zeros(m, dtype=np.int32)
        self._pl_y = np.zeros(m, dtype=np.float32)
        self._pl_note = np.zeros(m, dtype=np.int32)
        self._pl_alive = np.zeros(m, dtype=bool)
        self._pl_cursor = 0

    def _new_cycle(self) -> None:
        """Script one ~40 s performance: call/echo rounds, a jam, a flare, rest."""
        rng = self._rng
        ev: list[tuple[float, int, int]] = []
        t = 1.5
        for d in self._ROUND_NOTE:
            for note in _MOTIF:
                ev.append((t, _HUMAN, note))
                t += d
            t += 0.6
            for note in _MOTIF:
                ev.append((t, _SHIP, note))
                t += d
            t += 0.9
        self._jam_start = t
        end = t + self._JAM
        while t < end:
            k = (t - self._jam_start) / self._JAM
            ev.append((t, _HUMAN if rng.rand() < 0.4 else _SHIP, int(rng.randint(0, 5))))
            t += float(rng.uniform(0.18, 0.36)) * (1.0 - 0.55 * k)
        self._jam_end = t
        ev.append((t, _FLARE, 0))
        ev.append((t + self._REST, _END, 0))
        self._events = ev
        self._ev_i = 0
        self._ct = 0.0

    def _bake_scene(self) -> None:
        """Palette-independent scene layout: a material id and a shade per pixel."""
        h, w, G = self._h, self._w, self._G
        xs = np.arange(w)
        mat = np.full((h, w), _M_SKY, dtype=np.int8)
        shade = np.ones((h, w), dtype=np.float32)
        lmask = np.ones((h, w), dtype=np.float32)

        # Distant ridge and mesas
        ridge = G - 2 - 2 * (0.5 + 0.5 * np.sin(xs * 0.013) * np.sin(xs * 0.031 + 1))
        below = np.arange(h)[:, None] >= ridge.astype(np.int32)[None, :]
        mat[below] = _M_ROCK
        shade[below] = 0.8
        for mx, top, top_hw, base_hw in self._mesas:
            for y in range(max(0, top), G):
                k = ((y - top) / max(1, G - top)) ** 3.5
                hw = int(w * (top_hw + (base_hw - top_hw) * k))
                x0, x1 = max(0, mx - hw), min(w, mx + hw + 1)
                if x1 <= x0:
                    continue
                mat[y, x0:x1] = _M_ROCK
                shade[y, x0:x1] = 0.85 + 0.15 * ((np.arange(x0, x1) // 2) % 2)
                lmask[y, x0:x1] = 0.3

        # Ground with a pale landing pad, and a few figures on it
        mat[G:] = _M_GROUND
        shade[G:] = 1.0
        p0, p1 = int(w * 0.32), int(w * 0.68)
        mat[G:, p0:p1] = _M_PAD
        shade[G, p0:p1] = 1.3
        lmask[G:] = 1.1
        for x in self._people:
            mat[max(0, G - 2) : G, x] = _M_FIGURE
            lmask[max(0, G - 2) : G, x] = 0.05

        # Light-board frames and gantry poles
        for x0, y0, x1, y1 in self._board_box:
            mat[max(0, y0) : y1, max(0, x0) : min(w, x1)] = _M_FRAME
            shade[max(0, y0) : y1, max(0, x0) : min(w, x1)] = 1.0
            lmask[max(0, y0) : y1, max(0, x0) : min(w, x1)] = 0.25
            for gx in (x0 - 6, x1 + 5):
                if 0 <= gx < w:
                    mat[max(0, y0 - 6) : G, gx] = _M_FRAME
                    shade[max(0, y0 - 6) : G, gx] = 1.6
                    rows = slice(max(0, y0 - 6), G, 3)
                    mat[rows, max(0, gx - 1) : min(w, gx + 2)] = _M_FRAME
                    shade[rows, max(0, gx - 1) : min(w, gx + 2)] = 1.6

        # Hull: dark stepped decks, seams, panels, brighter toward the lit edge
        yy = np.arange(h)[:, None]
        hy = self._hull_y[None, :]
        hull = yy < hy
        v = (hy - yy).astype(np.float32)
        hs = 0.55 + 0.3 * np.exp(-v / 5.0) + 0.5 * (v <= 1)
        hs = np.where(np.isin(v, (3, 8, 14, 21)), hs * 1.6, hs)
        world = np.random.RandomState(77)
        panel = np.ones(w, dtype=np.float32)
        x = 0
        while x < w:
            pw = int(world.randint(5, 16))
            panel[x : x + pw] = world.uniform(0.82, 1.12)
            panel[x] = 0.6
            x += pw
        cx = w * 0.5
        bul = (np.abs(xs - cx) < self._bulge_a)[None, :] & (v < h * 0.25)
        spoke = (((xs - cx) // 9) % 2 == 0)[None, :]
        hs = hs * panel[None, :] * np.where(bul & spoke, 1.12, 1.0)
        mat[hull] = _M_HULL
        shade = np.where(hull, hs, shade)
        lmask = np.where(hull, 0.3, lmask)

        self._mat = mat
        # Index into a (material, row) colour table, so the sky can carry a gradient
        self._lut_idx = (mat.astype(np.int32) * h + yy).ravel()
        self._shade = shade[..., None].astype(np.float32)
        self._lmask = lmask[..., None].astype(np.float32)
        self._sky_f = (np.arange(h, dtype=np.float32) / max(1, h - 1))[:, None, None]

    def _bake_light(self) -> None:
        """Vertical light profiles, with the light mask and weights folded in.

        The light field is a sum of (per-column colour line) x (baked profile), which
        avoids a large per-frame matmul (very slow on the Pi). Each pod's light sits on
        the hull edge, so its vertical profile follows the edge in every column.
        """
        h, w = self._h, self._w
        ys = np.arange(h, dtype=np.float32)[:, None]
        lmask = self._lmask[..., 0]

        def band(sx_sy_off_wt: tuple, y0: np.ndarray) -> tuple[slice, np.ndarray]:
            _, sy, off, wt = sx_sy_off_wt
            prof = np.exp(np.maximum(-0.5 * ((ys - y0 - off) / sy) ** 2, -20)) * lmask * wt
            rows = np.flatnonzero(prof.max(axis=1) > 2e-3)
            sl = slice(int(rows[0]), int(rows[-1]) + 1) if len(rows) else slice(0, 0)
            return sl, np.ascontiguousarray(prof[sl], dtype=np.float32)

        edge = (self._hull_yf - 1.0)[None, :]
        self._glow_rows, self._glow_prof = band(self._POD_GLOW, edge)
        self._haze_rows, self._haze_prof = band(self._POD_HAZE, edge)

        # Board cells light only the area around their board
        sx, sy, _, wt = self._CELL_GLOW
        self._cell_light = []  # (rows, cols, gx per row (5, xl), profile per row (r, xl))
        for b, (bx0, by0, bx1, _) in enumerate(self._board_box):
            xa, xb = max(0, int(bx0 - 3 * sx)), min(w, int(bx1 + 3 * sx))
            ya = max(0, int(by0 - 3 * sy))
            if xb <= xa or ya >= h:
                continue
            xl = np.arange(xa, xb, dtype=np.float32)
            gxs, profs = [], []
            for row in range(2):
                cells = [c for c in self._cells if c[0] == b and c[1] == row]
                centres = np.array([(c[3] + c[5]) / 2 for c in cells], dtype=np.float32)
                gx = np.exp(np.maximum(-0.5 * ((xl[None, :] - centres[:, None]) / sx) ** 2, -20))
                gxs.append(gx.astype(np.float32))
                cy = (cells[0][4] + cells[0][6]) / 2
                py = np.exp(-0.5 * ((ys[ya:] - cy) / sy) ** 2) * wt
                profs.append(np.ascontiguousarray(py * lmask[ya:, xa:xb], dtype=np.float32))
            self._cell_light.append((slice(ya, h), slice(xa, xb), gxs, profs))

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key

        def mix(base, col, k=0.2) -> np.ndarray:
            return np.array(base, dtype=np.float32) * (1 - k) + np.array(col, dtype=np.float32) * k

        roles = (
            palette.secondary,
            palette.accent,
            palette.primary,
            palette.primary,
            palette.highlight,
        )
        self._note_col = np.array([mix(_NOTE_BASE[i], roles[i]) for i in range(5)], np.float32)
        self._idle_col = mix((255, 214, 170), palette.accent, 0.15)

        h, w = self._h, self._w
        lut = np.zeros((_M_COUNT, h, 3), dtype=np.float32)
        f = self._sky_f[:, :, 0]
        lut[_M_SKY] = (
            mix((4, 6, 18), palette.dim, 0.25) * (1 - f) + mix((22, 16, 40), palette.dim, 0.25) * f
        )
        lut[_M_ROCK] = mix((26, 20, 26), palette.dim)
        lut[_M_GROUND] = mix((30, 26, 24), palette.dim)
        lut[_M_PAD] = mix((44, 42, 46), palette.secondary, 0.1)
        lut[_M_FRAME] = mix((14, 14, 18), palette.dim)
        lut[_M_HULL] = mix((30, 30, 40), palette.dim, 0.25)
        lut[_M_FIGURE] = 4.0
        bg = np.take(lut.reshape(-1, 3), self._lut_idx, axis=0).reshape(h, w, 3)
        bg *= self._shade
        self._bg = bg
        self._pad_col = mix((255, 190, 90), palette.accent, 0.2)

    # ------------------------------------------------------------- simulation

    def _trigger(self, kind: int, note: int) -> None:
        if kind == _HUMAN:
            self._board_val[1, note] = 1.0
            # A pulse of light rises from each board's note column
            for b in range(2):
                cell = self._cells[b * 10 + 5 + note]
                i = self._pl_cursor
                self._pl_cursor = (i + 1) % self._MAX_PULSES
                self._pl_x[i] = min(max(0, (cell[3] + cell[5]) // 2), self._w - 1)
                self._pl_y[i] = float(self._board_box[b][1])
                self._pl_note[i] = note
                self._pl_alive[i] = True
        elif kind == _SHIP:
            self._board_val[0, note] = 1.0
            col = self._note_col[note]
            if self._jam > 0:
                # A colour run chasing round the rim
                i = int(np.argmin(self._hd_life))
                self._hd_pos[i] = float(self._rng.uniform(0, self._n))
                self._hd_vel[i] = float(self._rng.choice((-1, 1)) * self._rng.uniform(18, 40))
                self._hd_life[i] = float(self._rng.uniform(1.0, 2.4))
                self._hd_note[i] = note
                sel = self._pod_sector == note
                self._pod_val[sel] = np.maximum(self._pod_val[sel], 0.8)
                self._pod_col[sel] = col
            else:
                sel = self._pod_sector == note
                self._pod_val[sel] = 1.3
                self._pod_col[sel] = col
            self._haze_boost = max(self._haze_boost, 0.6)
            if note == _LOW_NOTE:
                self._shake = 0.3
                self._haze_boost = 1.0
        elif kind == _FLARE:
            self._flash = 1.0
            self._board_val[:] = 1.0
            if self.flash_enabled:  # the whole ship blazes white
                self._pod_val[:] = 1.8
                self._pod_col[:] = _WHITE
                self._haze_boost = 1.5
            else:  # without full-screen flashes: every pod lights in its colour
                self._pod_val[:] = np.maximum(self._pod_val, 1.0)
                self._haze_boost = max(self._haze_boost, 0.6)
            self._jam = 0.0
            self._hd_life[:] = 0

    def _step(self, dt: float) -> None:
        self._time += dt
        self._ct += dt
        while self._ev_i < len(self._events) and self._events[self._ev_i][0] <= self._ct:
            _, kind, note = self._events[self._ev_i]
            self._ev_i += 1
            if kind == _END:
                self._new_cycle()
                break
            self._trigger(kind, note)
        self._jam = 1.0 if self._jam_start <= self._ct < self._jam_end else 0.0

        # Chase heads light the pods they sweep over
        n = self._n
        for i in np.flatnonzero(self._hd_life > 0):
            p0 = self._hd_pos[i]
            p1 = p0 + self._hd_vel[i] * dt
            lo, hi = sorted((int(math.floor(p0)), int(math.floor(p1))))
            idx = np.arange(lo, hi + 1) % n
            self._pod_val[idx] = 1.2
            self._pod_col[idx] = self._note_col[self._hd_note[i]]
            self._hd_pos[i] = p1 % n
            self._hd_life[i] -= dt

        # Pods relax to an idle shimmer
        idle = 0.14 + 0.08 * np.sin(self._time * 1.3 + self._pod_ph)
        rate = 4.0 if self._jam else 2.2
        k = math.exp(-dt * rate)
        self._pod_val = idle + (self._pod_val - idle) * k
        kc = math.exp(-dt * (1.2 if self._jam else 0.7))
        self._pod_col = self._idle_col + (self._pod_col - self._idle_col) * kc
        self._board_val *= math.exp(-dt * (5.0 if self._jam else 2.6))

        # Pulses rise until they reach the hull
        if self._pl_alive.any():
            self._pl_y[self._pl_alive] -= 70.0 * dt
            hit = self._pl_alive & (self._pl_y <= self._hull_y[self._pl_x])
            if hit.any():
                pods = np.clip(self._pl_x[hit] * n // self._w, 0, n - 1)
                self._pod_val[pods] = np.maximum(self._pod_val[pods], 0.7)
                self._pl_alive &= ~hit

        self._flash *= math.exp(-dt * 2.5)
        self._haze_boost *= math.exp(-dt * 2.0)
        self._shake = max(0.0, self._shake - dt)

    # ----------------------------------------------------------------- render

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        if self._last_t is None or t < self._last_t:
            dt = 1 / 30
        else:
            dt = min(0.1, t - self._last_t)
        self._last_t = t
        self._build_bg(palette)
        if dt > 0:
            self._step(dt)

        frame = self._bg.copy()
        tm = self._time

        # Stars and twinkling hull lights
        if len(self._st_x):
            frame[self._st_y, self._st_x] += (
                self._st_amp * (0.5 + 0.5 * np.sin(tm * 1.7 + self._st_ph))
            )[:, None]
        if len(self._hl_x):
            a = self._hl_amp * (0.55 + 0.45 * np.sin(tm * self._hl_fr + self._hl_ph))
            frame[self._hl_y, self._hl_x] += self._hl_col * a[:, None]

        # Light field: per-column colour lines times baked vertical profiles
        pod_rgb = self._pod_col * self._pod_val[:, None]
        e_glow = pod_rgb.T @ self._gx_glow  # (3, w)
        e_haze = (pod_rgb.T * (1.0 + self._haze_boost)) @ self._gx_haze
        gr, hr = self._glow_rows, self._haze_rows
        for c in range(3):
            frame[gr, :, c] += self._glow_prof * e_glow[c]
            frame[hr, :, c] += self._haze_prof * e_haze[c]
        for b, (rows, cols, gxs, profs) in enumerate(self._cell_light):
            region = frame[rows, cols]
            for row in range(2):
                v = self._board_val[row ^ 1]
                if v.max() < 0.01:
                    continue
                e = (self._note_col * v[:, None]).T @ gxs[row]  # (3, xl)
                for c in range(3):
                    region[..., c] += profs[row] * e[c]

        # Board cells: dim when idle, full colour when sounding
        for _, row, note, x0, y0, x1, y1 in self._cells:
            v = self._board_val[row ^ 1, note]
            frame[y0:y1, x0:x1] = self._note_col[note] * (0.12 + 0.88 * v) + _WHITE * max(
                0.0, v - 0.7
            )

        # Landing pad markers chase in toward the centre
        G = self._G
        if G < h:
            mid = w * 0.5
            ph = np.abs(self._pad_x - mid) / 16.0 + tm * 3.0
            on = 0.25 + 0.75 * (np.mod(ph, 6.0) < 1.0)
            frame[G, self._pad_x] += self._pad_col * on[:, None]

        # Rising note pulses with a short tail
        for i in np.flatnonzero(self._pl_alive):
            x, y = int(self._pl_x[i]), int(self._pl_y[i])
            col = self._note_col[self._pl_note[i]]
            for k, a in ((0, 1.0), (1, 0.5), (2, 0.25)):
                yy = y + k
                if 0 <= yy < h and 0 <= x < w:
                    frame[yy, x] += col * a

        # Pod cores, white-hot when bright
        core = pod_rgb * 1.4 + _WHITE * np.maximum(0.0, self._pod_val - 0.8)[:, None] * 0.6
        frame[self._core_y, self._core_x] += core[:, None, :] * self._core_w[None, :, None]

        if self._flash > 0.02 and self.flash_enabled:
            frame += _WHITE * (self._flash * 0.35)
        if self._shake > 0 and self.shake_enabled and int(tm * 30) % 2:
            frame[:-1] = frame[1:].copy()

        return np.clip(frame, 0, 255).astype(np.uint8)


encounters = _EncountersEffect()
