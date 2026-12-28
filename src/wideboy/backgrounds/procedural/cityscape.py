from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

# Material ids. Every pixel of the baked textures is a material, coloured
# through a small per-palette LUT, so a palette change never re-bakes.
_SKY = 0  # 0..63: sky gradient by height
_N_SKY = 64
_STAR = 64  # 64..71: star brightness
_MOON = 72  # 72..79: moon disc shades and halo
_LAYER0 = 80  # each layer owns 40 ids from here
_WALL = 0  # +0..7: wall shades
_LIT = 8  # +8..15: lit window colours
_DARK = 16  # +16..17: unlit windows
_NEON = 18  # +18..25: neon (4 palette roles x bright/dim)
_EMPTY = 255
_N_LAYERS = 3

# Per layer: (height range as a fraction of h, width range px at h=64,
# gap range px, scroll px/s, window pitch, window size, haze)
_LAYERS = (
    ((0.38, 0.80), (8, 22), (0, 2), 5.0, 2, 1, 0.55),
    ((0.30, 0.88), (12, 30), (1, 7), 12.0, 3, 1, 0.25),
    ((0.22, 0.62), (18, 44), (6, 34), 28.0, 4, 2, 0.0),
)

_WARM = ((255, 196, 110), (235, 160, 80), (255, 225, 160), (190, 120, 60))
_COOL = ((150, 190, 255), (120, 160, 230))


