from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import blit_sprite, compile_sprite, draw_line, periodic_noise, ramp_lut

# ---------------------------------------------------------------------------
# Sprites (char grids; "." is transparent). Everything flies to the right.
# ---------------------------------------------------------------------------

_SLEIGH_ART = [
    "...........WRRR.............",
    "....gg.......RRRR...........",
    "...gppg......RRRRR..........",
    "G.bBBBBb....WWWWWWW.........",
    "GrBBBBBBb....SSSeS..........",
    "GrBBBBBBBb..RWWWWWW......GG.",
    "GrBBBBBBBb.RRRWWWWRRRK..G..G",
    "GGGGGGGGGGGGGGGGGGGGGGGGG..G",
    "GrrRRRRRRRRRRRRRRRRRRRRRRRG.",
    ".GrRRRRRRRRRRRRRRRRRRRRRRG..",
    "..GGGGGGGGGGGGGGGGGGGGGGG...",
    ".....K..........K.........G.",
    "...GGGGGGGGGGGGGGGGGGGGGGG..",
]
_SLEIGH_COLORS = {
    "R": (205, 30, 38),
    "r": (130, 16, 22),
    "G": (240, 192, 64),
    "W": (242, 242, 248),
    "S": (240, 190, 160),
    "e": (30, 20, 20),
    "B": (140, 92, 48),
    "b": (96, 60, 32),
    "K": (34, 26, 26),
    "g": (40, 170, 80),
    "p": (70, 110, 230),
}
_SLEIGH_SACK = (6, 12)
_SLEIGH_HAND = (22, 6)
_SLEIGH_W = 28
_SLEIGH_H = 13

_DEER_BODY = [
    "..........A..A.",
    "...........AA..",
    "..........DDD..",
    "..........DDeDN",
    "WDDDDDDDhDDD...",
    ".DLLLLLLGLDD...",
]
_DEER_LEGS = [
    [
        ".d........d....",
        "d..........d...",
        "d...........d..",
    ],
    [
        "..d.d...d.d....",
        "...dd....dd....",
        "...............",
    ],
]
_DEER_COLORS = {
    "A": (205, 175, 125),
    "D": (142, 92, 52),
    "d": (92, 58, 32),
    "L": (196, 158, 108),
    "e": (20, 16, 16),
    "N": (44, 28, 22),
    "W": (240, 240, 245),
    "h": (190, 30, 34),
    "G": (255, 210, 70),
}
_DEER_HARNESS = (8, 4)
_DEER_NOSE = (14, 3)
_DEER_SPACING = 16
_N_DEER = 5

_GIFT_COLORS = [
    ((220, 40, 50), (250, 205, 70)),
    ((40, 170, 80), (230, 40, 50)),
    ((60, 110, 230), (250, 205, 70)),
    ((245, 195, 45), (220, 40, 50)),
    ((180, 70, 200), (240, 240, 245)),
]

_LIGHT_COLORS = np.array(
    [[255, 40, 40], [40, 255, 90], [70, 130, 255], [255, 200, 40], [255, 90, 220]],
    dtype=np.float32,
)

# Particle kinds
_SPARKLE, _SMOKE, _PUFF = 0, 1, 2
_ADDITIVE = np.array([True, False, False])
_GRAVITY = np.array([10.0, -7.0, 40.0], dtype=np.float32)
_DRAG = np.array([1.6, 1.0, 2.5], dtype=np.float32)
_SPARKLE_RAMP = np.array(
    [[0, 0, 0], [120, 70, 10], [255, 170, 40], [255, 225, 120], [255, 255, 235]],
    dtype=np.float32,
)


def _glow_kernel(radius: int, color: tuple[float, float, float], falloff: float) -> np.ndarray:
    r = np.arange(-radius, radius + 1, dtype=np.float32)
    d = np.sqrt(r[:, None] ** 2 + r[None, :] ** 2)
    k = np.exp(-d / falloff) * (d <= radius)
    return (k[..., None] * np.array(color, dtype=np.float32)).astype(np.float32)


def _add_kernel(frame: np.ndarray, kernel: np.ndarray, cx: int, cy: int, scale: float) -> None:
    h, w = frame.shape[:2]
    r = kernel.shape[0] // 2
    x0, y0 = cx - r, cy - r
    x1, y1 = x0 + kernel.shape[1], y0 + kernel.shape[0]
    fx0, fy0 = max(0, x0), max(0, y0)
    fx1, fy1 = min(w, x1), min(h, y1)
    if fx1 <= fx0 or fy1 <= fy0:
        return
    frame[fy0:fy1, fx0:fx1] += kernel[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0] * scale


