from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import blit_sprite, compile_sprite, periodic_noise, ramp_lut

# ---------------------------------------------------------------------------
# Sprites (char grids; "." is transparent). Player heli faces right, enemies left.
# ---------------------------------------------------------------------------

_HELI_ART = [
    "......................111.......................",
    "..11.............88888888888....................",
    "..121..........882222222222228888...............",
    "...121.......8822222222222222222448.............",
    "...1221....88222222222222222222224444...........",
    "...12228882222222222222222222222224455448.......",
    "...1222222222222222222222222222222222222228.....",
    "...111111111112222222222222222222222222222221...",
    "..............1133333333333333333333333333311666",
    "................11166666666666666611111111......",
    "..................66666666666666666.............",
    "...................7.....7.........7....7.......",
    "................777777777777777777777777777.....",
]
_HELI_COLORS = {
    "1": (34, 36, 44),
    "2": (58, 62, 74),
    "3": (175, 180, 192),
    "4": (190, 115, 30),
    "5": (255, 232, 160),
    "6": (24, 24, 28),
    "7": (96, 98, 110),
    "8": (112, 118, 134),
}
_HELI_MAST = (23, 0)
_HELI_TAIL_ROTOR = (3, 3)
_HELI_NOSE = (47, 8)
_HELI_POD = (26, 10)

_TANK_ART = [
    "..........eeee......",
    "dddd....eeeeeeee....",
    "...ddddeeeeeeeeee...",
    "...gggggggggggggggg.",
    "..gggggggggggggggggg",
    "..kakakakakakakakak.",
    "...kkkkkkkkkkkkkkk..",
]
_TANK_COLORS = {
    "e": (120, 128, 64),
    "d": (52, 56, 30),
    "g": (88, 96, 48),
    "k": (34, 34, 30),
    "a": (70, 70, 62),
}

_AA_ART = [
    "d.....d.....",
    ".d.....d....",
    "..d.....d...",
    "...ssssss...",
    "..ssmmmmss..",
    ".ssmmmmmmss.",
    "ssssssssssss",
    "kkkkkkkkkkkk",
]
_AA_COLORS = {
    "d": (60, 60, 66),
    "s": (110, 104, 92),
    "m": (150, 144, 128),
    "k": (40, 38, 36),
}

_JET_ART = [
    "...........ff....",
    "..........fff....",
    "..cc...jjjjjjjjj.",
    "jjjjjjjjjjjjjjjjj",
    "..vvvvvvvvvvvvv..",
    ".......ww........",
]
_JET_COLORS = {
    "f": (90, 96, 112),
    "c": (90, 200, 255),
    "j": (140, 146, 162),
    "v": (92, 98, 112),
    "w": (60, 64, 74),
}

_EHELI_ART = [
    "........r.........",
    "....hhhhhh.....bb.",
    "..hhccchhhhh..bhb.",
    ".hhcchhhhhhhhhhh..",
    "hhhhhhhhhhhhhhh...",
    ".hhhhhhhhhhh......",
    "..k.....k.........",
    ".kkkkkkkkkk.......",
]
_EHELI_COLORS = {
    "r": (60, 60, 60),
    "h": (64, 92, 52),
    "c": (150, 210, 230),
    "b": (44, 64, 36),
    "k": (40, 40, 40),
}


# Particle kinds
_FIRE, _SMOKE, _SPARK, _DEBRIS, _DUST = 0, 1, 2, 3, 4
_ADDITIVE = np.array([True, False, True, False, False])
_GRAVITY = np.array([-14.0, -9.0, 40.0, 90.0, 6.0], dtype=np.float32)
_DRAG = np.array([2.6, 1.2, 1.0, 0.3, 2.0], dtype=np.float32)

# Fire colour ramp: index 0 = dead, last = fresh
_FIRE_RAMP = np.array(
    [
        [30, 6, 2],
        [150, 30, 8],
        [235, 90, 20],
        [255, 165, 40],
        [255, 230, 120],
        [255, 255, 230],
    ],
    dtype=np.float32,
)


