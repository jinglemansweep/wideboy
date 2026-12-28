from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

_N_SHADE = 24  # ripple-shading steps in the water LUT


def _up2(a: np.ndarray, h: int, w: int) -> np.ndarray:
    """Bilinear-ish 2x upsample of (..., hh, ww) to (..., h, w)."""
    hh, ww = a.shape[-2:]
    out = np.empty(a.shape[:-2] + (hh * 2, ww * 2), dtype=np.float32)
    out[..., 0::2, 0::2] = a
    out[..., 0::2, 1:-1:2] = (a[..., :, :-1] + a[..., :, 1:]) * 0.5
    out[..., 0::2, -1] = a[..., :, -1]
    out[..., 1:-1:2, :] = (out[..., 0:-2:2, :] + out[..., 2::2, :]) * 0.5
    out[..., -1, :] = out[..., -2, :]
    if out.shape[-2:] != (h, w):  # odd sizes: pad by edge
        full = np.empty(a.shape[:-2] + (h, w), dtype=np.float32)
        hc, wc = min(h, hh * 2), min(w, ww * 2)
        full[..., :hc, :wc] = out[..., :hc, :wc]
        full[..., hc:, :wc] = out[..., hc - 1 : hc, :wc]
        full[..., :, wc:] = full[..., :, wc - 1 : wc]
        return full
    return out