class _CityscapeEffect(Effect):
    """A city skyline at night, scrolling past in three layers of depth.

    Far towers fade into the haze under a moonlit sky, and nearer blocks
    pass in front. Windows switch on and off as people come and go, and the
    city slowly fills up and empties again. Neon signs glow on the nearer
    buildings, and every so often one flickers. Rooftop warning lights
    blink in step, cars run along the street, and now and then a lit train
    crosses the viaduct or a plane drifts over with its strobes flashing.
    """

    name = "cityscape"
    default_palette = "neon"
    tags = ("nostalgic", "energetic", "dark")

    _TOGGLES = 6.0  # window switches per second (all layers)
    _TRAIN_MIN = 14.0
    _TRAIN_MAX = 24.0
    _PLANE_MIN = 10.0
    _PLANE_MAX = 18.0
    _N_CARS = 18

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._lut_key: tuple | None = None

    # ------------------------------------------------------------------ init

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._s = s = h / 64.0
        rng = np.random.RandomState(1984)
        self._rng = np.random.RandomState(7)
        self._street = max(1, int(round(3 * s))) if h >= 8 else 0
        self._ground = h - self._street  # buildings stand on this row
        self._L = L = max(64, w * 3)
        self._Y = np.arange(h, dtype=np.int32)[:, None]
        self._X = np.arange(w, dtype=np.int32)[None, :]

        self._bake_sky(rng)
        self._mats: list[np.ndarray] = []
        self._tops: list[np.ndarray] = []
        self._wins: list[tuple] = []
        self._lights: list[tuple] = []
        self._signs: list[list] = []
        for k in range(_N_LAYERS):
            self._bake_layer(k, rng)
        self._track_y = int(round(self._ground - h * 0.36))
        self._pillar_gap = max(6, int(round(64 * s)))
        self._pillar_w = max(1, int(round(3 * s)))
        # One flat texture for the gather: sky, then each layer
        self._base = [0]
        flat = [self._sky.ravel()]
        for m in self._mats:
            self._base.append(self._base[-1] + flat[-1].size)
            flat.append(m.ravel())
        self._flat = np.concatenate(flat)
        self._views = []
        off = self._base[1]
        for m in self._mats:
            self._views.append(self._flat[off : off + m.size].reshape(m.shape))
            off += m.size
        self._sky_idx = (self._Y * w + self._X).astype(np.int32)
        self._row_off = [(self._Y * (L + w)).astype(np.int32) for _ in range(_N_LAYERS)]

        self._scroll = [float(rng.uniform(0, L)) for _ in range(_N_LAYERS)]
        self._time = 0.0
        self._fill_phase = 0.0
        self._train = None  # [x, dir]
        self._next_train = 6.0
        self._plane = None  # [x, y, dir]
        self._next_plane = 3.0
        self._flicker = None  # [layer, sign idx, time left]
        self._next_flicker = 5.0
        n = self._N_CARS
        self._car_x = rng.uniform(0, w, n).astype(np.float32)
        self._car_dir = np.where(np.arange(n) % 2 == 0, 1, -1).astype(np.int32)
        self._car_v = (rng.uniform(40, 70, n) * s).astype(np.float32)
        self._last_t = None
        self._lut_key = None

    def _bake_sky(self, rng: np.random.RandomState) -> None:
        h, w, s = self._h, self._w, self._s
        y = np.arange(h, dtype=np.float32)[:, None]
        g = np.clip(y / max(1, self._ground - 1), 0, 1)
        sky = (np.rint(g * (_N_SKY - 1)) + np.zeros((1, w))).astype(np.uint8)
        # Stars, thinning towards the glowing horizon
        n = int(w * h * 0.005)
        sx = rng.randint(0, w, n)
        sy = (rng.random_sample(n) ** 1.8 * h * 0.7).astype(np.int32)
        sky[sy, sx] = (_STAR + rng.randint(0, 8, n)).astype(np.uint8)
        # Moon with a soft halo
        mx, my, mr = w * 0.78, h * 0.22, max(1.0, 4.5 * s)
        X = np.arange(w, dtype=np.float32)[None, :]
        d = np.sqrt((X - mx) ** 2 + (y - my) ** 2)
        halo = (d > mr) & (d < mr * 3.2)
        sky[halo] = (_MOON + 4 + np.clip((d[halo] - mr) / (mr * 2.2) * 4, 0, 3)).astype(np.uint8)
        disc = d <= mr
        shade = np.clip((X - mx + y - my) / (mr * 2) + 0.5, 0, 1)  # lit from the upper left
        sky[disc] = (_MOON + np.clip(shade[disc] * 3.99, 0, 3)).astype(np.uint8)
        self._sky = sky
        self._star_pos = (sy, sx)

    def _bake_layer(self, k: int, rng: np.random.RandomState) -> None:
        h, w, s, L = self._h, self._w, self._s, self._L
        (hlo, hhi), (wlo, whi), (glo, ghi), _speed, pitch, wsz, _haze = _LAYERS[k]
        base = _LAYER0 + 40 * k
        mat = np.full((h, L + w), _EMPTY, dtype=np.uint8)
        g = self._ground
        pitch = max(1, int(round(pitch * s)))
        wsz = max(1, int(round(wsz * s)))
        wy, wx, lit_ok = [], [], []
        lights = []
        signs = []
        x = int(rng.randint(0, 6))
        while True:
            bw = max(2, int(round(rng.uniform(wlo, whi) * s)))
            if x + bw > L:
                break
            bh = max(1, int(round(rng.uniform(hlo, hhi) * g)))
            top = max(1, g - bh)
            shade = int(rng.randint(0, 6))
            mat[top:g, x : x + bw] = base + _WALL + shade
            if bw >= 4:
                mat[top:g, x] = base + _WALL + min(7, shade + 2)  # lit edge
                mat[top:g, x + bw - 1] = base + _WALL + max(0, shade - 1)
            roof = top
            r = rng.random_sample()
            if r < 0.22 and bw >= 8:  # stepped crown
                sw = max(2, bw // 2)
                sx0 = x + (bw - sw) // 2
                st = max(1, top - int(round(rng.uniform(3, 8) * s)))
                mat[st:top, sx0 : sx0 + sw] = base + _WALL + shade
                roof = st
                if rng.random_sample() < 0.5:
                    sx0 = sx0 + sw // 2
                    sw = 1
                    st2 = max(1, st - int(round(rng.uniform(2, 6) * s)))
                    mat[st2:st, sx0] = base + _WALL + shade
                    roof = st2
                lights.append((roof, sx0 + sw // 2))
            elif r < 0.45:  # antenna mast with a warning light
                ax = x + int(rng.randint(1, max(2, bw - 1)))
                at = max(1, top - int(round(rng.uniform(3, 10) * s)))
                mat[at:top, ax] = base + _WALL + 1
                roof = at
                lights.append((at, ax))
            elif r < 0.55 and bw >= 6:  # spire
                peak = int(round(rng.uniform(4, 10) * s))
                for i in range(peak):
                    half = int((bw // 2) * (1 - (i + 1) / (peak + 1)))
                    cx = x + bw // 2
                    yy = top - 1 - i
                    if yy >= 1 and half >= 0:
                        mat[yy, cx - half : cx + half + 1] = base + _WALL + shade
                roof = max(1, top - peak)
                lights.append((roof, x + bw // 2))
            elif bw >= 10 and rng.random_sample() < 0.4:
                lights.append((top - 1 if top > 1 else top, x + 1))
                lights.append((top - 1 if top > 1 else top, x + bw - 2))
            # Windows: a grid in the wall, some floors dark, some blocks dark
            busy = rng.uniform(0.1, 0.65) if rng.random_sample() > 0.12 else 0.0
            cool = rng.random_sample() < 0.25
            gy = np.arange(top + pitch, g - wsz + 1, pitch, dtype=np.int32)
            gx = np.arange(x + 1 + (bw % pitch) // 2, x + bw - wsz, pitch, dtype=np.int32)
            gx = gx[gx + wsz <= x + bw - 1]
            gy = gy[rng.random_sample(len(gy)) >= 0.12]  # some floors empty
            if len(gy) and len(gx):
                yy, xx = np.meshgrid(gy, gx, indexing="ij")
                yy, xx = yy.ravel(), xx.ravel()
                nwin = len(yy)
                on = rng.random_sample(nwin) < busy
                if cool:
                    lit = _LIT + 4 + rng.randint(0, 2, nwin)
                else:
                    lit = _LIT + rng.randint(0, 4, nwin)
                col = (base + np.where(on, lit, _DARK + rng.randint(0, 2, nwin))).astype(np.uint8)
                for dy in range(wsz):
                    for dx in range(wsz):
                        mat[yy + dy, xx + dx] = col
                wy.append(yy)
                wx.append(xx)
                lit_ok.append(np.full(nwin, 1 if cool else 0, dtype=np.int8))
            # Neon signs on the nearer layers
            if k >= 1 and rng.random_sample() < (0.18 if k == 1 else 0.32) and bw >= 6:
                role = int(rng.randint(0, 4))
                if rng.random_sample() < 0.5 and g - top > 14 * s:
                    sw, sh = max(1, int(round(2 * s))), int(round(rng.uniform(8, 16) * s))
                    sx0 = x + int(rng.randint(1, max(2, bw - sw)))
                    sy0 = top + int(round(rng.uniform(2, 6) * s))
                else:
                    sw, sh = max(2, bw - 2), max(1, int(round(2 * s)))
                    sx0, sy0 = x + 1, top + 1
                sy1 = min(g, sy0 + sh)
                if sy1 > sy0:
                    mat[sy0:sy1, sx0 : sx0 + sw] = base + _NEON + role * 2
                    signs.append((sy0, sy1, sx0, sx0 + sw, base + _NEON + role * 2))
            x += bw + int(round(rng.uniform(glo, ghi) * s))
        mat[:, L:] = mat[:, :w]
        covered = mat != _EMPTY
        top_col = np.where(covered.any(axis=0), covered.argmax(axis=0), h).astype(np.int32)
        self._mats.append(mat)
        self._tops.append(top_col)
        wy_a = np.concatenate(wy) if wy else np.zeros(0, dtype=np.int32)
        wx_a = np.concatenate(wx) if wx else np.zeros(0, dtype=np.int32)
        cool_a = np.concatenate(lit_ok) if lit_ok else np.zeros(0, dtype=np.int8)
        self._wins.append((wy_a, wx_a, cool_a, wsz, base))
        self._lights.append(
            (
                np.array([p[0] for p in lights], dtype=np.int32),
                np.array([p[1] for p in lights], dtype=np.int32),
                rng.random_sample(len(lights)) < 0.8,  # most blink in step
            )
        )
        self._signs.append(signs)

    # ------------------------------------------------------------ simulation

    def _set_window(self, k: int, i: int, mat_id: int) -> None:
        wy, wx, _cool, wsz, _base = self._wins[k]
        v = self._views[k]
        y, x = int(wy[i]), int(wx[i])
        v[y : y + wsz, x : x + wsz] = mat_id
        if x < self._w:
            v[y : y + wsz, x + self._L : x + self._L + wsz] = mat_id

    def _set_sign(self, k: int, sign: tuple, mat_id: int) -> None:
        y0, y1, x0, x1, _m = sign
        v = self._views[k]
        v[y0:y1, x0:x1] = mat_id
        if x0 < self._w:
            v[y0:y1, x0 + self._L : x1 + self._L] = mat_id

    def _step(self, dt: float) -> None:
        self._time += dt
        rng = self._rng
        w, h, s, L = self._w, self._h, self._s, self._L
        for k in range(_N_LAYERS):
            self._scroll[k] = (self._scroll[k] + _LAYERS[k][3] * s * dt) % L

        # Windows come and go; the city fills and empties over a slow cycle
        self._fill_phase += dt
        target = 0.32 + 0.14 * math.sin(self._fill_phase * math.tau / 150.0)
        n = rng.poisson(self._TOGGLES * dt)
        for _ in range(n):
            k = int(rng.randint(0, _N_LAYERS))
            wy, wx, cool, _wsz, base = self._wins[k]
            if len(wy) == 0:
                continue
            i = int(rng.randint(0, len(wy)))
            on = rng.random_sample() < target
            if on:
                c = 4 + int(rng.randint(0, 2)) if cool[i] else int(rng.randint(0, 4))
                self._set_window(k, i, base + _LIT + c)
            else:
                self._set_window(k, i, base + _DARK + int(rng.randint(0, 2)))

        # Twinkle a few stars
        sy, sx = self._star_pos
        if len(sy):
            j = rng.randint(0, len(sy), 3)
            keep = self._sky[sy[j], sx[j]] >= _STAR
            keep &= self._sky[sy[j], sx[j]] < _STAR + 8
            jj = j[keep]
            self._flat[sy[jj] * w + sx[jj]] = (_STAR + rng.randint(0, 8, len(jj))).astype(np.uint8)

        # A neon sign stutters now and then
        self._next_flicker -= dt
        if self._flicker is None and self._next_flicker <= 0:
            self._next_flicker = rng.uniform(5.0, 11.0)
            k = 1 + int(rng.randint(0, 2))
            if self._signs[k]:
                self._flicker = [k, int(rng.randint(0, len(self._signs[k]))), rng.uniform(0.8, 2.0)]
        if self._flicker is not None:
            k, i, left = self._flicker
            sign = self._signs[k][i]
            left -= dt
            if left <= 0:
                self._set_sign(k, sign, sign[4])
                self._flicker = None
            else:
                self._set_sign(k, sign, sign[4] + (1 if rng.random_sample() < 0.55 else 0))
                self._flicker[2] = left

        # Train on the viaduct, plane overhead
        self._next_train -= dt
        if self._train is None and self._next_train <= 0 and h >= 16:
            d = 1 if rng.random_sample() < 0.5 else -1
            self._train = [-self._train_len() if d > 0 else w + 0.0, d]
        if self._train is not None:
            self._train[0] += self._train[1] * 95.0 * s * dt
            if self._train[0] > w + 4 or self._train[0] < -self._train_len() - 4:
                self._train = None
                self._next_train = rng.uniform(self._TRAIN_MIN, self._TRAIN_MAX)
        self._next_plane -= dt
        if self._plane is None and self._next_plane <= 0:
            d = 1 if rng.random_sample() < 0.5 else -1
            self._plane = [
                -4.0 if d > 0 else w + 4.0,
                rng.uniform(0.08, 0.3) * h,
                d,
                rng.uniform(-0.6, 0.6) * s,
            ]
        if self._plane is not None:
            p = self._plane
            p[0] += p[2] * 22.0 * s * dt
            p[1] += p[3] * dt
            if p[0] < -6 or p[0] > w + 6:
                self._plane = None
                self._next_plane = rng.uniform(self._PLANE_MIN, self._PLANE_MAX)

        # Street traffic
        self._car_x += self._car_dir * self._car_v * dt
        span = w + 20
        self._car_x = (self._car_x + 10) % span - 10

    def _train_len(self) -> float:
        return 4 * 30 * self._s

    # --------------------------------------------------------------- palette

    def _build_lut(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._lut_key:
            return
        self._lut_key = key
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)
        roles = (pri, sec, acc, hi)

        def mix(base, col, f=0.2) -> np.ndarray:
            return np.array(base, dtype=np.float32) * (1 - f) + col * f

        lut = np.zeros((256, 3), dtype=np.float32)
        # Night sky: deep at the top, city glow at the horizon
        g = np.linspace(0, 1, _N_SKY, dtype=np.float32)[:, None]
        zen = mix((4, 6, 18), dim, 0.35)
        glow = mix((60, 34, 44), pri * 0.5 + acc * 0.5, 0.35)
        lut[_SKY : _SKY + _N_SKY] = zen * (1 - g**2.2) + glow * g**2.2
        lut[_STAR : _STAR + 8] = np.linspace(30, 190, 8)[:, None] * mix((1, 1, 1), hi / 255.0, 0.3)
        moon = mix((235, 230, 205), hi, 0.15)
        for i in range(4):
            lut[_MOON + i] = moon * (0.7 + 0.1 * i)
            lut[_MOON + 4 + i] = zen * 0.4 + glow * 0.1 + moon * (0.22 - 0.05 * i)
        warm = [mix(c, hi, 0.15) for c in _WARM]
        cool = [mix(c, sec, 0.3) for c in _COOL]
        for k in range(_N_LAYERS):
            base = _LAYER0 + 40 * k
            haze = _LAYERS[k][6]
            wall = mix((14, 15, 24), dim, 0.3)
            hz = glow * 0.55 + zen * 0.45
            for i in range(8):
                c = wall * (0.95 + 0.12 * i) + 3
                lut[base + _WALL + i] = c * (1 - haze) + hz * haze
            lit_gain = 1.0 - 0.45 * haze
            for i, c in enumerate(warm + cool):
                lut[base + _LIT + i] = (c * lit_gain) * (1 - haze * 0.4) + hz * haze * 0.4
            for i in (6, 7):
                lut[base + _LIT + i] = warm[0] * 0.5 * lit_gain
            lut[base + _DARK] = lut[base + _WALL] * 0.75
            lut[base + _DARK + 1] = lut[base + _WALL + 2] * 0.9 + 4
            for r, c in enumerate(roles):
                neon = np.clip(c * 1.1 + 30, 0, 255) * (1 - haze * 0.5)
                lut[base + _NEON + r * 2] = neon
                lut[base + _NEON + r * 2 + 1] = neon * 0.18 + lut[base + _WALL] * 0.8
        self._lut = np.clip(lut, 0, 255).astype(np.uint8)
        self._road = np.clip(mix((16, 16, 20), dim, 0.3), 0, 255).astype(np.uint8)
        self._kerb = np.clip(mix((60, 58, 60), hi, 0.15), 0, 255).astype(np.uint8)
        self._red = np.array((255, 40, 30), dtype=np.uint8)
        self._red_dim = np.array((90, 12, 10), dtype=np.uint8)
        self._head = np.array((255, 245, 215), dtype=np.uint8)
        self._train_body = np.clip(mix((40, 42, 50), dim, 0.2), 0, 255).astype(np.uint8)
        self._train_win = np.clip(mix((255, 230, 170), hi, 0.2), 0, 255).astype(np.uint8)
        self._deck = np.clip(mix((52, 50, 62), dim, 0.3), 0, 255).astype(np.uint8)
        self._deck_dark = np.clip(mix((24, 24, 32), dim, 0.3), 0, 255).astype(np.uint8)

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
        self._build_lut(palette)

        Y, X = self._Y, self._X
        idx = self._sky_idx
        tops = []
        for k in range(_N_LAYERS):
            off = int(self._scroll[k])
            top = self._tops[k][off : off + w]
            tops.append(top)
            cand = self._row_off[k] + (X + (self._base[k + 1] + off))
            idx = np.where(Y >= top[None, :], cand, idx)
        frame = np.take(self._lut, np.take(self._flat, idx), axis=0)

        self._draw_plane(frame, tops)
        self._draw_lights(frame, tops)
        self._draw_viaduct(frame)
        self._draw_train(frame)
        self._draw_street(frame)
        return frame

    def _visible(self, y: np.ndarray, x: np.ndarray, tops: list, layer: int) -> np.ndarray:
        """Points of `layer` not hidden behind a nearer layer."""
        m = (x >= 0) & (x < self._w) & (y >= 0) & (y < self._h)
        xc = np.clip(x, 0, self._w - 1)
        for k in range(layer + 1, _N_LAYERS):
            m &= y < tops[k][xc]
        return m

    def _draw_lights(self, frame: np.ndarray, tops: list) -> None:
        tm = self._time
        on_sync = (tm % 1.6) < 0.5
        for k in range(_N_LAYERS):
            ly, lx, sync = self._lights[k]
            if len(ly) == 0:
                continue
            off = int(self._scroll[k])
            x = lx - off
            x = np.where(x < 0, x + self._L, x)
            on = np.where(sync, on_sync, ((tm + lx * 0.013) % 1.3) < 0.45)
            m = self._visible(ly, x, tops, k) & on
            if not m.any():
                continue
            yy, xx = ly[m], x[m]
            frame[yy, xx] = self._red if k > 0 else self._red_dim * 2
            if k == 2:  # a little glow on the nearest masts
                for dy, dx in ((0, -1), (0, 1), (-1, 0)):
                    gy, gx = yy + dy, xx + dx
                    g = (gx >= 0) & (gx < self._w) & (gy >= 0)
                    frame[gy[g], gx[g]] = np.maximum(frame[gy[g], gx[g]], self._red_dim)

    def _draw_viaduct(self, frame: np.ndarray) -> None:
        """An elevated railway in the foreground, scrolling with the near layer."""
        h, w = self._h, self._w
        ty = self._track_y + 1
        if h < 16 or not 0 <= ty < h:
            return
        frame[ty] = self._deck
        if ty + 1 < h:
            frame[ty + 1] = self._deck_dark
        gap, pw = self._pillar_gap, self._pillar_w
        off = int(self._scroll[2]) % gap
        for px in range(-off, w, gap):
            x0, x1 = max(0, px), min(w, px + pw)
            if x1 > x0:
                frame[ty + 2 : self._ground, x0:x1] = self._deck_dark
                frame[ty + 2 : self._ground, x0] = self._deck

    def _draw_train(self, frame: np.ndarray) -> None:
        if self._train is None:
            return
        s, w = self._s, self._w
        x0 = int(self._train[0])
        ln = int(self._train_len())
        ty = self._track_y
        th = max(2, int(round(4 * s)))
        y0 = ty + 1 - th
        if y0 < 0:
            return
        xs = np.arange(max(0, x0), min(w, x0 + ln), dtype=np.int32)
        if len(xs) == 0:
            return
        rel = xs - x0
        car = max(4, int(round(30 * s)))
        gap = (rel % car) >= car - max(1, int(round(s)))
        for yy in range(y0, ty + 1):
            vis = ~gap
            if yy == y0 + th // 2 - (1 if th > 2 else 0) or (th == 2 and yy == y0):
                win = vis & ((rel % max(2, int(round(3 * s)))) != 0)
                frame[yy, xs[win]] = self._train_win
                frame[yy, xs[vis & ~win]] = self._train_body
            else:
                frame[yy, xs[vis]] = self._train_body
        # Headlight at the front
        fx = x0 + ln - 1 if self._train[1] > 0 else x0
        if 0 <= fx < w:
            frame[ty - 1, fx] = self._head

    def _draw_plane(self, frame: np.ndarray, tops: list) -> None:
        if self._plane is None:
            return
        px, py, d, _vy = self._plane
        tm = self._time
        x = int(px)
        y = int(py)
        pts = [
            (y, x - d, (200, 30, 30) if d > 0 else (30, 200, 60)),
            (y, x + d, (30, 200, 60) if d > 0 else (200, 30, 30)),
        ]
        if (tm % 1.2) < 0.08 or 0.2 < (tm % 1.2) < 0.28:
            pts.append((y - 1, x, (255, 255, 255)))
        for yy, xx, c in pts:
            if (
                0 <= yy < self._h
                and 0 <= xx < self._w
                and all(yy < tops[k][xx] for k in range(_N_LAYERS))
            ):
                frame[yy, xx] = c

    def _draw_street(self, frame: np.ndarray) -> None:
        st = self._street
        if st <= 0:
            return
        h, w = self._h, self._w
        g = self._ground
        frame[g:] = self._road
        frame[g] = self._kerb
        if st < 2:
            return
        x = self._car_x.astype(np.int32)
        d = self._car_dir
        lane = np.where(d > 0, g + 1, h - 1)
        ln = max(2, int(round(6 * self._s)))
        for i in range(len(x)):
            front = x[i] if d[i] > 0 else x[i] - ln + 1
            rear = x[i] - ln + 1 if d[i] > 0 else x[i]
            y = lane[i]
            lo, hi = min(front, rear), max(front, rear)
            if hi < 0 or lo >= w:
                continue
            frame[y, max(0, lo) : min(w, hi + 1)] = self._train_body
            if 0 <= front < w:
                frame[y, front] = self._head
            if 0 <= rear < w:
                frame[y, rear] = self._red


cityscape = _CityscapeEffect()