class _AirwolfEffect(Effect):
    name = "airwolf"
    default_palette = "sunset"
    tags = ("nostalgic", "energetic", "game")

    _CRUISE_SPEED = 70.0
    _ATTACK_SPEED = 92.0
    _CYCLE = 11.0
    _CRUISE_LEN = 3.5
    _MAX_PARTICLES = 900

    _HELI_STIFF = 9.0
    _HELI_DAMP = 5.0
    _HELI_CLEAR = 9

    _GUN_RATE = 14.0
    _BULLET_SPEED = 560.0
    _MISSILE_MIN = 0.9
    _MISSILE_MAX = 1.8

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._sky_key: tuple | None = None
        self._sky: np.ndarray | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        rng = np.random.RandomState(1984)
        L = w * 4
        self._L = L

        # Far mesas: flat-topped silhouettes
        far = np.full(L, h * 0.70, dtype=np.float32)
        far += periodic_noise(rng, L, [(3, 1.5), (11, 0.8)])
        xs = np.arange(L, dtype=np.float32)
        for _ in range(9):
            c = rng.uniform(0, L)
            top = rng.uniform(h * 0.36, h * 0.55)
            hw = rng.uniform(20, 70)
            d = np.abs((xs - c + L / 2) % L - L / 2)
            prof = top + np.maximum(0, d - hw) * rng.uniform(0.5, 1.2)
            far = np.minimum(far, prof)
        self._far = far

        # Mid ridges
        mid = h * 0.74 + periodic_noise(rng, L, [(5, 3.0), (13, 2.0), (37, 1.0), (91, 0.5)])
        self._mid = mid.astype(np.float32)

        # Near canyon floor + hoodoo pillars
        base = h * 0.86 + periodic_noise(rng, L, [(4, 2.5), (9, 1.6), (29, 0.8), (77, 0.4)])
        base = np.clip(base, h * 0.74, h - 3).astype(np.float32)
        near = base.copy()
        n_pillars = 12
        centers = np.sort(rng.uniform(0, L, n_pillars))
        for c in centers:
            pw = rng.uniform(4, 9)
            ph = rng.uniform(14, 26)
            cap = pw + rng.uniform(2, 4)
            d = np.abs((xs - c + L / 2) % L - L / 2)
            top = base - ph
            shaft = np.where(d <= pw / 2, top + 2, np.inf)
            capm = np.where(d <= cap / 2, top, np.inf)
            near = np.minimum(near, np.minimum(shaft, capm))
        self._near = near.astype(np.float32)
        self._near_base = base
        self._pillar = near < base - 1

        self._strata = np.array(
            [
                [196, 112, 56],
                [164, 82, 42],
                [214, 146, 80],
                [136, 64, 36],
                [182, 98, 52],
                [150, 74, 40],
            ],
            dtype=np.float32,
        )
        self._strata_wobble = periodic_noise(rng, L, [(7, 1.5), (23, 0.8)])

        self._bake_layers()
        self._cols = np.arange(w, dtype=np.int64)

        self._stars = [
            (int(rng.randint(0, w)), int(rng.randint(0, int(h * 0.3))), rng.uniform(0, math.tau))
            for _ in range(60)
        ]

        # Sprites
        self._heli = {
            -1: compile_sprite(_HELI_ART, _HELI_COLORS, -0.06),
            0: compile_sprite(_HELI_ART, _HELI_COLORS, 0.0),
            1: compile_sprite(_HELI_ART, _HELI_COLORS, 0.07),
        }
        self._tank = compile_sprite(_TANK_ART, _TANK_COLORS)
        self._aa = compile_sprite(_AA_ART, _AA_COLORS)
        self._jet = compile_sprite(_JET_ART, _JET_COLORS)
        self._eheli = compile_sprite(_EHELI_ART, _EHELI_COLORS)
        self._sizes = {
            "tank": (20, 7),
            "aa": (12, 8),
            "jet": (17, 6),
            "eheli": (18, 8),
        }

        # State
        self._scroll = 0.0
        self._speed = self._CRUISE_SPEED
        self._time = 0.0
        self._hx = w * 0.15
        self._hy = h * 0.4
        self._hvy = 0.0
        self._pitch = 0
        self._enemies: list[dict] = []
        self._bullets: list[list[float]] = []
        self._missiles: list[dict] = []
        self._eshots: list[dict] = []
        self._rings: list[list[float]] = []
        self._flash = 0.0
        self._shake = 0.0
        self._gun_timer = 0.0
        self._missile_timer = 1.5
        self._ground_timer = 1.0
        self._air_timer = 2.5
        self._rng = np.random.RandomState(7)

        n = self._MAX_PARTICLES
        self._p_x = np.zeros(n, dtype=np.float32)
        self._p_y = np.zeros(n, dtype=np.float32)
        self._p_vx = np.zeros(n, dtype=np.float32)
        self._p_vy = np.zeros(n, dtype=np.float32)
        self._p_life = np.zeros(n, dtype=np.float32)
        self._p_max = np.ones(n, dtype=np.float32)
        self._p_kind = np.zeros(n, dtype=np.int32)
        self._p_size = np.ones(n, dtype=np.int32)
        self._p_cursor = 0

    def _bake_layers(self) -> None:
        """Pre-render each parallax layer to a wrap-padded texture + mask."""
        h, w, L = self._h, self._w, self._L
        ys = np.arange(h, dtype=np.float32)[:, None]

        def pad(a: np.ndarray) -> np.ndarray:
            return np.ascontiguousarray(np.concatenate([a, a[:, :w]], axis=1))

        # Far mesas
        hf = self._far[None, :]
        depth = ys - hf
        m = depth >= 0
        tex = np.empty((h, L, 3), dtype=np.float32)
        tex[:] = (78, 34, 70)
        tex[m & (depth < 1)] = (120, 56, 90)
        far = (0.15, pad(tex), pad(m))

        # Mid ridges with sunlit rim
        hm = self._mid[None, :]
        depth = ys - hm
        m = depth >= 0
        shade = (1.0 - 0.5 * np.clip(depth / 10.0, 0, 1))[..., None]
        tex = np.array([110, 44, 40], dtype=np.float32) * shade
        tex[m & (depth < 1)] = (200, 96, 56)
        mid = (0.42, pad(tex.astype(np.float32)), pad(m))

        # Near canyon with sandstone strata
        hn = self._near[None, :]
        depth = ys - hn
        m = depth >= 0
        band = ((ys + self._strata_wobble[None, :]) // 3).astype(np.int32) % len(self._strata)
        tex = self._strata[band] * (0.92 - 0.45 * np.clip(depth / 14.0, 0, 1))[..., None]
        step = self._near - np.roll(self._near, 1)
        side = (step[None, :] < -3) & m
        tex[side] *= 0.55
        tex[m & (depth < 1)] = (246, 196, 128)
        near = (1.0, pad(tex.astype(np.float32)), pad(m))

        self._layers = [far, mid, near]

    def _build_sky(self, palette: Palette) -> None:
        key = (palette.dim, palette.accent, palette.primary, palette.secondary, palette.highlight)
        if key == self._sky_key and self._sky is not None:
            return
        self._sky_key = key
        w, h = self._w, self._h

        # Fixed sunset base so the canyon always reads right; the active
        # palette tints it slightly.
        def mix(base: tuple[float, float, float], col) -> np.ndarray:
            return np.array(base, dtype=np.float32) * 0.8 + np.array(col, dtype=np.float32) * 0.2

        dim = mix((40, 10, 30), palette.dim)
        acc = mix((255, 50, 120), palette.accent)
        pri = mix((255, 80, 40), palette.primary)
        sec = mix((255, 160, 50), palette.secondary)
        hi = mix((255, 240, 180), palette.highlight)

        stops = [(0.0, dim * 0.8), (0.32, acc * 0.45), (0.58, pri * 0.75), (0.8, sec * 0.95)]
        horizon = h * 0.8
        rows = np.zeros((h, 3), dtype=np.float32)
        for y in range(h):
            f = min(1.0, y / horizon) * 0.8
            for (a0, c0), (a1, c1) in zip(stops, stops[1:]):
                if a0 <= f <= a1:
                    k = (f - a0) / (a1 - a0)
                    rows[y] = c0 * (1 - k) + c1 * k
                    break
            else:
                rows[y] = stops[-1][1]
        sky = np.repeat(rows[:, None, :], w, axis=1)

        # Banded retro sun with glow
        scx, scy, r = w * 0.68, h * 0.5, h * 0.36
        yy = np.arange(h, dtype=np.float32)[:, None]
        xx = np.arange(w, dtype=np.float32)[None, :]
        d = np.sqrt((xx - scx) ** 2 + ((yy - scy) * 1.0) ** 2)
        glow = np.exp(-np.maximum(d - r, 0) / (h * 0.5))[..., None]
        sky = sky + glow * pri * 0.35
        vf = np.clip((yy - (scy - r)) / (2 * r), 0, 1)[..., None]
        sun_col = hi * (1 - vf) + sec * vf * 0.6 + pri * vf * 0.4
        rel = yy - scy
        band_gap = np.clip(1 + rel / 5.0, 0, 3)
        cut = (rel > -2) & (((yy - scy + 2) % 5) < band_gap)
        disc = (d <= r) & ~cut
        sky = np.where(disc[..., None], sun_col, sky)
        self._sky = np.clip(sky, 0, 255).astype(np.float32)

    # -------------------------------------------------------------- particles

    def _emit(self, x, y, vx, vy, life, kind, size=1) -> None:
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
        self._p_size[idx] = size

    def _burst(self, x, y, n, kind, speed, life, size=1, vy_bias=0.0) -> None:
        rng = self._rng
        ang = rng.uniform(0, math.tau, n)
        sp = rng.uniform(speed * 0.2, speed, n)
        lf = rng.uniform(life * 0.5, life, n)
        self._emit(
            x + rng.uniform(-1, 1, n),
            y + rng.uniform(-1, 1, n),
            np.cos(ang) * sp,
            np.sin(ang) * sp * 0.7 + vy_bias,
            lf,
            kind,
            size,
        )

    def _explode(self, x: float, y: float, big: bool = True) -> None:
        if big:
            self._burst(x, y, 70, _FIRE, 75, 0.9, size=2)
            self._burst(x, y, 30, _SPARK, 140, 0.6)
            self._burst(x, y, 14, _DEBRIS, 80, 1.4, vy_bias=-50)
            self._burst(x, y, 26, _SMOKE, 25, 2.4, size=2, vy_bias=-8)
            self._rings.append([x, y, 0.0])
            self._flash = min(1.0, self._flash + 0.55)
            self._shake = min(3.0, self._shake + 2.0)
        else:
            self._burst(x, y, 16, _FIRE, 40, 0.45, size=1)
            self._burst(x, y, 8, _SMOKE, 12, 1.4, size=2)

    def _update_particles(self, dt: float) -> None:
        alive = self._p_life > 0
        if not alive.any():
            return
        k = self._p_kind[alive]
        drag = 1.0 - np.minimum(1.0, _DRAG[k] * dt)
        self._p_vx[alive] *= drag
        self._p_vy[alive] = self._p_vy[alive] * drag + _GRAVITY[k] * dt
        self._p_x[alive] += (self._p_vx[alive] - self._speed) * dt
        self._p_y[alive] += self._p_vy[alive] * dt
        self._p_life[alive] -= dt

    def _draw_particles(self, frame: np.ndarray, additive: bool) -> None:
        h, w = self._h, self._w
        alive = self._p_life > 0
        sel = alive & (_ADDITIVE[self._p_kind] == additive)
        if not sel.any():
            return
        idx = np.flatnonzero(sel)
        a = self._p_life[idx] / self._p_max[idx]
        kind = self._p_kind[idx]
        x = self._p_x[idx].astype(np.int32)
        y = self._p_y[idx].astype(np.int32)
        size = self._p_size[idx]

        if additive:
            col = np.empty((len(idx), 3), dtype=np.float32)
            fire = kind == _FIRE
            col[fire] = ramp_lut(_FIRE_RAMP, a[fire])
            spark = ~fire
            col[spark] = np.array([255, 220, 140], dtype=np.float32) * a[spark, None]
            alpha = None
        else:
            col = np.empty((len(idx), 3), dtype=np.float32)
            smoke = kind == _SMOKE
            # Smoke starts warm then cools to grey
            col[smoke] = np.array([62, 56, 60], dtype=np.float32) + np.array(
                [70, 30, 0], dtype=np.float32
            ) * np.clip(a[smoke, None] - 0.7, 0, 1)
            deb = kind == _DEBRIS
            col[deb] = np.array([44, 36, 30], dtype=np.float32)
            emb = deb & (((np.arange(len(idx)) + int(self._time * 20)) % 5) == 0)
            col[emb] = np.array([255, 120, 30], dtype=np.float32)
            dust = kind == _DUST
            col[dust] = np.array([210, 160, 100], dtype=np.float32)
            alpha = np.where(smoke, 0.55 * a, np.where(dust, 0.5 * a, 1.0)).astype(np.float32)

        xs = [x]
        ys = [y]
        cs = [col]
        als = [alpha]
        big = size > 1
        if big.any():
            for ox, oy in ((1, 0), (0, 1), (1, 1)):
                xs.append(x[big] + ox)
                ys.append(y[big] + oy)
                cs.append(col[big] * (0.7 if additive else 1.0))
                als.append(alpha[big] if alpha is not None else None)
        X = np.concatenate(xs)
        Y = np.concatenate(ys)
        C = np.concatenate(cs)
        m = (X >= 0) & (X < w) & (Y >= 0) & (Y < h)
        if additive:
            np.add.at(frame, (Y[m], X[m]), C[m])
        else:
            A = np.concatenate(als)[m][:, None]
            frame[Y[m], X[m]] = frame[Y[m], X[m]] * (1 - A) + C[m] * A

    # ----------------------------------------------------------- world utils

    def _near_at(self, world_x: float) -> float:
        return float(self._near[int(world_x) % self._L])

    def _spawn_ground(self) -> None:
        rng = self._rng
        wx = self._scroll + self._w + rng.uniform(10, 60)
        # Avoid pillars
        for _ in range(6):
            i0 = int(wx) % self._L
            seg = self._pillar[np.arange(i0 - 12, i0 + 24) % self._L]
            if not seg.any():
                break
            wx += 30
        kind = "tank" if rng.random() < 0.55 else "aa"
        self._enemies.append(
            {
                "kind": kind,
                "wx": wx,
                "hp": 6 if kind == "tank" else 4,
                "fire": rng.uniform(0.5, 2.0),
                "wreck": 0.0,
                "hit": 0.0,
            }
        )

    def _spawn_air(self) -> None:
        rng = self._rng
        h = self._h
        if rng.random() < 0.5:
            self._enemies.append(
                {
                    "kind": "jet",
                    "x": self._w + 20.0,
                    "y": rng.uniform(h * 0.1, h * 0.45),
                    "vx": -rng.uniform(180, 260),
                    "vy": 0.0,
                    "hp": 3,
                    "hit": 0.0,
                    "fire": 99.0,
                    "falling": False,
                }
            )
        else:
            self._enemies.append(
                {
                    "kind": "eheli",
                    "x": self._w + 20.0,
                    "y": rng.uniform(h * 0.15, h * 0.5),
                    "vx": -rng.uniform(30, 60),
                    "vy": 0.0,
                    "hp": 5,
                    "hit": 0.0,
                    "fire": rng.uniform(0.6, 1.5),
                    "falling": False,
                    "phase": rng.uniform(0, math.tau),
                }
            )

    def _enemy_box(self, e: dict) -> tuple[float, float, float, float]:
        ew, eh = self._sizes[e["kind"]]
        if "wx" in e:
            sx = e["wx"] - self._scroll
            gy = self._near_at(e["wx"] + ew / 2)
            return sx, gy - eh + 1, ew, eh
        return e["x"], e["y"], ew, eh

    # ------------------------------------------------------------------ step

    def _step(self, dt: float) -> None:
        rng = self._rng
        w, h = self._w, self._h
        self._time += dt
        phase_t = self._time % self._CYCLE
        attacking = phase_t > self._CRUISE_LEN

        target_speed = self._ATTACK_SPEED if attacking else self._CRUISE_SPEED
        self._speed += (target_speed - self._speed) * min(1.0, dt * 1.5)
        self._scroll += self._speed * dt

        # Spawning
        self._ground_timer -= dt
        self._air_timer -= dt
        if self._ground_timer <= 0:
            self._spawn_ground()
            self._ground_timer = rng.uniform(0.8, 1.5) if attacking else rng.uniform(2.2, 3.5)
        if self._air_timer <= 0:
            self._spawn_air()
            self._air_timer = rng.uniform(1.6, 3.0) if attacking else rng.uniform(3.0, 5.0)

        # Helicopter motion
        hx0 = int(self._hx)
        look = self._near[(int(self._scroll) + np.arange(hx0 - 4, hx0 + 110)) % self._L]
        ground = float(look.min())
        alt_target = ground - self._HELI_CLEAR - 7
        if not attacking:
            alt_target -= 6 + 5 * math.sin(self._time * 0.7)
        alt_target += 2.5 * math.sin(self._time * 1.9)
        alt_target = max(6.0, alt_target)
        acc = self._HELI_STIFF * (alt_target - self._hy) - self._HELI_DAMP * self._hvy
        self._hvy += acc * dt
        self._hy += self._hvy * dt
        hx_target = w * (0.13 if not attacking else 0.2) + 40 * math.sin(self._time * 0.31)
        self._hx += (hx_target - self._hx) * min(1.0, dt * 0.8)
        if self._hvy < -14:
            self._pitch = -1
        elif attacking or self._hvy > 14:
            self._pitch = 1
        else:
            self._pitch = 0

        hx, hy = self._hx, self._hy
        top = hy - 7  # sprite top-left y

        # Rotor wash dust
        gy_below = self._near_at(self._scroll + hx + 24)
        if gy_below - (top + 13) < 14 and rng.random() < 0.9:
            n = 3
            self._emit(
                hx + 24 + rng.uniform(-18, 18, n),
                np.full(n, gy_below - 1),
                rng.uniform(-30, 30, n) + self._speed * 0.6,
                rng.uniform(-14, -4, n),
                rng.uniform(0.4, 0.9, n),
                _DUST,
            )

        # Targets
        live = [e for e in self._enemies if e["hp"] > 0 and not e.get("falling")]
        nose_x = hx + _HELI_NOSE[0]
        nose_y = top + _HELI_NOSE[1]
        front = []
        for e in live:
            bx, by, bw, bh = self._enemy_box(e)
            if nose_x + 20 < bx < w - 8:
                front.append((bx - nose_x, e, bx + bw / 2, by + bh / 2))
        front.sort(key=lambda f: f[0])

        # Chain gun
        self._gun_timer -= dt
        if front and front[0][0] < 480:
            while self._gun_timer <= 0:
                self._gun_timer += 1.0 / self._GUN_RATE
                _, _, tx, ty = front[0]
                ang = math.atan2(ty - nose_y, tx - nose_x) + rng.uniform(-0.03, 0.03)
                self._bullets.append(
                    [
                        nose_x,
                        nose_y,
                        math.cos(ang) * self._BULLET_SPEED,
                        math.sin(ang) * self._BULLET_SPEED,
                    ]
                )
                self._emit(
                    np.full(3, nose_x + 1),
                    np.full(3, nose_y),
                    rng.uniform(40, 120, 3) + self._speed,
                    rng.uniform(-30, 30, 3),
                    np.full(3, 0.06),
                    _SPARK,
                )
        else:
            self._gun_timer = max(self._gun_timer, 0.0)

        # Missiles
        self._missile_timer -= dt
        if self._missile_timer <= 0 and front:
            far_targets = [f for f in front if f[0] > 120] or front
            tgt = far_targets[rng.randint(len(far_targets))][1]
            px = hx + _HELI_POD[0]
            py = top + _HELI_POD[1] + 1
            self._missiles.append(
                {"x": px, "y": py, "vx": 60.0, "vy": 25.0, "t": 0.0, "target": tgt}
            )
            self._missile_timer = (
                rng.uniform(self._MISSILE_MIN, self._MISSILE_MAX)
                if attacking
                else rng.uniform(2.5, 4.0)
            )

        # Bullets
        near_screen = self._near[(int(self._scroll) + self._cols) % self._L]
        keep = []
        for b in self._bullets:
            b[0] += b[2] * dt
            b[1] += b[3] * dt
            if b[0] >= w or b[0] < 0 or b[1] < -5 or b[1] >= h:
                continue
            hit = False
            for e in live:
                if e["hp"] <= 0:
                    continue
                bx, by, bw, bh = self._enemy_box(e)
                if bx <= b[0] <= bx + bw and by - 1 <= b[1] <= by + bh + 1:
                    e["hp"] -= 1
                    e["hit"] = 0.08
                    self._burst(b[0], b[1], 5, _SPARK, 70, 0.25)
                    if e["hp"] <= 0:
                        self._kill(e)
                    hit = True
                    break
            if hit:
                continue
            if b[1] >= near_screen[int(b[0])]:
                self._burst(b[0], b[1], 3, _SPARK, 40, 0.2)
                self._burst(b[0], b[1], 3, _DUST, 25, 0.6, vy_bias=-15)
                continue
            keep.append(b)
        self._bullets = keep

        # Missiles
        keep_m = []
        for m in self._missiles:
            m["t"] += dt
            tgt = m["target"]
            if m["t"] > 0.25:
                speed = math.hypot(m["vx"], m["vy"])
                speed = min(420.0, speed + 700 * dt)
                ang = math.atan2(m["vy"], m["vx"])
                if tgt["hp"] > 0 and not tgt.get("falling"):
                    bx, by, bw, bh = self._enemy_box(tgt)
                    want = math.atan2(by + bh / 2 - m["y"], bx + bw / 2 - m["x"])
                    diff = (want - ang + math.pi) % math.tau - math.pi
                    ang += max(-4.0 * dt, min(4.0 * dt, diff))
                m["vx"] = math.cos(ang) * speed
                m["vy"] = math.sin(ang) * speed
            else:
                m["vy"] += 60 * dt
            m["x"] += m["vx"] * dt
            m["y"] += m["vy"] * dt
            # Exhaust trail
            self._emit(
                np.full(2, m["x"] - 2),
                np.full(2, m["y"]) + rng.uniform(-0.5, 0.5, 2),
                rng.uniform(-10, 10, 2) + self._speed * 0.8,
                rng.uniform(-6, 6, 2),
                rng.uniform(0.8, 1.6, 2),
                _SMOKE,
            )
            self._emit(m["x"] - 1, m["y"], -40.0 + self._speed, 0.0, 0.08, _FIRE)
            if m["x"] >= w + 10 or m["y"] < -10 or m["y"] >= h:
                continue
            exploded = False
            for e in live:
                if e["hp"] <= 0:
                    continue
                bx, by, bw, bh = self._enemy_box(e)
                if bx - 1 <= m["x"] <= bx + bw + 1 and by - 2 <= m["y"] <= by + bh + 2:
                    e["hp"] = 0
                    self._kill(e)
                    exploded = True
                    break
            if exploded:
                continue
            ix = int(m["x"])
            if 0 <= ix < w and m["y"] >= near_screen[ix]:
                self._explode(m["x"], m["y"] - 1, big=True)
                continue
            keep_m.append(m)
        self._missiles = keep_m

        # Enemies
        keep_e = []
        for e in self._enemies:
            e["hit"] = max(0.0, e["hit"] - dt)
            bx, by, bw, bh = self._enemy_box(e)
            if "wx" in e:
                if bx < -40:
                    continue
                if e["hp"] <= 0:
                    e["wreck"] += dt
                    if e["wreck"] < 9 and rng.random() < 0.6:
                        self._emit(
                            bx + bw / 2 + rng.uniform(-3, 3),
                            by + 2,
                            rng.uniform(-4, 4) + self._speed,
                            rng.uniform(-14, -6),
                            rng.uniform(1.2, 2.4),
                            _SMOKE,
                            2,
                        )
                        if rng.random() < 0.5:
                            self._emit(
                                bx + bw / 2 + rng.uniform(-4, 4),
                                by + 3,
                                rng.uniform(-6, 6) + self._speed,
                                rng.uniform(-20, -6),
                                rng.uniform(0.2, 0.5),
                                _FIRE,
                            )
                elif bx < w:
                    e["fire"] -= dt
                    if e["fire"] <= 0:
                        self._enemy_fire(e, bx, by, bw)
            else:
                if e["falling"]:
                    e["vy"] += 50 * dt
                    e["x"] += e["vx"] * dt
                    e["y"] += e["vy"] * dt
                    self._emit(e["x"] + bw / 2, e["y"] + 2, self._speed, -5.0, 1.6, _SMOKE, 2)
                    self._emit(e["x"] + bw / 2, e["y"] + 2, self._speed, -10.0, 0.3, _FIRE)
                    ix = int(e["x"] + bw / 2)
                    if 0 <= ix < w and e["y"] + bh >= near_screen[ix]:
                        self._explode(e["x"] + bw / 2, e["y"] + bh - 2, big=True)
                        continue
                    if ix < -30:
                        continue
                else:
                    e["x"] += e["vx"] * dt
                    if e["kind"] == "eheli":
                        e["phase"] += dt
                        e["y"] += math.sin(e["phase"] * 1.7) * 8 * dt
                        e["fire"] -= dt
                        if e["fire"] <= 0 and e["x"] < w - 20:
                            self._enemy_fire(e, bx, by, bw)
                    else:
                        # Jet afterburner
                        self._emit(
                            np.full(2, e["x"] + bw),
                            np.full(2, e["y"] + 3) + rng.uniform(-0.6, 0.6, 2),
                            rng.uniform(40, 90, 2),
                            rng.uniform(-4, 4, 2),
                            rng.uniform(0.1, 0.25, 2),
                            _FIRE,
                        )
                    if e["hp"] <= 0 and not e["falling"]:
                        continue
                    if e["x"] < -40:
                        continue
            keep_e.append(e)
        self._enemies = keep_e

        # Enemy shots (always miss; flak detonates near the helicopter)
        keep_s = []
        for s in self._eshots:
            s["x"] += s["vx"] * dt
            s["y"] += s["vy"] * dt
            s["fuse"] -= dt
            if s["fuse"] <= 0:
                if s["flak"]:
                    self._explode(s["x"], s["y"], big=False)
                    self._shake = min(3.0, self._shake + 0.4)
                continue
            if not (0 <= s["x"] < w and -5 <= s["y"] < h):
                continue
            keep_s.append(s)
        self._eshots = keep_s

        # Rings / flash / shake
        for r in self._rings:
            r[0] -= self._speed * dt
            r[2] += dt
        self._rings = [r for r in self._rings if r[2] < 0.35]
        self._flash *= math.exp(-dt * 9)
        self._shake *= math.exp(-dt * 7)

        self._update_particles(dt)

    def _kill(self, e: dict) -> None:
        bx, by, bw, bh = self._enemy_box(e)
        cx, cy = bx + bw / 2, by + bh / 2
        if "wx" in e:
            self._explode(cx, cy, big=True)
        elif e["kind"] == "eheli":
            e["falling"] = True
            e["hp"] = 0
            e["vx"] = -20.0
            self._explode(cx, cy, big=False)
        else:
            self._explode(cx, cy, big=True)

    def _enemy_fire(self, e: dict, bx: float, by: float, bw: float) -> None:
        rng = self._rng
        hx = self._hx + 24
        hy = self._hy
        if e["kind"] == "aa":
            sx, sy = bx + 1, by
            tx = hx + rng.uniform(-30, 30)
            ty = hy + rng.choice([-1, 1]) * rng.uniform(10, 18)
            dist = math.hypot(tx - sx, ty - sy)
            speed = 260.0
            self._eshots.append(
                {
                    "x": sx,
                    "y": sy,
                    "vx": (tx - sx) / dist * speed,
                    "vy": (ty - sy) / dist * speed,
                    "fuse": dist / speed,
                    "flak": True,
                    "col": (255, 200, 90),
                }
            )
            self._burst(sx, sy, 4, _SPARK, 40, 0.1)
            e["fire"] = rng.uniform(0.35, 0.9)
        else:
            if e["kind"] == "tank":
                sx, sy = bx, by + 1
            else:
                sx, sy = bx, by + 4
            tx = hx + rng.uniform(-40, 40)
            ty = hy + rng.choice([-1, 1]) * rng.uniform(9, 16)
            dist = max(1.0, math.hypot(tx - sx, ty - sy))
            speed = 300.0
            self._eshots.append(
                {
                    "x": sx,
                    "y": sy,
                    "vx": (tx - sx) / dist * speed,
                    "vy": (ty - sy) / dist * speed,
                    "fuse": 3.0,
                    "flak": False,
                    "col": (255, 70, 50),
                }
            )
            self._burst(sx, sy, 6, _FIRE, 30, 0.15)
            e["fire"] = rng.uniform(1.2, 2.6) if e["kind"] == "tank" else rng.uniform(0.5, 1.2)

    # ---------------------------------------------------------------- render

    def _draw_terrain(self, frame: np.ndarray) -> None:
        w, L = self._w, self._L
        for mult, tex, mask in self._layers:
            s0 = int(self._scroll * mult) % L
            np.copyto(frame, tex[:, s0 : s0 + w], where=mask[:, s0 : s0 + w, None])

    def _draw_heli(self, frame: np.ndarray, t: float) -> None:
        w, h = self._w, self._h
        hx = int(round(self._hx))
        top = int(round(self._hy - 7))
        pitch = self._pitch
        shear = {-1: -0.06, 0: 0.0, 1: 0.07}[pitch]
        sprite_w = len(_HELI_ART[0])

        # Ground shadow
        gx = hx + 24
        gy = int(self._near_at(self._scroll + gx))
        alt = max(0.0, gy - (top + 13))
        sw = int(max(6, 26 - alt * 0.6))
        x0, x1 = max(0, gx - sw // 2), min(w, gx + sw // 2)
        if x1 > x0 and 0 <= gy < h:
            frame[gy : min(h, gy + 2), x0:x1] *= 0.55

        blit_sprite(frame, self._heli[pitch], hx, top)

        def sh(x: float) -> int:
            return int(round((x - sprite_w / 2) * shear))

        # Main rotor: translucent disc + bright foreshortened blades
        mx = hx + _HELI_MAST[0] + 1
        my = top - 1 + sh(_HELI_MAST[0])
        span = 30
        for dx in range(-span, span + 1):
            px = mx + dx
            py = my + int(round(dx * shear))
            if 0 <= px < w and 0 <= py < h:
                frame[py, px] = frame[py, px] * 0.6 + np.array([150, 156, 170]) * 0.4
        theta = t * 31.0
        blade = np.array([215, 220, 232], dtype=np.float32)
        for k in range(4):
            ext = math.cos(theta + k * math.pi / 2)
            if ext <= 0:
                continue
            ln = int(span * ext)
            sgn = 1 if k % 2 == 0 else -1
            for dx in range(0, ln + 1):
                px = mx + sgn * dx
                py = my + int(round(sgn * dx * shear))
                if 0 <= px < w and 0 <= py < h:
                    frame[py, px] = blade

        # Tail rotor
        tx = hx + _HELI_TAIL_ROTOR[0]
        ty = top + _HELI_TAIL_ROTOR[1] + sh(_HELI_TAIL_ROTOR[0])
        a = t * 47.0
        trc = np.array([170, 175, 190], dtype=np.float32)
        for r in range(-3, 4):
            px = tx + int(round(math.cos(a) * r))
            py = ty + int(round(math.sin(a) * r))
            if 0 <= px < w and 0 <= py < h:
                frame[py, px] = frame[py, px] * 0.4 + trc * 0.6

        # Nav lights
        if int(t * 2.5) % 2 == 0:
            px, py = hx + 3, top + 7 + sh(3)
            if 0 <= px < w and 0 <= py < h:
                frame[py, px] = (255, 40, 40)
        if int(t * 2.5 + 0.5) % 2 == 0:
            px, py = hx + 30, top + 13 + sh(30)
            if 0 <= px < w and 0 <= py < h:
                frame[py, px] = (255, 255, 255)

    def _draw_enemies(self, frame: np.ndarray, ground: bool) -> None:
        white = np.array([3.0, 3.0, 3.0], dtype=np.float32)
        char = np.array([0.35, 0.3, 0.28], dtype=np.float32)
        for e in self._enemies:
            if ("wx" in e) != ground:
                continue
            bx, by, bw, bh = self._enemy_box(e)
            spr = {"tank": self._tank, "aa": self._aa, "jet": self._jet, "eheli": self._eheli}[
                e["kind"]
            ]
            tint = None
            if e["hit"] > 0:
                tint = white
            elif e["hp"] <= 0:
                tint = char
            blit_sprite(frame, spr, int(bx), int(by), tint)
            if e["kind"] == "eheli" and not e.get("falling"):
                y = int(by) - 1
                if 0 <= y < self._h:
                    x0, x1 = max(0, int(bx) - 2), min(self._w, int(bx) + 16)
                    if x1 > x0:
                        frame[y, x0:x1] = frame[y, x0:x1] * 0.5 + 70
        np.clip(frame, 0, 255, out=frame)

    def _draw_projectiles(self, frame: np.ndarray) -> None:
        w, h = self._w, self._h
        tracer = np.array([255, 230, 120], dtype=np.float32)
        head = np.array([255, 255, 230], dtype=np.float32)
        for b in self._bullets:
            sp = math.hypot(b[2], b[3])
            ux, uy = b[2] / sp, b[3] / sp
            for i in range(5):
                px = int(b[0] - ux * i)
                py = int(b[1] - uy * i)
                if 0 <= px < w and 0 <= py < h:
                    frame[py, px] = head if i == 0 else tracer * (1 - i * 0.18)
        for s in self._eshots:
            sp = math.hypot(s["vx"], s["vy"])
            ux, uy = s["vx"] / sp, s["vy"] / sp
            c = np.array(s["col"], dtype=np.float32)
            for i in range(4):
                px = int(s["x"] - ux * i)
                py = int(s["y"] - uy * i)
                if 0 <= px < w and 0 <= py < h:
                    frame[py, px] = c * (1 - i * 0.22)
        body = np.array([200, 200, 210], dtype=np.float32)
        for m in self._missiles:
            sp = max(1.0, math.hypot(m["vx"], m["vy"]))
            ux, uy = m["vx"] / sp, m["vy"] / sp
            for i in range(4):
                px = int(m["x"] + ux * (2 - i))
                py = int(m["y"] + uy * (2 - i))
                if 0 <= px < w and 0 <= py < h:
                    frame[py, px] = body if i < 3 else (255, 240, 180)

    def _draw_rings(self, frame: np.ndarray) -> None:
        w, h = self._w, self._h
        for cx, cy, age in self._rings:
            r = 3 + age * 90
            fade = max(0.0, 1 - age / 0.35)
            n = max(16, int(r * 4))
            ang = np.linspace(0, math.tau, n, endpoint=False)
            xs = (cx + np.cos(ang) * r).astype(np.int32)
            ys = (cy + np.sin(ang) * r * 0.55).astype(np.int32)
            m = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
            frame[ys[m], xs[m]] += np.array([255, 200, 140], dtype=np.float32) * fade * 0.7

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
            self._sky = None
        if self._last_t is None or t < self._last_t:
            dt = 1 / 30
        else:
            dt = min(0.1, t - self._last_t)
        self._last_t = t
        if dt > 0:
            self._step(dt)

        self._build_sky(palette)
        frame = self._sky.copy()

        # Twinkling stars in the upper sky
        for sx, sy, ph in self._stars:
            b = 0.5 + 0.5 * math.sin(t * 2.3 + ph)
            frame[sy, sx] = np.maximum(frame[sy, sx], 40 + 140 * b * (1 - sy / (h * 0.3)))

        self._draw_terrain(frame)
        self._draw_enemies(frame, ground=True)
        self._draw_particles(frame, additive=False)
        self._draw_enemies(frame, ground=False)
        self._draw_heli(frame, t)
        self._draw_projectiles(frame)
        self._draw_particles(frame, additive=True)
        self._draw_rings(frame)

        if self._flash > 0.02 and self.flash_enabled:
            frame += np.array([255, 190, 120], dtype=np.float32) * (self._flash * 0.3)

        if self._shake > 0.3 and self.shake_enabled:
            amp = int(round(self._shake))
            dx = int(self._rng.randint(-amp, amp + 1))
            dy = int(self._rng.randint(-amp, amp + 1)) // 2
            if dx:
                frame = np.roll(frame, dx, axis=1)
            if dy:
                shifted = np.empty_like(frame)
                if dy > 0:
                    shifted[dy:] = frame[:-dy]
                    shifted[:dy] = frame[:1]
                else:
                    shifted[:dy] = frame[-dy:]
                    shifted[dy:] = frame[-1:]
                frame = shifted

        return np.clip(frame, 0, 255).astype(np.uint8)


airwolf = _AirwolfEffect()
