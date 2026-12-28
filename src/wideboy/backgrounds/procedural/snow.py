from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import blit_sprite, compile_sprite

_FOX = (
    [
        "          oo ",
        "        oooko",
        "ww  ooooooo  ",
        " wooooooooo  ",
        "   oo   o o  ",
        "   k     k   ",
    ],
    [
        "          oo ",
        "        oooko",
        "ww  ooooooo  ",
        " wooooooooo  ",
        "    o o  oo  ",
        "    k k  k   ",
    ],
)
_FOX_COLS = {"o": (190, 90, 40), "w": (230, 225, 215), "k": (30, 20, 15)}

# Flake depth layers: (share, fall px/s at h=64, size, brightness, wind response)
_DEPTHS = ((0.45, 9.0, 1, 0.35, 0.45), (0.35, 16.0, 1, 0.7, 0.75), (0.20, 26.0, 2, 1.0, 1.0))


class _SnowEffect(Effect):
    """Snow falling on a quiet winter night at the edge of a wood.

    Flakes drift down at three depths past snow-capped pines and a fence,
    glittering where they cross the cone of a street lamp. The wind comes
    and goes in gusts that sweep the snow sideways and whip spindrift off
    the drifts. Snow settles where it lands, so drifts build up against the
    fence posts, and the snowfall rises and fades from flurries to heavy
    snow. Now and then a fox trots across, leaving pawprints that slowly
    fill back in.
    """

    name = "snow"
    default_palette = "mono"
    tags = ("particle", "calm", "nature")

    _N = 1800
    _SETTLE = 0.22  # px of snow each landing flake adds
    _MAX_DRIFT = 11.0  # px of extra snow on top of the base layer
    _FOX_MIN = 20.0
    _FOX_MAX = 35.0

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ init

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._s = s = h / 64.0
        rng = np.random.RandomState(1984)
        self._rng = np.random.RandomState(7)
        n = self._N
        share = np.array([d[0] for d in _DEPTHS])
        self._layer = rng.choice(len(_DEPTHS), n, p=share / share.sum()).astype(np.int32)
        L = self._layer
        self._fall = (np.array([d[1] for d in _DEPTHS])[L] * s * rng.uniform(0.8, 1.2, n)).astype(
            np.float32
        )
        self._bright = (np.array([d[3] for d in _DEPTHS])[L] * rng.uniform(0.6, 1.0, n)).astype(
            np.float32
        )
        self._windk = np.array([d[4] for d in _DEPTHS], dtype=np.float32)[L]
        self._big = np.array([d[2] for d in _DEPTHS])[L] > 1
        self._x = rng.uniform(0, w, n).astype(np.float32)
        self._y = rng.uniform(-h, h, n).astype(np.float32)
        self._ph = rng.uniform(0, math.tau, n).astype(np.float32)
        self._live = rng.random_sample(n) < 0.6
        # Ground: a base layer of snow plus drifts that build up
        self._base = h - max(1.0, 7.0 * s)
        self._drift = np.zeros(w, dtype=np.float32)
        self._lamp_x = int(w * 0.62)
        self._fence = self._bake_fence(rng)
        self._time = 0.0
        self._wind = 0.0
        self._gust = 0.0
        self._gust_dir = 1.0
        self._next_gust = 5.0
        self._fox_step = -1
        self._fox = None  # [x, dir]
        self._next_fox = 12.0
        self._spx = np.zeros(120, dtype=np.float32)
        self._spy = np.zeros(120, dtype=np.float32)
        self._spv = np.zeros(120, dtype=np.float32)
        self._spl = np.zeros(120, dtype=np.float32)
        self._spn = 0
        self._last_t = None
        self._bg_key = None

    def _bake_fence(self, rng: np.random.RandomState) -> np.ndarray:
        """Column mask of fence posts (drifts build up against them)."""
        w, s = self._w, self._s
        posts = np.zeros(w, dtype=bool)
        gap = max(4, int(round(26 * s)))
        pw = max(1, int(round(2 * s)))
        # Snow catches in the lee of each post (the breeze blows left to right)
        # and lumps up unevenly along the ground
        x = np.arange(w, dtype=np.float32)
        catch = 0.7 + 0.3 * np.sin(x * 0.07 + rng.uniform(0, 6)) * np.sin(x * 0.019)
        for px in range(int(rng.randint(0, gap)), w, gap):
            posts[px : px + pw] = True
            lee = x - (px + pw)
            catch += np.where(
                (lee >= 0) & (lee < 12 * s), 1.8 * np.exp(-np.clip(lee, 0, None) / (4 * s)), 0.0
            )
        self._catch = catch.astype(np.float32)
        return posts

    # ------------------------------------------------------------ simulation

    def _ground(self) -> np.ndarray:
        return self._base - self._drift

    def _step(self, dt: float) -> None:
        self._time += dt
        rng = self._rng
        w, h, s = self._w, self._h, self._s
        tm = self._time

        # Wind: a slow breeze with gusts on top
        self._next_gust -= dt
        if self._next_gust <= 0 and self._gust <= 0.01:
            self._gust = 1.0
            self._gust_dir = 1.0 if rng.random_sample() < 0.6 else -1.0
            self._next_gust = rng.uniform(9.0, 18.0)
        self._gust = max(0.0, self._gust - dt * 0.35)
        gust_env = math.sin(math.pi * self._gust) if self._gust > 0 else 0.0
        self._wind = (6.0 + 5.0 * math.sin(tm * 0.11)) * s + gust_env * 70.0 * s * self._gust_dir

        # Snowfall intensity rises and fades: flurries to heavy snow
        inten = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(tm * math.tau / 140.0)) ** 1.5

        x, y = self._x, self._y
        y += self._fall * dt
        x += (self._wind * self._windk + np.sin(tm * 1.3 + self._ph) * 6.0 * s) * dt
        x %= w
        xi = x.astype(np.int32) % w
        ground = self._ground()
        landed = y >= ground[xi]
        if landed.any():
            near = landed & (self._layer > 0) & self._live
            if near.any():
                cols = xi[near]
                # Snow slips off the fence posts' windward side onto the ground beside
                amt = self._SETTLE * self._catch[cols]
                np.add.at(self._drift, cols, amt.astype(np.float32))
            k = int(landed.sum())
            y[landed] = rng.uniform(-h * 0.6, -1, k)
            x[landed] = rng.uniform(0, w, k)
            self._live[landed] = rng.random_sample(k) < inten

        # Drifts slump towards their neighbours and pile against posts
        d = self._drift
        lap = np.zeros_like(d)
        if w > 2:
            lap[1:-1] = d[:-2] + d[2:] - 2 * d[1:-1]
            post_bonus = np.where(self._fence, 0.0, 1.0)
            d += lap * 0.12 * dt * post_bonus
        # Gusts scour the drifts a little; the overall level settles slowly
        if gust_env > 0.3:
            scour = gust_env * 0.2 * dt
            take = np.minimum(d, scour * (d > 1.0))
            d -= take
            nsp = rng.poisson(gust_env * 6.0)
            if nsp:
                sx = rng.uniform(0, w, nsp)
                self._spray(sx, ground[sx.astype(np.int32) % w], nsp)
        d -= dt * 0.003 * d  # compaction
        np.clip(d, 0.0, self._MAX_DRIFT * s, out=d)

        # Spindrift
        a = self._spl > 0
        if a.any():
            self._spx[a] += (self._wind * 1.3) * dt
            self._spv[a] += 30.0 * s * dt
            self._spy[a] += self._spv[a] * dt
            self._spl[a] -= dt

        # The fox
        self._next_fox -= dt
        if self._fox is None and self._next_fox <= 0:
            d0 = 1 if rng.random_sample() < 0.5 else -1
            self._fox = [-14.0 if d0 > 0 else w + 2.0, d0, 0.0]
        if self._fox is not None:
            f = self._fox
            f[0] += f[1] * 34.0 * s * dt
            f[2] += dt
            # Paw prints: small dents in the fresh snow
            step = int(f[2] * 8)
            if step != self._fox_step:
                self._fox_step = step
                px = int(f[0] + (3 if f[1] > 0 else 9) + (step % 2) * 3)
                if 0 <= px < w:
                    self._drift[px] = max(0.0, self._drift[px] - 1.2)
            if f[0] < -16 or f[0] > w + 4:
                self._fox = None
                self._next_fox = rng.uniform(self._FOX_MIN, self._FOX_MAX)

    def _spray(self, sx: np.ndarray, sy: np.ndarray, n: int) -> None:
        slot = (self._spn + np.arange(n)) % len(self._spx)
        self._spn = int((self._spn + n) % len(self._spx))
        self._spx[slot] = sx
        self._spy[slot] = sy - 1
        self._spv[slot] = -self._rng.uniform(5, 20, n) * self._s
        self._spl[slot] = self._rng.uniform(0.5, 1.2, n)

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w, s = self._h, self._w, self._s
        rng = np.random.RandomState(99)
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)

        def mix(base, col, f=0.2) -> np.ndarray:
            return np.array(base, dtype=np.float32) * (1 - f) + col * f

        X = np.arange(w, dtype=np.float32)[None, :]
        Y = np.arange(h, dtype=np.float32)[:, None]
        # Overcast night sky, a little brighter low down (snow-light)
        g = Y / max(1, h - 1)
        top = mix((8, 10, 20), dim * 0.5 + pri * 0.5, 0.25)
        low = mix((34, 36, 50), sec * 0.5 + hi * 0.5, 0.2)
        bg = (top + (low - top) * g[..., None] ** 1.6) + np.zeros((1, w, 1), np.float32)
        # Pines: two rows of snow-dusted silhouettes
        for row, (base_y, hgt, col, density) in enumerate(
            (
                (self._base - 2 * s, 30 * s, mix((22, 26, 38), dim, 0.3), 0.9),
                (self._base, 22 * s, mix((10, 14, 18), dim, 0.3), 0.55),
            )
        ):
            x = 0.0
            while x < w:
                tw = rng.uniform(6, 12) * s
                th = hgt * rng.uniform(0.6, 1.1)
                if rng.random_sample() < density:
                    cx = x + tw / 2
                    c0, c1 = max(0, int(x)), min(w, int(math.ceil(x + tw)) + 1)
                    if c1 > c0:
                        Xs = X[:, c0:c1]
                        rel = (base_y - Y) / th  # 0 at base, 1 at tip
                        half = tw / 2 * (1 - rel) * (0.8 + 0.2 * np.sin(rel * 30 + cx))
                        tree = (rel >= 0) & (rel <= 1) & (np.abs(Xs - cx) <= half)
                        snowy = tree & ((np.sin(rel * 24 + cx) > 0.55) | (rel > 0.92))
                        sub = bg[:, c0:c1]
                        sub[:] = np.where(tree[..., None], col, sub)
                        dust = col * 0.4 + mix((200, 205, 220), hi, 0.2) * (
                            0.35 if row == 0 else 0.55
                        )
                        sub[:] = np.where(snowy[..., None], dust, sub)
                x += tw * rng.uniform(0.5, 1.3)
        # Fence: posts and two rails, dark wood with snow on the rails
        wood = mix((48, 36, 28), dim, 0.2)
        snowcap = mix((210, 214, 228), hi, 0.2)
        rail_y = (int(self._base - 9 * s), int(self._base - 4 * s))
        fence_top = int(self._base - 12 * s)
        for ry in rail_y:
            if 0 <= ry < h:
                bg[ry] = wood
                if ry - 1 >= 0:
                    bg[ry - 1] = snowcap * 0.8
        post = self._fence[None, :] & (Y >= fence_top) & (Y < self._base + 1)
        bg = np.where(post[..., None], wood * 0.9, bg)
        cap = self._fence[None, :] & (Y == fence_top - 1)
        bg = np.where(cap[..., None], snowcap, bg)
        # Street lamp: post, head and a pool of warm light
        lx = self._lamp_x
        lamp_top = int(max(1, self._base - 40 * s))
        bg[lamp_top : int(self._base), lx : lx + max(1, int(round(2 * s)))] = mix(
            (30, 30, 34), dim, 0.2
        )
        lamp_col = mix((255, 200, 120), acc, 0.25)
        hx0 = lx - int(3 * s)
        bg[lamp_top : lamp_top + max(1, int(2 * s)), max(0, hx0) : lx + int(5 * s)] = mix(
            (40, 40, 44), dim, 0.2
        )
        ly = lamp_top + max(1, int(2 * s))
        # Cone of light, widening downwards
        dy = Y - ly
        spread = np.maximum(dy, 0) * 0.55 + 2 * s
        cone = np.exp(-(((X - lx - 0.5) / spread) ** 2)) * (dy > 0) * np.exp(-dy / (h * 0.9))
        halo = np.exp(-((X - lx) ** 2 + (Y - ly) ** 2) / (2 * (7 * s) ** 2))
        self._light = (0.8 + 1.4 * cone + 1.2 * halo).astype(np.float32)
        bg += (cone * 0.25 + halo * 0.7)[..., None] * lamp_col
        if 0 <= ly < h:
            bg[ly, max(0, lx - 1) : lx + 3] = mix((255, 240, 200), hi, 0.2)
        self._bg = bg.astype(np.float32)
        # Ground snow: lit by the lamp, with faint sparkle texture
        snow = mix((150, 158, 180), hi, 0.2)
        grain = 0.92 + 0.08 * rng.random_sample((h, w)).astype(np.float32)
        pool = np.exp(-(((X - lx) / (60 * s)) ** 2))
        self._snow = (snow * (0.55 + 0.55 * pool)[..., None] * grain[..., None]).astype(np.float32)
        self._snow_lit = (lamp_col * 0.2 * pool[..., None]).astype(np.float32)
        self._flake_col = mix((235, 238, 250), hi, 0.2)
        fox = {}
        for k, v in _FOX_COLS.items():
            r, g_, b = (int(c) for c in mix(v, dim, 0.15))
            fox[k] = (r, g_, b)
        self._fox_spr = [compile_sprite(a, fox) for a in _FOX]
        self._fox_spr_l = [compile_sprite([r[::-1] for r in a], fox) for a in _FOX]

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

        Y = np.arange(h, dtype=np.float32)[:, None]
        ground = self._ground()
        # Ground snow with a soft anti-aliased top edge and a lit crust
        cover = np.clip(Y - ground[None, :] + 1.0, 0.0, 1.0)
        crust = np.clip(1.0 - np.abs(Y - ground[None, :] - 0.5), 0.0, 1.0)
        frame = self._bg + (self._snow - self._bg) * cover[..., None]
        frame += crust[..., None] * self._snow_lit * 2.0
        self._draw_fox(frame, ground)

        # Flakes: one splat, brightened inside the lamp's light
        live = self._live & (self._y >= 0) & (self._y < h)
        xi = self._x[live].astype(np.int32) % w
        yi = self._y[live].astype(np.int32)
        m = yi < h
        xi, yi = xi[m], yi[m]
        lit = np.take(self._light, yi * w + xi)
        wt = self._bright[live][m] * lit
        big = self._big[live][m]
        idx = [yi * w + xi]
        wts = [wt]
        if big.any():
            bx = np.minimum(xi[big] + 1, w - 1)
            by = np.minimum(yi[big] + 1, h - 1)
            idx += [yi[big] * w + bx, by * w + xi[big]]
            wts += [wt[big] * 0.5, wt[big] * 0.5]
        a = self._spl > 0
        if a.any():
            sx = self._spx[a].astype(np.int32) % w
            sy = np.clip(self._spy[a].astype(np.int32), 0, h - 1)
            idx.append(sy * w + sx)
            wts.append(np.clip(self._spl[a], 0, 1) * 0.6)
        acc = np.bincount(np.concatenate(idx), weights=np.concatenate(wts), minlength=h * w)
        frame += np.minimum(acc, 1.6).reshape(h, w, 1).astype(np.float32) * self._flake_col * 0.75
        np.clip(frame, 0, 255, out=frame)
        return frame.astype(np.uint8)

    def _draw_fox(self, frame: np.ndarray, ground: np.ndarray) -> None:
        if self._fox is None:
            return
        x, d, ft = self._fox
        w = self._w
        xi = int(x)
        gx = min(w - 1, max(0, xi + 6))
        fr = int(ft * 8) % 2
        spr = self._fox_spr[fr] if d > 0 else self._fox_spr_l[fr]
        blit_sprite(frame, spr, xi, int(ground[gx]) - 5)


snow = _SnowEffect()
