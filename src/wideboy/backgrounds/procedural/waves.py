from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import box_blur, glow_kernel

_N_LIGHT = 32  # lighting steps in the water colour LUT
_N_FOG = 16  # distance-haze steps in the water colour LUT
_N_FOAM = 12  # white-water steps in the water colour LUT
_K_MAX = 15  # highest crest wavenumber (whole cycles across the width)


class _WavesEffect(Effect):
    """Night swell rolling in from the horizon and breaking on the shore.

    Swells are born flat at the horizon, grow and speed up as perspective brings
    them closer, then peel into white water from their highest point. Spray flies
    off the breaking lip and foam lingers on the shallows. A low moon lays a
    glittering path across the water.
    """

    name = "waves"
    default_palette = "ocean"
    tags = ("nature", "calm")

    _N_WAVES = 7
    _TRAVEL = 21.0  # seconds for one swell to travel from horizon to shore
    _HORIZON = 0.30  # horizon height as a fraction of h
    _POOL = 384  # spray particles
    _SPRAY_RATE = 1400.0  # spray per second when a whole crest is breaking
    _GRAVITY = 70.0
    _FOAM_DECAY = 0.85  # lingering foam fade rate (1/s)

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
        k = self._N_WAVES

        self._yh = min(h - 1, max(1, int(round(h * self._HORIZON))))
        self._X = np.arange(w, dtype=np.float32)
        # Per-pixel work only covers the sea window below the horizon
        self._y0 = self._yh
        hs = h - self._y0
        self._Ys = np.arange(self._y0, h, dtype=np.float32)[:, None]
        self._xcol = np.arange(w)[None, :]
        self._nd = 2 * hs + 2  # half-pixel depth steps in the per-swell tables
        self._dd = np.arange(self._nd, dtype=np.float32)[None, :] * 0.5

        # Sine tables for whole-cycle wavenumbers, so crests need no per-frame sin
        ang = np.arange(w, dtype=np.float64) * (math.tau / w)
        kc = (max(1, round(w * 0.42 / math.tau)), max(1, round(w * 0.17 / math.tau)))
        ks = np.arange(_K_MAX + 1)
        self._sin_k = np.sin(ks[:, None] * ang).astype(np.float32)
        self._cos_k = np.cos(ks[:, None] * ang).astype(np.float32)
        self._chop_s = np.sin(np.array(kc)[:, None] * ang).astype(np.float32)
        self._chop_c = np.cos(np.array(kc)[:, None] * ang).astype(np.float32)

        # Swell state: progress u in [0, 1) from horizon to shore, crest shape
        self._u = ((np.arange(k) + rng.uniform(0.0, 0.4, k)) / k).astype(np.float32)
        self._ph = np.zeros((k, 3), dtype=np.float32)
        self._kx = np.zeros((k, 3), dtype=np.int32)
        self._drift = np.zeros(k, dtype=np.float32)
        for i in range(k):
            self._new_swell(i, rng)

        # Moon and the glitter cone beneath it
        self._mx = int(w * 0.64)
        self._my = max(1, int(self._yh * 0.42))
        self._mr = max(1.5, self._yh * 0.17)
        gy, gx, gw = [np.zeros(0)], [np.zeros(0)], [np.zeros(0)]
        for y in range(self._yh, h):
            depth = y - self._yh
            half = 2.0 + depth * 1.4
            x0, x1 = max(0, int(self._mx - half)), min(w, int(self._mx + half) + 1)
            xs = np.arange(x0, x1)
            gy.append(np.full(len(xs), y))
            gx.append(xs)
            gw.append(np.clip(1.0 - np.abs(xs - self._mx) / (half + 1.0), 0.0, 1.0) ** 1.5)
        self._gy = np.concatenate(gy).astype(np.int32)
        self._gflat = (self._gy - self._y0) * w
        self._gx = np.concatenate(gx).astype(np.int32)
        self._gflat = self._gflat + self._gx
        self._gw = np.concatenate(gw).astype(np.float32)
        self._glint = np.zeros(len(self._gy), dtype=np.float32)
        self._glint_timer = 0.0

        # Stars in the sky above the horizon haze
        n_stars = max(4, int(w * self._yh / 260))
        self._sx = rng.randint(0, w, n_stars)
        self._sy = rng.randint(0, max(1, self._yh - 3), n_stars)
        self._sb = rng.uniform(0.25, 1.0, n_stars).astype(np.float32)
        self._sp = rng.uniform(0.0, math.tau, n_stars).astype(np.float32)
        self._ss = rng.uniform(1.0, 3.5, n_stars).astype(np.float32)

        # Foam lace: streaky noise so white water reads as foam, not paint
        cw = w // 4 + 2
        lace = rng.random_sample((hs, cw)).astype(np.float32)
        lace = box_blur(np.repeat(lace, 4, axis=1)[:, :w], 1)
        lace = (lace - lace.min()) / max(1e-6, float(lace.max() - lace.min()))
        self._lace = np.clip(lace * 2.0 - 0.35, 0.25, 1.0).astype(np.float32)
        self._foam = np.zeros((hs, w), dtype=np.float32)

        # Spray particle pool
        n = self._POOL
        self._px = np.zeros(n, dtype=np.float32)
        self._py = np.zeros(n, dtype=np.float32)
        self._pvx = np.zeros(n, dtype=np.float32)
        self._pvy = np.zeros(n, dtype=np.float32)
        self._plife = np.zeros(n, dtype=np.float32)
        self._pmax = np.ones(n, dtype=np.float32)
        self._pnext = 0

        self._time = 0.0
        self._last_t = None
        self._bg_key = None
        self._layout()

    def _new_swell(self, i: int, rng: np.random.RandomState) -> None:
        self._ph[i] = rng.uniform(0.0, math.tau, 3)
        self._kx[i] = (rng.randint(1, 4), rng.randint(4, 8), rng.randint(9, _K_MAX + 1))
        self._drift[i] = rng.uniform(-0.25, 0.25)

    # ------------------------------------------------------------ simulation

    def _swell_rows(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Surface height, breaking amount and progress for the sea and each swell.

        Row 0 is the flat open sea at the horizon; rows 1.. are the swells sorted
        far to near so later rows paint over earlier ones.
        """
        w, h, yh = self._w, self._h, self._yh
        order = np.argsort(self._u)
        k = self._N_WAVES
        u = self._u[order].astype(np.float32)[:, None]  # (k, 1), far to near
        kx, ph = self._kx[order], self._ph[order]
        shape = np.zeros((k, w), dtype=np.float32)
        for j, a in enumerate((0.5, 0.3, 0.2)):  # sin(kx + ph) from the tables
            cj = (a * np.cos(ph[:, j])).astype(np.float32)[:, None]
            sj = (a * np.sin(ph[:, j])).astype(np.float32)[:, None]
            shape += self._sin_k[kx[:, j]] * cj + self._cos_k[kx[:, j]] * sj
        m = np.clip(0.5 + 0.65 * shape, 0.05, 1.0)  # crest height along each swell
        onset = 0.70 + 0.18 * (1.0 - m)  # highest parts break first
        b = np.clip((u - onset) * (1.0 / 0.07), 0.0, 1.0)
        amp = (h * 0.19 * u**1.3) * m * (1.0 - 0.65 * b)
        cp = self._time * 2.3 + order.astype(np.float32)
        ca, sa = np.cos(cp)[:, None], np.sin(cp)[:, None]
        chop_hi = self._chop_s[0] * ca + self._chop_c[0] * sa  # fine chop far out
        chop_lo = self._chop_s[1] * ca + self._chop_c[1] * sa  # longer chop close in
        chop = (chop_hi * (1.0 - u) + chop_lo * u) * (0.15 + 0.45 * u)

        surf = np.empty((k + 1, w), dtype=np.float32)
        brk = np.zeros((k + 1, w), dtype=np.float32)
        uu = np.zeros(k + 1, dtype=np.float32)
        surf[0] = yh
        surf[1:] = (yh + ((h * 1.12) - yh) * u**1.8) - amp + chop
        brk[1:] = b
        uu[1:] = u[:, 0]
        np.maximum(surf, self._y0, out=surf)
        return surf, brk, uu

    def _layout(self) -> None:
        """Work out which swell covers each pixel of the sea window and how far
        below its crest the pixel sits. Per-swell depth profiles are tabulated in
        half-pixel steps so the per-pixel work is a handful of gathers, no exp."""
        surf, brk, uu = self._swell_rows()
        Y = self._Ys
        idx = np.zeros(self._foam.shape, dtype=np.int32)  # row 0 covers the whole window
        for row in range(1, surf.shape[0]):
            np.copyto(idx, row, where=Y >= surf[row])
        flat = idx * self._w + self._xcol  # np.take is far cheaper than 2-D fancy indexing
        d = Y - np.take(surf, flat)
        di = np.minimum((d * 2.0).astype(np.int32), self._nd - 1)
        np.maximum(di, 0, out=di)
        tix = idx * self._nd + di

        dd = self._dd
        e_tab = np.exp(-dd / (1.0 + 6.0 * uu[:, None])).astype(np.float32)
        lit = (0.35 + 0.65 * uu).astype(np.float32)
        crest = (np.minimum(1.0, uu * 4.0) * 0.25).astype(np.float32)
        l_tab = e_tab * lit[:, None] + crest[:, None] * (dd < 1.0)  # crest line catches the moon
        fog = (np.minimum((1.0 - uu) ** 2 * (_N_FOG - 1), _N_FOG - 1)).astype(np.int32)

        self._idx = idx
        self._B = np.take(brk, flat)
        self._L = np.take(l_tab, tix)
        self._F = self._B * np.take(e_tab, tix)  # white water on breaking faces
        self._fog = np.take(fog * _N_LIGHT, idx)
        self._row_fog, self._row_lit, self._row_crest = fog * _N_LIGHT, lit, crest
        self._surf, self._brk, self._uu = surf, brk, uu

    def _emit_spray(self, dt: float) -> None:
        rows = self._surf.shape[0]
        for row in range(1, rows):
            b = self._brk[row]
            lip = np.nonzero((b > 0.02) & (b < 0.6))[0]
            if len(lip) == 0:
                continue
            n = self._rng.poisson(self._SPRAY_RATE * dt * len(lip) / self._w)
            if n == 0:
                continue
            n = min(n, 48)
            cols = lip[self._rng.randint(0, len(lip), n)]
            slot = (self._pnext + np.arange(n)) % self._POOL
            self._pnext = int((self._pnext + n) % self._POOL)
            u = float(self._uu[row])
            self._px[slot] = cols + self._rng.uniform(-0.5, 0.5, n)
            self._py[slot] = self._surf[row, cols]
            self._pvx[slot] = self._rng.normal(0.0, 9.0, n)
            self._pvy[slot] = -self._rng.uniform(12.0, 34.0, n) * u
            life = self._rng.uniform(0.35, 0.9, n).astype(np.float32)
            self._plife[slot] = life
            self._pmax[slot] = life

    def _step(self, dt: float) -> None:
        self._time += dt

        # Advance swells; one that has washed out is reborn at the horizon
        self._u += dt / self._TRAVEL
        self._ph += self._drift[:, None] * dt * np.array([1.0, 1.7, 2.6], dtype=np.float32)
        for i in np.nonzero(self._u >= 1.0)[0]:
            self._u[i] -= 1.0
            self._new_swell(int(i), self._rng)

        self._layout()

        # White water: on the face of breaking swells, lingering in the shallows
        np.multiply(self._foam, math.exp(-dt * self._FOAM_DECAY), out=self._foam)
        np.maximum(self._foam, self._F, out=self._foam)

        # Spray off the breaking lip
        self._emit_spray(dt)
        alive = self._plife > 0
        if alive.any():
            self._pvy[alive] += self._GRAVITY * dt
            self._px[alive] += self._pvx[alive] * dt
            self._py[alive] += self._pvy[alive] * dt
            self._plife[alive] -= dt

        # Moon glitter re-rolls a dozen times a second
        self._glint_timer -= dt
        if self._glint_timer <= 0.0:
            self._glint_timer = 1.0 / 12.0
            r = self._rng.random_sample(len(self._gy)).astype(np.float32)
            self._glint = np.where(r > 0.86, (r - 0.86) / 0.14, 0.0).astype(np.float32)

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w, yh = self._h, self._w, self._yh
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)

        haze = dim * 0.55 + sec * 0.28 + acc * 0.07

        # Sky: deep night overhead brightening to a hazy horizon, moon glow
        f = (np.arange(h, dtype=np.float32) / max(1, yh - 1))[:, None]
        f = np.clip(f, 0.0, 1.0) ** 1.6
        sky = (dim * 0.45)[None, :] * (1 - f) + haze[None, :] * f
        bg = np.repeat(sky[:, None, :], w, axis=1).astype(np.float32)
        moon_col = acc * 0.45 + hi * 0.55
        r = int(max(4, yh * 1.2))
        glow = glow_kernel(r, acc * 0.5 + hi * 0.2, r * 0.35)
        sky_part = np.zeros((yh, w, 3), dtype=np.float32)
        x0, y0 = self._mx - r, self._my - r
        fy0, fy1 = max(0, y0), min(yh, y0 + 2 * r + 1)
        fx0, fx1 = max(0, x0), min(w, x0 + 2 * r + 1)
        if fy1 > fy0 and fx1 > fx0:
            sky_part[fy0:fy1, fx0:fx1] += glow[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0]
        yy = np.arange(yh, dtype=np.float32)[:, None]
        xx = np.arange(w, dtype=np.float32)[None, :]
        dist = np.sqrt((xx - self._mx) ** 2 + (yy - self._my) ** 2)
        disc = np.clip(self._mr + 0.5 - dist, 0.0, 1.0)[..., None]
        bg[:yh] = bg[:yh] + sky_part
        bg[:yh] = bg[:yh] * (1 - disc) + moon_col * disc
        self._bg = bg
        self._star_col = hi * 0.85 + acc * 0.15

        # Water LUT: [haze step, light step, foam step] -> colour
        stops = np.array(
            [
                dim * 0.55,
                dim * 0.5 + pri * 0.35,
                pri * 0.55 + sec * 0.3,
                sec * 0.6 + hi * 0.35,
            ],
            dtype=np.float32,
        )
        at = np.array([0.0, 0.45, 0.85, 1.0], dtype=np.float32)
        lv = np.linspace(0.0, 1.0, _N_LIGHT, dtype=np.float32)
        ramp = np.stack([np.interp(lv, at, stops[:, c]) for c in range(3)], axis=1)
        fog = (np.linspace(0.0, 1.0, _N_FOG, dtype=np.float32) * 0.75)[:, None, None]
        water = ramp[None] * (1 - fog) + haze[None, None, :] * fog
        foam_col = hi * 0.85 + sec * 0.15
        fa = (np.linspace(0.0, 1.0, _N_FOAM, dtype=np.float32) * 0.9)[None, None, :, None]
        lut = water[:, :, None, :] * (1 - fa) + foam_col * fa
        self._lut = lut.reshape(-1, 3).astype(np.float32)
        self._glint_col = acc * 0.5 + hi * 0.6
        self._spray_col = hi * 0.9

    # ------------------------------------------------------------------ draw

    def _shade(self, fog: np.ndarray, light: np.ndarray, foam: np.ndarray) -> np.ndarray:
        """Water colour from the LUT; fog is a pre-scaled haze offset, light/foam >= 0."""
        li = np.minimum(light * (_N_LIGHT - 1), _N_LIGHT - 1).astype(np.int32)
        ai = np.minimum(foam * (_N_FOAM - 1), _N_FOAM - 1).astype(np.int32)
        return np.take(self._lut, (fog + li) * _N_FOAM + ai, axis=0)

    def _draw_sea(self, frame: np.ndarray) -> None:
        light = self._L + 0.35 * self._B
        foam = self._foam * self._lace  # the foam field already holds this frame's white water
        win = frame[self._y0 :]
        win[:] = self._shade(self._fog, light, foam)

        # Anti-alias each crest against whatever lies behind it (all swells at once)
        hs = self._foam.shape[0]
        S = self._surf[1:]
        top = np.ceil(S)
        y = top.astype(np.int32) - 1 - self._y0
        a = top - S
        rr, xx = np.nonzero((y >= 0) & (y < hs) & (a > 0.05))
        if len(rr) == 0:
            return
        ym = y[rr, xx]
        rr = rr + 1  # surf row index
        vis = self._idx[ym, xx] < rr  # not hidden by a nearer swell
        rr, xx, ym = rr[vis], xx[vis], ym[vis]
        am = a[rr - 1, xx][:, None]
        b = self._brk[rr, xx]
        light = self._row_lit[rr] + self._row_crest[rr] + 0.35 * b
        col = self._shade(self._row_fog[rr], light, b)
        win[ym, xx] = win[ym, xx] * (1 - am) + col * am

    def _draw_glitter(self, frame: np.ndarray) -> None:
        face = np.take(self._L, self._gflat)
        a = self._gw * (0.12 + self._glint * (0.4 + 0.8 * face))
        frame[self._gy, self._gx] += self._glint_col * a[:, None]

    def _draw_stars(self, frame: np.ndarray) -> None:
        tw = 0.6 + 0.4 * np.sin(self._time * self._ss + self._sp)
        frame[self._sy, self._sx] += self._star_col * (self._sb * tw)[:, None] * 0.7

    def _draw_spray(self, frame: np.ndarray) -> None:
        alive = self._plife > 0
        if not alive.any():
            return
        h, w = self._h, self._w
        X = self._px[alive].astype(np.int32)
        Y = self._py[alive].astype(np.int32)
        a = self._plife[alive] / self._pmax[alive]
        m = (X >= 0) & (X < w) & (Y >= 0) & (Y < h)
        if not m.any():
            return
        add = self._spray_col[None, :] * (0.35 + 0.65 * a[m])[:, None]
        np.add.at(frame, (Y[m], X[m]), add)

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
        self._draw_stars(frame)
        self._draw_sea(frame)
        self._draw_glitter(frame)
        self._draw_spray(frame)
        return np.clip(frame, 0, 255).astype(np.uint8)


waves = _WavesEffect()