class _RingsEffect(Effect):
    """Rain on a lantern-lit pond at night.

    Raindrops land on a still pond and their rings spread, cross and bounce
    off the banks (a real wave simulation, run at half resolution). The
    ripples bend the reflected sky and break the lantern and moon reflections
    into wavering streaks, and a few leaves bob on the surface. Every so often
    a fish rises: a big splash, a burst of droplets and a strong ring.
    """

    name = "rings"
    default_palette = "sunset"
    tags = ("liquid", "calm", "nature")

    _C2 = 0.42  # wave speed^2 per substep (stable below 0.5)
    _DAMP = 0.964  # per substep: same fade per second as before at half the speed
    _SUBSTEPS = 1
    _RAIN = 5.0  # drops per second
    _RISE_MIN = 7.0
    _RISE_MAX = 13.0
    _N_LEAVES = 7
    _POOL = 160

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
        hh, ww = max(3, (h + 1) // 2), max(3, (w + 1) // 2)
        self._hh, self._ww = hh, ww
        self._u = np.zeros((hh, ww), dtype=np.float32)
        self._u_prev = np.zeros((hh, ww), dtype=np.float32)
        self._Y = np.arange(h, dtype=np.int32)[:, None]
        self._X = np.arange(w, dtype=np.int32)[None, :]

        # Lights on the far bank whose reflections streak down the water
        n = max(2, w // 130)
        self._lx = np.sort(rng.uniform(0.05, 0.95, n) * w)
        self._lrole = rng.randint(0, 3, n)  # primary / secondary / accent
        self._moon_x = float(rng.uniform(0.25, 0.75) * w)

        # Leaves: position, drift, size, spin phase
        k = self._N_LEAVES
        self._fx = rng.uniform(0, w, k).astype(np.float32)
        self._fy = rng.uniform(h * 0.2, h * 0.9, k).astype(np.float32)
        self._fvx = rng.uniform(-2.5, 2.5, k).astype(np.float32)
        self._fs = rng.uniform(3.0, 4.6, k).astype(np.float32)

        # Splash droplets
        p = self._POOL
        self._px = np.zeros(p, dtype=np.float32)
        self._py = np.zeros(p, dtype=np.float32)
        self._pvx = np.zeros(p, dtype=np.float32)
        self._pvy = np.zeros(p, dtype=np.float32)
        self._pl = np.zeros(p, dtype=np.float32)
        self._pnext = 0

        self._next_rise = rng.uniform(4.0, 6.0)
        self._time = 0.0
        self._last_t = None
        self._bg_key = None

    # ------------------------------------------------------------ simulation

    def _drop(self, x: float, y: float, amp: float, r: int) -> None:
        """Push a dimple into the half-res surface at full-res coordinates."""
        cx, cy = int(x / 2), int(y / 2)
        y0, y1 = max(1, cy - r), min(self._hh - 1, cy + r + 1)
        x0, x1 = max(1, cx - r), min(self._ww - 1, cx + r + 1)
        if y1 <= y0 or x1 <= x0:
            return
        yy = np.arange(y0, y1)[:, None] - cy
        xx = np.arange(x0, x1)[None, :] - cx
        self._u[y0:y1, x0:x1] -= amp * np.exp(-(xx * xx + yy * yy) / max(0.5, r * r * 0.5))

    def _wave(self) -> None:
        u, up = self._u, self._u_prev
        lap = np.zeros_like(u)
        lap[1:-1, 1:-1] = (
            u[:-2, 1:-1] + u[2:, 1:-1] + u[1:-1, :-2] + u[1:-1, 2:] - 4.0 * u[1:-1, 1:-1]
        )
        nxt = (2.0 * u - up + self._C2 * lap) * self._DAMP
        # Reflecting banks: copy the neighbour into the border
        nxt[0], nxt[-1] = nxt[1], nxt[-2]
        nxt[:, 0], nxt[:, -1] = nxt[:, 1], nxt[:, -2]
        self._u_prev, self._u = u, nxt

    def _rise(self) -> None:
        """A fish rises: a big dimple and a burst of droplets."""
        rng = self._rng
        x = float(rng.uniform(0.08, 0.92) * self._w)
        y = float(rng.uniform(0.3, 0.8) * self._h)
        self._drop(x, y, 7.0, 3)
        n = 26
        slot = (self._pnext + np.arange(n)) % self._POOL
        self._pnext = int((self._pnext + n) % self._POOL)
        ang = rng.uniform(0, math.tau, n)
        sp = rng.uniform(15, 45, n)
        self._px[slot] = x
        self._py[slot] = y
        self._pvx[slot] = np.cos(ang) * sp
        self._pvy[slot] = -np.abs(np.sin(ang)) * sp * 0.7 - 10
        self._pl[slot] = rng.uniform(0.4, 0.9, n)

    def _step(self, dt: float) -> None:
        self._time += dt
        rng = self._rng
        for _ in range(rng.poisson(self._RAIN * dt)):
            heavy = rng.random_sample() < 0.15
            self._drop(
                float(rng.uniform(0, self._w)),
                float(rng.uniform(0, self._h)),
                3.5 if heavy else 2.0,
                2 if heavy else 1,
            )
        n_sub = max(1, int(round(self._SUBSTEPS * dt * 30)))
        for _ in range(min(n_sub, 6)):
            self._wave()

        self._next_rise -= dt
        if self._next_rise <= 0:
            self._next_rise = rng.uniform(self._RISE_MIN, self._RISE_MAX)
            self._rise()

        alive = self._pl > 0
        if alive.any():
            self._pvy[alive] += 90.0 * dt
            self._px[alive] += self._pvx[alive] * dt
            self._py[alive] += self._pvy[alive] * dt
            self._pl[alive] -= dt

        self._fx = (self._fx + self._fvx * dt) % self._w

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

        # Reflected sky by row: the far water (top) mirrors the glowing horizon,
        # the near water (bottom) mirrors the dark sky overhead
        f = (np.arange(h, dtype=np.float32) / max(1, h - 1))[:, None]
        far = dim * 0.7 + sec * 0.18
        near = dim * 0.35
        sky = far * (1 - f) + near * f  # (h, 3)
        sv = np.linspace(-1.0, 1.0, _N_SHADE, dtype=np.float32)[None, :, None]
        # Ripple faces tilted towards the horizon catch more of its glow
        lut = sky[:, None, :] * (1.0 + 0.55 * sv) + (hi * 0.12) * np.clip(sv - 0.6, 0, None)
        self._lut = np.ascontiguousarray(np.clip(lut, 0, 255).reshape(-1, 3).T).astype(np.float32)

        # Light profiles across x for the reflections (planar 3 x (w + pad))
        pad = 16
        xs = np.arange(-pad, w + pad, dtype=np.float32)
        prof = np.zeros((3, len(xs)), dtype=np.float32)
        roles = [pri, sec, acc]
        for x, r in zip(self._lx, self._lrole):
            g = np.exp(-(((xs - x) / 2.2) ** 2))
            prof += g[None, :] * (roles[r] * 0.9)[:, None]
        moon = np.exp(-(((xs - self._moon_x) / 5.0) ** 2))
        prof += moon[None, :] * (hi * 0.7)[:, None]
        self._prof = prof
        self._pad = pad
        # Reflections fade towards the viewer and twinkle more down the streak
        self._streak_fade = (1.0 - f * 0.55).astype(np.float32)

        def mix(base, col) -> np.ndarray:  # fixed lily-pad green, tinted by the palette
            return np.array(base, dtype=np.float32) * 0.8 + col * 0.2

        self._leaf_cols = np.stack([mix((26, 62, 30), pri), mix((40, 78, 34), sec)])
        self._leaf_rim = mix((70, 120, 60), acc) * 0.6
        self._drop_col = hi * 0.8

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

        # Surface slopes at half res, upsampled together
        u = self._u
        g = np.zeros((2,) + u.shape, dtype=np.float32)
        g[0, :, 1:-1] = u[:, 2:] - u[:, :-2]
        g[1, 1:-1, :] = u[2:, :] - u[:-2, :]
        G = _up2(g, h, w)
        gx, gy = G[0], G[1]

        # Water: sky reflection displaced by the slope, shaded by facing
        row = np.clip(self._Y + (gy * 10.0).astype(np.int32), 0, h - 1)
        shade = np.clip((gy * 0.9 - gx * 0.35) * 4.5, -1.0, 1.0)
        si = ((shade + 1.0) * (0.5 * (_N_SHADE - 1))).astype(np.int32)
        idx = row * _N_SHADE + si
        out = np.empty((3, h, w), dtype=np.float32)
        for c in range(3):
            out[c] = np.take(self._lut[c], idx)

        # Light reflections wobble sideways with the slope and break up
        q = np.clip(self._X + self._pad + (gx * 30.0).astype(np.int32), 0, self._prof.shape[1] - 1)
        breakup = np.clip(0.5 + shade * 1.1, 0.0, 1.5) * self._streak_fade
        for c in range(3):
            out[c] += np.take(self._prof[c], q) * breakup

        self._draw_leaves(out, u)
        self._draw_drops(out)
        np.clip(out, 0, 255, out=out)
        return np.ascontiguousarray(out.astype(np.uint8).transpose(1, 2, 0))

    def _draw_leaves(self, out: np.ndarray, u: np.ndarray) -> None:
        h, w = self._h, self._w
        for i in range(self._N_LEAVES):
            x, y, s = self._fx[i], self._fy[i], self._fs[i]
            # Bob with the water under the leaf
            hy = int(np.clip(y / 2, 0, self._hh - 1))
            hx = int(np.clip(x / 2, 0, self._ww - 1))
            y = y + float(u[hy, hx]) * 1.5
            rx, ry = s * 1.7, s * 0.8
            x0, x1 = max(0, int(x - rx - 1)), min(w, int(x + rx + 2))
            y0, y1 = max(0, int(y - ry - 1)), min(h, int(y + ry + 2))
            if x0 >= x1 or y0 >= y1:
                continue
            xx = (np.arange(x0, x1) - x)[None, :] / rx
            yy = (np.arange(y0, y1) - y)[:, None] / ry
            d = xx * xx + yy * yy
            body = np.clip((1.0 - d) * 3.0, 0, 1)
            notch = (xx > 0.1) & (np.abs(yy) < 0.18)  # lily-pad notch
            body = np.where(notch, 0.0, body)
            rim = np.clip(1.0 - np.abs(d - 0.85) * 6.0, 0, 1) * (yy < 0)
            col = self._leaf_cols[i % 2]
            for c in range(3):
                reg = out[c, y0:y1, x0:x1]
                reg += (col[c] - reg) * body
                reg += self._leaf_rim[c] * rim * body

    def _draw_drops(self, out: np.ndarray) -> None:
        alive = self._pl > 0
        if not alive.any():
            return
        h, w = self._h, self._w
        X = self._px[alive].astype(np.int32)
        Y = self._py[alive].astype(np.int32)
        a = np.minimum(1.0, self._pl[alive] * 2.0)
        m = (X >= 0) & (X < w) & (Y >= 0) & (Y < h)
        for c in range(3):
            np.add.at(out[c], (Y[m], X[m]), a[m] * self._drop_col[c])


rings = _RingsEffect()