class _SantaEffect(Effect):
    name = "santa"
    default_palette = "ocean"
    tags = ("festive", "calm", "nostalgic")

    _SPEED = 45.0
    _GROUND = 57
    _GIFT_GRAVITY = 70.0
    _MAX_PARTICLES = 700
    _N_FLAKES = 170

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._sky_key: tuple | None = None
        self._sky: np.ndarray | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._L = L = w * 4
        rng = np.random.RandomState(1225)
        xs = np.arange(L, dtype=np.float32)

        # Far mountains with jagged peaks
        far = h * 0.72 + periodic_noise(rng, L, [(5, 2.0), (17, 1.0)])
        for _ in range(22):
            c = rng.uniform(0, L)
            top = rng.uniform(h * 0.38, h * 0.6)
            d = np.abs((xs - c + L / 2) % L - L / 2)
            far = np.minimum(far, top + d * rng.uniform(0.35, 0.8))
        self._far = far.astype(np.float32)

        # Mid pine forest
        mid = h * 0.8 + periodic_noise(rng, L, [(7, 1.0), (19, 0.6)])
        for c in rng.uniform(0, L, 260):
            th = rng.uniform(5, 13)
            # A pine only reaches th / 2.3 px either side, so update just that window
            span = int(th / 2.3) + 2
            idx = np.arange(int(c) - span, int(c) + span + 1)
            d = np.abs(idx - c)
            idx %= L
            mid[idx] = np.minimum(mid[idx], h * 0.8 - th + d * 2.3)
        self._mid = mid.astype(np.float32)

        self._build_village(rng)
        self._bake_layers()

        self._stars = (
            rng.randint(0, w, 90),
            rng.randint(0, int(h * 0.62), 90),
            rng.uniform(0, math.tau, 90),
            rng.uniform(0.4, 1.0, 90),
        )

        self._sleigh = compile_sprite(_SLEIGH_ART, _SLEIGH_COLORS)
        self._deer = []
        rudolph_colors = dict(_DEER_COLORS, N=(255, 40, 40))
        for colors in (_DEER_COLORS, rudolph_colors):
            self._deer.append([compile_sprite(_DEER_BODY + legs, colors) for legs in _DEER_LEGS])
        self._nose_glow = _glow_kernel(6, (255, 50, 40), 2.2)
        self._lamp_glow = _glow_kernel(9, (255, 190, 110), 3.0)
        self._window_glow = _glow_kernel(7, (255, 190, 90), 2.5)

        # Falling snow, two depths
        n = self._N_FLAKES
        self._fx = rng.uniform(0, w, n).astype(np.float32)
        self._fy = rng.uniform(0, h, n).astype(np.float32)
        self._fnear = rng.random(n) < 0.35
        self._fvy = np.where(self._fnear, rng.uniform(10, 16, n), rng.uniform(4, 8, n)).astype(
            np.float32
        )
        self._fph = rng.uniform(0, math.tau, n).astype(np.float32)

        # State
        self._rng = np.random.RandomState(31)
        self._time = 0.0
        self._scroll = 0.0
        self._sx = 0.0
        self._sy = 0.0
        self._svx = 0.0
        self._gifts: list[dict] = []
        self._floaters: list[list[float]] = []
        self._last_drop = -1.0
        self._shoot: list[float] | None = None
        self._shoot_timer = 4.0

        m = self._MAX_PARTICLES
        self._p_x = np.zeros(m, dtype=np.float32)
        self._p_y = np.zeros(m, dtype=np.float32)
        self._p_vx = np.zeros(m, dtype=np.float32)
        self._p_vy = np.zeros(m, dtype=np.float32)
        self._p_life = np.zeros(m, dtype=np.float32)
        self._p_max = np.ones(m, dtype=np.float32)
        self._p_kind = np.zeros(m, dtype=np.int32)
        self._p_cursor = 0

    def _build_village(self, rng: np.random.RandomState) -> None:
        h, L = self._h, self._L
        gy = self._GROUND
        tex = np.zeros((h, L, 3), dtype=np.float32)
        mask = np.zeros((h, L), dtype=bool)

        def put(x: int, y: int, col) -> None:
            if 0 <= y < h:
                tex[y, x % L] = col
                mask[y, x % L] = True

        def rect(x0: int, y0: int, x1: int, y1: int, col) -> None:
            cols = np.arange(x0, x1) % L
            y0, y1 = max(0, y0), min(h, y1)
            if y1 > y0 and len(cols):
                tex[y0:y1, cols] = col
                mask[y0:y1, cols] = True

        snow = (222, 232, 248)
        self._houses: list[dict] = []
        self._lamps: list[tuple[int, int]] = []
        lights: list[tuple[int, int, int]] = []  # x, y, kind (0 string, 1 star)

        walls = [(150, 58, 42), (205, 190, 150), (90, 110, 150), (120, 80, 50), (70, 112, 82)]
        roofs = [(110, 30, 30), (80, 52, 38), (62, 68, 84), (40, 60, 52)]

        def tree(x: int) -> int:
            th = int(rng.randint(9, 18))
            top = gy - th
            decorated = rng.random() < 0.55
            for r in range(th - 2):
                y = top + r
                half = int(round(0.6 + r * 0.33 + (r % 4) * 0.45))
                for dx in range(-half, half + 1):
                    shade = 0.8 + 0.2 * rng.random()
                    put(x + dx, y, (24 * shade, 88 * shade, 52 * shade))
                if rng.random() < 0.8:
                    put(x - half, y, snow)
                if r % 4 == 0:
                    for dx in range(-half, half + 1):
                        if rng.random() < 0.5:
                            put(x + dx, y, snow)
                if decorated and r > 1 and rng.random() < 0.6:
                    lights.append((x + int(rng.randint(-half, half + 1)), y, 0))
            rect(x, gy - 2, x + 1, gy, (80, 50, 30))
            if decorated:
                lights.append((x, top - 1, 1))
            return int(0.6 + (th - 3) * 0.33 + 1.35) + 1

        def lamp(x: int) -> None:
            rect(x, gy - 13, x + 1, gy, (46, 46, 58))
            rect(x - 1, gy - 15, x + 2, gy - 13, (255, 222, 150))
            put(x - 1, gy - 16, snow)
            put(x, gy - 16, snow)
            put(x + 1, gy - 16, snow)
            self._lamps.append((x, gy - 14))

        def fence(x: int, n: int) -> None:
            for i in range(n):
                px = x + i
                if i % 3 == 0:
                    rect(px, gy - 5, px + 1, gy, (190, 196, 214))
                    put(px, gy - 6, snow)
                else:
                    put(px, gy - 3, (170, 176, 196))
                    put(px, gy - 4, snow)

        x = 12
        while x < L - 70:
            wdt = int(rng.randint(22, 45))
            x0 = x
            wall_h = int(rng.randint(9, 16))
            wall_top = gy - wall_h
            wc = walls[rng.randint(len(walls))]
            style = rng.randint(3)
            block = np.empty((wall_h, wdt, 3), dtype=np.float32)
            block[:] = wc
            if style == 0:
                block[2::3] *= 0.8
            elif style == 1:
                block[:, ::5] *= 0.78
            block[:, -1] *= 0.72
            cols = np.arange(x0, x0 + wdt) % L
            tex[wall_top:gy, cols] = block
            mask[wall_top:gy, cols] = True

            # Gable roof with snow
            rx0, rx1 = x0 - 2, x0 + wdt + 1
            half = (rx1 - rx0) / 2.0
            cxr = (rx0 + rx1) / 2.0
            rh = min(11, max(5, int(half * 0.55)))
            rc = np.array(roofs[rng.randint(len(roofs))], dtype=np.float32)
            roof_y = {}
            for rx in range(rx0, rx1 + 1):
                ry = int(round(wall_top - rh * (1 - abs(rx - cxr) / half)))
                roof_y[rx] = ry
                if wall_top > ry and 0 <= ry:
                    k = 1.0 - 0.35 * np.arange(wall_top - ry) / max(1, wall_top - ry)
                    tex[ry:wall_top, rx % L] = rc * k[:, None]
                    mask[ry:wall_top, rx % L] = True
                put(rx, ry, snow)
                if ry + 1 < wall_top - 1:
                    put(rx, ry + 1, (196, 208, 230))
                put(rx, wall_top - 1, rc * 0.55)
            has_lights = rng.random() < 0.65
            if has_lights:
                for lx in range(rx0, rx1 + 1, 2):
                    lights.append((lx, wall_top, 0))
            else:
                for lx in range(rx0, rx1 + 1):
                    if rng.random() < 0.3:
                        put(lx, wall_top, (180, 215, 245))

            # Chimney
            cw = int(rng.randint(3, 5))
            cx0 = int(rng.randint(x0 + 2, x0 + wdt - cw - 1))
            ryc = min(roof_y[cx0], roof_y[cx0 + cw - 1])
            ctop = ryc - int(rng.randint(3, 6))
            for cx in range(cx0, cx0 + cw):
                for y in range(ctop, roof_y[cx] + 1):
                    c = (124, 52, 40) if (y - ctop) % 3 != 2 else (96, 40, 32)
                    put(cx, y, c)
            for cx in range(cx0 - 1, cx0 + cw + 1):
                put(cx, ctop - 1, snow)

            # Door
            dh = min(6, wall_h - 3)
            dx0 = int(rng.randint(x0 + 2, x0 + wdt - 5))
            rect(dx0, gy - dh, dx0 + 3, gy, (92, 50, 30))
            put(dx0 + 2, gy - dh // 2, (240, 192, 64))
            if wall_h >= 12:
                put(dx0 + 1, gy - dh - 2, (30, 120, 50))
                put(dx0, gy - dh - 1, (30, 120, 50))
                put(dx0 + 2, gy - dh - 1, (30, 120, 50))
                put(dx0 + 1, gy - dh - 1, (220, 30, 40))

            # Windows
            windows = []
            rows = [wall_top + 2] if wall_h < 13 else [wall_top + 2, wall_top + 7]
            ww = int(rng.randint(3, 5))
            for wy in rows:
                wx = x0 + 2
                while wx + ww <= x0 + wdt - 2:
                    if wy + 3 > gy - dh - 1 and dx0 - ww - 1 < wx < dx0 + 4:
                        wx += ww + 2
                        continue
                    rect(wx, wy, wx + ww, wy + 3, (22, 28, 52))
                    rect(wx, wy + 3, wx + ww, wy + 4, snow)
                    windows.append(
                        [
                            wx,
                            wy,
                            ww,
                            rng.random() < 0.55,
                            rng.uniform(0, math.tau) if rng.random() < 0.25 else -1.0,
                        ]
                    )
                    wx += ww + 3

            self._houses.append(
                {
                    "x0": x0,
                    "w": wdt,
                    "chimney_x": cx0 + cw / 2.0,
                    "chimney_y": float(ctop - 1),
                    "windows": windows,
                    "served": False,
                    "assigned": False,
                    "served_at": -99.0,
                }
            )
            x = x0 + wdt + 3

            # Gap fillers
            gap_items = rng.randint(1, 4)
            for _ in range(gap_items):
                kind = rng.random()
                if kind < 0.5:
                    x += 4
                    x += tree(x) + 1
                elif kind < 0.75:
                    x += 3
                    lamp(x)
                    x += 4
                else:
                    n = int(rng.randint(8, 16))
                    fence(x, n)
                    x += n + 2
            x += int(rng.randint(2, 10))

        # Snowy ground: bright crust fading to blue shadow
        k = np.clip(np.arange(h - gy, dtype=np.float32) / (h - gy), 0, 1)[:, None]
        rows = (
            np.array([214, 224, 246], np.float32) * (1 - k)
            + np.array([140, 152, 196], np.float32) * k
        )
        rows[0] = (240, 245, 255)
        tex[gy:] = rows[:, None, :]
        mask[gy:] = True

        self._near_tex = tex
        self._near_mask = mask
        lx = np.array([p[0] % L for p in lights], dtype=np.int32)
        self._lights_x = lx
        self._lights_y = np.array([p[1] for p in lights], dtype=np.int32)
        self._lights_kind = np.array([p[2] for p in lights], dtype=np.int32)
        self._lights_ph = rng.uniform(0, math.tau, len(lights)).astype(np.float32)
        self._lights_ci = rng.randint(0, len(_LIGHT_COLORS), len(lights))

    def _bake_layers(self) -> None:
        h, w = self._h, self._w
        ys = np.arange(h, dtype=np.float32)[:, None]

        def pad(a: np.ndarray) -> np.ndarray:
            return np.ascontiguousarray(np.concatenate([a, a[:, :w]], axis=1))

        # Far mountains: moonlit slate with snow caps on the higher peaks
        hf = self._far[None, :]
        depth = ys - hf
        m = depth >= 0
        base = np.array([46, 56, 92], dtype=np.float32)
        tex = base * (1 - 0.35 * np.clip(depth / 16, 0, 1))[..., None]
        cap = np.clip((h * 0.6 - hf) / (h * 0.2), 0, 1) * 5
        snowy = m & (depth < cap)
        tex[snowy] = np.array([150, 162, 200], dtype=np.float32) * 0.9
        tex[m & (depth < 1)] = (176, 188, 222)
        far = (0.1, pad(tex.astype(np.float32)), pad(m))

        # Mid forest
        hm = self._mid[None, :]
        depth = ys - hm
        m = depth >= 0
        tex = (
            np.array([16, 40, 48], dtype=np.float32)
            * (1 - 0.4 * np.clip(depth / 10, 0, 1))[..., None]
        )
        tex[m & (depth < 1)] = (120, 140, 170)
        mid = (0.32, pad(tex.astype(np.float32)), pad(m))

        near = (1.0, pad(self._near_tex), pad(self._near_mask))
        del self._near_tex, self._near_mask
        self._layers = [far, mid, near]

    def _build_sky(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent)
        if key == self._sky_key and self._sky is not None:
            return
        self._sky_key = key
        w, h = self._w, self._h

        def mix(base, col) -> np.ndarray:
            return np.array(base, dtype=np.float32) * 0.8 + np.array(col, dtype=np.float32) * 0.2

        top = mix((3, 5, 18), palette.dim)
        midc = mix((12, 20, 52), palette.primary) * 0.9
        hor = mix((44, 50, 96), palette.secondary)
        rows = np.zeros((h, 3), dtype=np.float32)
        for y in range(h):
            f = y / (h * 0.75)
            if f < 0.55:
                k = f / 0.55
                rows[y] = top * (1 - k) + midc * k
            else:
                k = min(1.0, (f - 0.55) / 0.45)
                rows[y] = midc * (1 - k) + hor * k
        sky = np.repeat(rows[:, None, :], w, axis=1)

        yy = np.arange(h, dtype=np.float32)[:, None]
        xx = np.arange(w, dtype=np.float32)[None, :]

        # Moon with halo and craters
        mx, my, mr = w * 0.8, h * 0.28, 8.5
        d = np.sqrt((xx - mx) ** 2 + (yy - my) ** 2)
        halo = np.exp(-np.maximum(d - mr, 0) / 9.0)[..., None]
        sky = sky + halo * np.array([60, 70, 110], dtype=np.float32) * 0.6
        moon = np.array([238, 236, 214], dtype=np.float32)
        disc = d <= mr
        shade = (1 - 0.18 * np.clip((xx - mx + mr) / (2 * mr), 0, 1))[..., None]
        sky = np.where(disc[..., None], moon * shade, sky)
        for cx, cy, cr in ((-2.5, -2.0, 2.0), (2.5, 1.5, 1.6), (-1.0, 3.5, 1.2), (3.0, -3.0, 1.0)):
            dc = np.sqrt((xx - mx - cx) ** 2 + (yy - my - cy) ** 2)
            crater = disc & (dc <= cr)
            sky = np.where(crater[..., None], moon * 0.82, sky)
        self._sky = np.clip(sky, 0, 255).astype(np.float32)

        # Aurora ribbon (animated brightness)
        yc = h * 0.22 + 5 * np.sin(xx / 70.0) + 3 * np.sin(xx / 23.0 + 1.0)
        inten = np.exp(-(((yy - yc) / 4.0) ** 2)) * (0.45 + 0.55 * np.sin(xx / 41.0) ** 2)
        upper = np.exp(-(((yy - yc + 5) / 3.0) ** 2)) * 0.5
        ac = mix((40, 210, 130), palette.accent)
        aurora = (
            inten[..., None] * ac * 0.32
            + upper[..., None]
            * np.array([120, 60, 170], dtype=np.float32)
            * 0.18
            * (0.45 + 0.55 * np.sin(xx / 41.0) ** 2)[..., None]
        )
        aurora[:, int(mx - 14) : int(mx + 14)] *= 0.3
        self._aurora = aurora.astype(np.float32)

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

    def _burst(self, x, y, n, kind, speed, life, vy_bias=0.0) -> None:
        rng = self._rng
        ang = rng.uniform(0, math.tau, n)
        sp = rng.uniform(speed * 0.2, speed, n)
        self._emit(
            x + rng.uniform(-1, 1, n),
            y + rng.uniform(-1, 1, n),
            np.cos(ang) * sp,
            np.sin(ang) * sp * 0.7 + vy_bias,
            rng.uniform(life * 0.5, life, n),
            kind,
        )

    def _update_particles(self, dt: float) -> None:
        alive = self._p_life > 0
        if not alive.any():
            return
        k = self._p_kind[alive]
        drag = 1.0 - np.minimum(1.0, _DRAG[k] * dt)
        self._p_vx[alive] *= drag
        self._p_vy[alive] = self._p_vy[alive] * drag + _GRAVITY[k] * dt
        self._p_x[alive] += (self._p_vx[alive] - self._SPEED) * dt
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
        x, y, a, idx = x[m], y[m], a[m], idx[m]
        if additive:
            tw = 0.6 + 0.4 * np.sin(self._time * 18 + idx * 1.7)
            col = ramp_lut(_SPARKLE_RAMP, a * tw)
            np.add.at(frame, (y, x), col)
        else:
            kind = self._p_kind[idx]
            col = np.where(
                (kind == _SMOKE)[:, None],
                np.array([92, 100, 124], dtype=np.float32),
                np.array([235, 240, 255], dtype=np.float32),
            )
            al = (np.where(kind == _SMOKE, 0.45, 0.8) * a)[:, None]
            frame[y, x] = frame[y, x] * (1 - al) + col * al

    # ------------------------------------------------------------------ step

    def _sleigh_pos(self, t: float) -> tuple[float, float]:
        w = self._w
        x = w * 0.24 + w * 0.12 * math.sin(t * 0.11) + 30 * math.sin(t * 0.37 + 1.0)
        y = 9 + 5 * math.sin(t * 0.7) + 3 * math.sin(t * 1.6 + 1.0)
        return x, y

    def _house_sx(self, x: float) -> float:
        return ((x - self._scroll + 120) % self._L) - 120

    def _step(self, dt: float) -> None:
        rng = self._rng
        w, h = self._w, self._h
        self._time += dt
        t = self._time
        self._scroll += self._SPEED * dt

        px, _ = self._sleigh_pos(t - dt)
        self._sx, self._sy = self._sleigh_pos(t)
        self._svx = (self._sx - px) / dt

        sack_x = self._sx + _SLEIGH_SACK[0]
        sack_y = self._sy + _SLEIGH_SACK[1]
        g = self._GIFT_GRAVITY

        # Houses: gift aiming, chimney smoke, reset after they scroll away
        for house in self._houses:
            hx = self._house_sx(house["x0"])
            if hx + house["w"] < -5:
                house["served"] = False
                house["assigned"] = False
                continue
            if hx > w + 60:
                continue
            cx = self._house_sx(house["chimney_x"])
            cy = house["chimney_y"]
            if 0 <= cx < w and rng.random() < 2.5 * dt:
                self._emit(cx, cy - 1, rng.uniform(-3, 3), -4.0, rng.uniform(1.8, 3.0), _SMOKE)
            if house["assigned"] or t - self._last_drop < 0.3:
                continue
            fall = math.sqrt(2 * max(1.0, cy - sack_y) / g)
            err = cx - sack_x - (self._SPEED + self._svx) * fall
            if -30 < err <= 0:
                house["assigned"] = True
                self._last_drop = t
                c = rng.randint(len(_GIFT_COLORS))
                self._gifts.append(
                    {
                        "x": sack_x,
                        "y": sack_y,
                        "vx": (cx - sack_x) / fall - self._SPEED,
                        "vy": 0.0,
                        "house": house,
                        "c": c,
                        "ground": -1.0,
                    }
                )
                self._burst(sack_x, sack_y, 6, _SPARKLE, 25, 0.6)

        # Gifts
        keep = []
        for gift in self._gifts:
            if gift["ground"] >= 0:
                gift["ground"] += dt
                gift["x"] -= self._SPEED * dt
                if gift["ground"] > 3.0:
                    self._burst(gift["x"], gift["y"], 8, _PUFF, 20, 0.6, vy_bias=-10)
                    continue
                keep.append(gift)
                continue
            gift["vy"] += g * dt
            gift["x"] += gift["vx"] * dt
            gift["y"] += gift["vy"] * dt
            if rng.random() < 0.5:
                self._emit(gift["x"], gift["y"] - 2, 0.0, -3.0, 0.5, _SPARKLE)
            house = gift["house"]
            cx = self._house_sx(house["chimney_x"])
            cy = house["chimney_y"]
            if gift["y"] >= cy and abs(gift["x"] - cx) <= 2.5 and not house["served"]:
                house["served"] = True
                house["served_at"] = t
                self._burst(cx, cy - 1, 26, _SPARKLE, 40, 1.0, vy_bias=-12)
                self._burst(cx, cy - 2, 8, _SMOKE, 10, 1.6, vy_bias=-10)
                self._floaters.append([cx, cy - 4, 0.0])
                continue
            if gift["y"] >= self._GROUND - 2:
                gift["y"] = self._GROUND - 2
                gift["ground"] = 0.0
                self._burst(gift["x"], gift["y"], 10, _PUFF, 30, 0.6, vy_bias=-20)
            if gift["x"] < -10 or gift["x"] > w + 10:
                continue
            keep.append(gift)
        self._gifts = keep

        for f in self._floaters:
            f[0] -= self._SPEED * dt
            f[1] -= 9 * dt
            f[2] += dt
        self._floaters = [f for f in self._floaters if f[2] < 1.4]

        # Magic trail from the runners and hooves
        n = 3
        self._emit(
            self._sx + rng.uniform(3, 26, n),
            np.full(n, self._sy + 12.5),
            rng.uniform(-6, 6, n),
            rng.uniform(-4, 6, n),
            rng.uniform(0.7, 1.6, n),
            _SPARKLE,
        )
        if rng.random() < 0.5:
            i = rng.randint(_N_DEER)
            dx, dy = self._deer_pos(i)
            self._emit(dx + rng.uniform(0, 12), dy + 8, 0.0, 4.0, 0.6, _SPARKLE)

        # Shooting star
        self._shoot_timer -= dt
        if self._shoot is None and self._shoot_timer <= 0:
            self._shoot = [rng.uniform(w * 0.2, w * 0.95), rng.uniform(1, h * 0.2), 0.0]
            self._shoot_timer = rng.uniform(5, 11)
        if self._shoot is not None:
            self._shoot[2] += dt
            if self._shoot[2] > 0.7:
                self._shoot = None

        # Snowfall
        self._fy += self._fvy * dt
        drift = np.where(self._fnear, 0.6, 0.25) * self._SPEED
        self._fx += (-drift + 6 * np.sin(t * 1.3 + self._fph)) * dt
        self._fx %= w
        wrap = self._fy >= h
        self._fy[wrap] -= h
        self._fx[wrap] = rng.uniform(0, w, int(wrap.sum()))

        self._update_particles(dt)

    def _deer_pos(self, i: int) -> tuple[float, float]:
        lag = (i + 1) * 0.14
        _, y = self._sleigh_pos(self._time - lag)
        x = self._sx + _SLEIGH_W + 3 + i * _DEER_SPACING
        return x, y + 1

    # ---------------------------------------------------------------- render

    def _draw_village_lights(self, frame: np.ndarray, t: float) -> None:
        w, h = self._w, self._h
        # Lamp glows
        for lx, ly in self._lamps:
            sx = int(self._house_sx(lx))
            if -10 <= sx < w + 10:
                _add_kernel(frame, self._lamp_glow, sx, ly, 0.55)

        # Windows
        warm = np.array([255, 196, 90], dtype=np.float32)
        for house in self._houses:
            hx = self._house_sx(house["x0"])
            if hx > w or hx + house["w"] < 0:
                continue
            since = t - house["served_at"]
            boost = 1.0 + 0.9 * math.exp(-since * 2.5) if house["served"] else 1.0
            for wx, wy, ww, lit, ph in house["windows"]:
                if not (lit or house["served"]):
                    continue
                sx = int(self._house_sx(wx))
                x0, x1 = max(0, sx), min(w, sx + ww)
                if x1 <= x0:
                    continue
                k = 0.85 + 0.15 * math.sin(t * 6 + ph) if ph >= 0 else 1.0
                frame[wy : wy + 3, x0:x1] = warm * k * boost
                if ww >= 4 and x0 <= sx + ww // 2 < x1:
                    frame[wy : wy + 3, sx + ww // 2] *= 0.55
            if house["served"] and since < 1.2:
                cx = int(self._house_sx(house["x0"] + house["w"] / 2))
                _add_kernel(frame, self._window_glow, cx, self._GROUND - 8, 1.2 - since)

        # Christmas lights
        sx = ((self._lights_x - self._scroll + 120) % self._L - 120).astype(np.int32)
        ys = self._lights_y
        m = (sx >= 0) & (sx < w) & (ys >= 0) & (ys < h)
        if m.any():
            ci = (self._lights_ci[m] + int(t * 1.5)) % len(_LIGHT_COLORS)
            col = _LIGHT_COLORS[ci].copy()
            star = self._lights_kind[m] == 1
            col[star] = (255, 225, 90)
            tw = 0.55 + 0.45 * np.sin(t * 4 + self._lights_ph[m])
            frame[ys[m], sx[m]] = col * tw[:, None]
            stars = np.flatnonzero(star)
            for j in stars:
                x, y = int(sx[m][j]), int(ys[m][j])
                for ox, oy in ((-1, 0), (1, 0), (0, -1)):
                    if 0 <= x + ox < w and 0 <= y + oy < h:
                        frame[y + oy, x + ox] = np.maximum(
                            frame[y + oy, x + ox], col[j] * 0.6 * tw[j]
                        )

    def _draw_team(self, frame: np.ndarray, t: float) -> None:
        sx, sy = int(round(self._sx)), int(round(self._sy))
        hand = (sx + _SLEIGH_HAND[0], sy + _SLEIGH_HAND[1])
        rein = np.array([150, 105, 55], dtype=np.float32)
        positions = [self._deer_pos(i) for i in range(_N_DEER)]

        # Reins first, so the animals draw over them
        prev = hand
        for i, (dx, dy) in enumerate(positions):
            hx = int(round(dx)) + _DEER_HARNESS[0]
            hy = int(round(dy)) + _DEER_HARNESS[1]
            draw_line(frame, prev[0], prev[1], hx - 7, hy, rein, self._w, self._h)
            prev = (hx, hy)

        for i, (dx, dy) in enumerate(positions):
            rudolph = i == _N_DEER - 1
            gallop = int(t * 7 + i * 0.6) % 2
            spr = self._deer[1 if rudolph else 0][gallop]
            blit_sprite(frame, spr, int(round(dx)), int(round(dy)))
            if rudolph:
                pulse = 0.65 + 0.35 * math.sin(t * 5)
                _add_kernel(
                    frame,
                    self._nose_glow,
                    int(round(dx)) + _DEER_NOSE[0],
                    int(round(dy)) + _DEER_NOSE[1],
                    pulse,
                )

        blit_sprite(frame, self._sleigh, sx, sy)

    def _draw_gifts(self, frame: np.ndarray, t: float) -> None:
        w, h = self._w, self._h
        for gift in self._gifts:
            box, ribbon = _GIFT_COLORS[gift["c"]]
            gx = int(round(gift["x"])) - 2
            gy = int(round(gift["y"])) - 3
            tumble = gift["ground"] < 0 and int(t * 8) % 2
            for oy in range(4):
                for ox in range(4):
                    rib = (ox == (1 if tumble else 2)) or oy == 1
                    px, py = gx + ox, gy + oy
                    if 0 <= px < w and 0 <= py < h:
                        frame[py, px] = ribbon if rib else box
            for ox in (1, 3):
                px, py = gx + ox, gy - 1
                if 0 <= px < w and 0 <= py < h:
                    frame[py, px] = ribbon

        gold = np.array([255, 220, 110], dtype=np.float32)
        for fx, fy, age in self._floaters:
            fade = max(0.0, 1 - age / 1.4)
            x, y = int(fx), int(fy)
            for ox, oy, k in ((0, 0, 1.0), (-1, 0, 0.6), (1, 0, 0.6), (0, -1, 0.6), (0, 1, 0.6)):
                px, py = x + ox, y + oy
                if 0 <= px < w and 0 <= py < h:
                    frame[py, px] += gold * k * fade

    def _draw_snow(self, frame: np.ndarray, near: bool) -> None:
        sel = self._fnear == near
        x = self._fx[sel].astype(np.int32)
        y = self._fy[sel].astype(np.int32)
        m = (x >= 0) & (x < self._w) & (y >= 0) & (y < self._h)
        col = (
            np.array([235, 240, 255], dtype=np.float32)
            if near
            else np.array([130, 140, 175], dtype=np.float32)
        )
        frame[y[m], x[m]] = np.maximum(frame[y[m], x[m]], col)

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
        tt = self._time

        self._build_sky(palette)
        frame = self._sky + self._aurora * (0.7 + 0.3 * math.sin(tt * 0.4))

        # Stars
        sxs, sys_, sph, sbr = self._stars
        tw = sbr * (0.45 + 0.55 * np.abs(np.sin(tt * 1.7 + sph)))
        frame[sys_, sxs] = np.maximum(frame[sys_, sxs], (tw * 230)[:, None])

        if self._shoot is not None:
            x0, y0, age = self._shoot
            fade = 1 - age / 0.7
            for i in range(10):
                px = int(x0 - age * 260 + i * 2.2)
                py = int(y0 + age * 70 - i * 0.6)
                if 0 <= px < w and 0 <= py < h:
                    frame[py, px] = np.maximum(frame[py, px], 255 * fade * (1 - i / 10))

        for mult, tex, mask in self._layers:
            s0 = int(self._scroll * mult) % self._L
            np.copyto(frame, tex[:, s0 : s0 + w], where=mask[:, s0 : s0 + w, None])

        # Ground glints
        gx = self._rng.randint(0, w, 8)
        gy = self._rng.randint(self._GROUND, h, 8)
        frame[gy, gx] = 255.0

        self._draw_village_lights(frame, tt)
        self._draw_particles(frame, additive=False)
        self._draw_snow(frame, near=False)
        self._draw_team(frame, tt)
        self._draw_gifts(frame, tt)
        self._draw_particles(frame, additive=True)
        self._draw_snow(frame, near=True)

        return np.clip(frame, 0, 255).astype(np.uint8)


santa = _SantaEffect()
