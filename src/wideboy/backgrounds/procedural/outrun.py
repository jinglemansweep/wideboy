from __future__ import annotations

import math

import numpy as np
import pygame

from ...render.palette import Palette
from ._base import Effect
from ._utils import add_kernel, glow_kernel, periodic_noise

# Car sprite materials (index 0 is transparent)
_MATS = (
    "none shadow tire tire_hi body_dark body body_hi side trim glass glass_hi "
    "tail tail_hot plate exhaust exhaust_in"
).split()
_M = {n: i for i, n in enumerate(_MATS)}
_CAR_W, _CAR_H = 112, 32  # base sprite canvas; the wheels sit on the bottom row
_YAWS = (-2, -1, 0, 1, 2)


def _car_materials(k: int) -> np.ndarray:
    """Material map of a generic rear-view sports car, yawed k steps (+ = nose right).

    Turning, the rear face slides the other way and the flank on the outside of
    the turn swings into view, shrinking as it recedes towards the horizon.
    """
    surf = pygame.Surface((_CAR_W, _CAR_H))
    surf.fill((0, 0, 0))
    cx = _CAR_W / 2
    sg = 1 if k >= 0 else -1
    s = abs(k) * 10.0  # flank reveal (px)
    rf = cx - k * 3.0  # rear-face centre

    def m(name: str) -> tuple[int, int, int]:
        i = _M[name]
        return (i, i, i)

    def X(x: float) -> float:  # x relative to the rear face, mirrored to the revealed side
        return rf + sg * x

    def poly(name: str, pts: list, mirror: bool = False) -> None:
        pygame.draw.polygon(surf, m(name), [(X(x) if mirror else rf + x, y) for x, y in pts])

    pygame.draw.ellipse(surf, m("shadow"), (rf - 47 + sg * s * 0.4, 26, 94 + s * 0.6, 6))
    if k:
        # The flank recedes towards the horizon, ~10 px above the sprite, so
        # its far end rises and shrinks; far wheel first, then panel and glass
        f = s / 100.0

        def far(x: float, y: float, q: float = 1.0) -> tuple[float, float]:
            return (38 + s * q, y - (y + 10) * f * q)

        wx, wy0 = far(0, 19, 0.8), far(0, 30, 0.8)
        poly(
            "tire",
            [(wx[0] - 4, wx[1]), (wx[0] + 2, wx[1]), (wx[0] + 2, wy0[1]), (wx[0] - 4, wy0[1])],
            True,
        )
        poly("side", [(38, 10), far(0, 10), far(0, 22), (38, 22)], True)
        poly("trim", [(38, 21), far(0, 21), far(0, 23), (38, 23)], True)
        poly("glass", [(28, 3), far(0, 4, 0.55), far(0, 10, 0.9), (38, 10)], True)
    # Rear tyres (the outer one shows a little of its sidewall when turning)
    for side in (-1, 1):
        x0, x1 = 26.0, 37.0 + (abs(k) if side == sg else 0)
        pts = [(side * x0, 20), (side * x1, 20), (side * x1, 30), (side * x0, 30)]
        poly("tire", pts)
        for ty in (23, 27):
            poly("tire_hi", [(side * x0, ty), (side * x1, ty), (side * x1, ty), (side * x0, ty)])
    # Lower bumper, diffuser and twin exhausts
    poly("body_dark", [(-40, 18), (40, 18), (40, 24), (-40, 24)])
    poly("trim", [(-22, 22), (22, 22), (22, 25), (-22, 25)])
    for ex in (-14, 14):
        pygame.draw.circle(surf, m("exhaust"), (round(rf + ex), 23), 2)
        pygame.draw.circle(surf, m("exhaust_in"), (round(rf + ex), 23), 1)
    # Rear panel with rounded shoulders, lit lip along the top
    poly("body", [(-40, 19), (-40, 12), (-38, 10), (38, 10), (40, 12), (40, 19)])
    poly("body_hi", [(-37, 10), (37, 10), (37, 10), (-37, 10)])
    # Full-width light bar, brighter lamp clusters at the ends, plate below
    poly("tail", [(-36, 13), (36, 13), (36, 14), (-36, 14)])
    poly("trim", [(-23, 12), (23, 12), (23, 12), (-23, 12)])
    for side in (-1, 1):
        poly("tail_hot", [(side * 24, 12), (side * 36, 12), (side * 36, 14), (side * 24, 14)])
    poly("plate", [(-7, 16), (7, 16), (7, 18), (-7, 18)])
    # Cabin: sloping rear window between the pillars, roof, streak of reflection
    poly("body", [(-30, 10), (-20, 2), (20, 2), (30, 10)])
    poly("glass", [(-26, 10), (-18, 3), (18, 3), (26, 10)])
    poly("glass_hi", [(-15, 9), (-9, 4), (-6, 4), (-12, 9)])
    poly("body_hi", [(-19, 2), (-16, 0), (16, 0), (19, 2)])
    # Mirrors and a rear wing on short struts
    for side in (-1, 1):
        poly("body_dark", [(side * 40, 7), (side * 44, 7), (side * 44, 9), (side * 40, 9)])
        poly("trim", [(side * 19, 7), (side * 21, 7), (side * 21, 10), (side * 19, 10)])
    poly("body_dark", [(-41, 6), (41, 6), (41, 7), (-41, 7)])
    poly("body_hi", [(-41, 5), (41, 5), (41, 5), (-41, 5)])
    return pygame.surfarray.array3d(surf)[:, :, 0].T.astype(np.uint8)


def _palm(height: int, side: int) -> tuple[np.ndarray, np.ndarray]:
    """Silhouette and top-lit rim masks of a palm `height` px tall, leaning to `side`."""
    H = max(3, height)
    W = int(H * 1.2) + 4
    bx = W / 2 - side * H * 0.12
    pts_x, pts_y, pts_r = [], [], []
    n = max(4, H)
    s = np.linspace(0.0, 1.0, n)
    # Trunk curving out to one side
    tx = bx + side * (s**2) * H * 0.24
    ty = H - 0.5 - s * H * 0.74
    pts_x.append(tx)
    pts_y.append(ty)
    pts_r.append(np.maximum(0.5, H * 0.045 * (1.0 - 0.45 * s)))
    cx, cy = float(tx[-1]), float(ty[-1])
    # Drooping fronds
    for ang, ln, droop in (
        (8, 0.46, 0.8),
        (35, 0.44, 0.65),
        (65, 0.36, 0.45),
        (95, 0.3, 0.3),
        (125, 0.36, 0.45),
        (150, 0.44, 0.65),
        (175, 0.46, 0.8),
    ):
        a = math.radians(ang)
        L = H * ln
        pts_x.append(cx + math.cos(a) * s * L)
        pts_y.append(cy - math.sin(a) * s * L + droop * s * s * L)
        pts_r.append(np.maximum(0.45, H * 0.035 * (1.0 - s) + 0.2))
    x = np.concatenate(pts_x)
    y = np.concatenate(pts_y)
    r = np.concatenate(pts_r)
    R = int(math.ceil(r.max()))
    o = np.arange(-R, R + 1)
    ox, oy = np.meshgrid(o, o)
    ox, oy = ox.ravel()[None, :], oy.ravel()[None, :]
    X = np.round(x[:, None] + ox).astype(np.int32)
    Y = np.round(y[:, None] + oy).astype(np.int32)
    keep = (ox * ox + oy * oy <= (r[:, None] ** 2 + 0.3)) & (X >= 0) & (X < W) & (Y >= 0) & (Y < H)
    mask = np.zeros((H, W), dtype=bool)
    mask[Y[keep], X[keep]] = True
    rim = mask.copy()
    rim[1:] &= ~mask[:-1]
    return mask, rim


class _OutrunEffect(Effect):
    """A night drive down a synthwave highway.

    A sports car seen from behind races towards a banded sunset sun under a
    starry sky, past neon-rimmed mountains, palm silhouettes and lamp posts,
    over a glowing grid. The road swings left and right; the car leans into
    each bend, showing its flank, with brake lights flaring as it slows for
    the corner. Every so often it shifts gear with a pop of exhaust flame.
    """

    name = "outrun"
    default_palette = "sunset"
    tags = ("game", "retro", "energetic", "nostalgic")
    capture_at = 9.0

    _HORIZON_F = 22 / 64
    _SPEED = 60.0
    _OBJECT_SPEED = 7.0
    _N_PALMS = 16
    _N_LAMPS = 6
    _CAMERA_C = 28.0
    _STRIPE_DENSITY = 0.2
    _ROAD_HALF_F = 300 / 768
    _RUMBLE_FRACTION = 0.06
    _CURVE_STRENGTH = 0.36
    _CORNER_SLOWDOWN = 0.45
    _CURVE_F1 = 0.012
    _CURVE_F2 = 0.028
    _CURVE_F3 = 0.0504
    _CURVE_POW = 2.2
    _RECYCLE_RANGE = 24.0
    _NEAR_CLIP = 0.4
    _GRID = 110.0  # ground grid spacing at the bottom row (px at 768 wide)
    _SHIFT_MIN = 6.0
    _SHIFT_MAX = 11.0

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._curve_scale = self._compute_curve_scale()
        self._bg_key = None

    # ---------------------------------------------------------------- setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        rng = np.random.RandomState(42)
        self._rng = np.random.RandomState(7)
        s = h / 64.0
        self._s = s
        self._hz = hz = max(0, min(h - 1, int(round(h * self._HORIZON_F))))
        self._road_half = w * self._ROAD_HALF_F
        self._scroll = 0.0
        self._obj_scroll = 0.0
        self._heading = 0.0
        self._factor = 1.0
        self._brake = 0.0
        self._fire = 0.0
        self._flick = 1.0
        self._next_shift = 4.0

        objs = []
        for _ in range(self._N_PALMS):
            objs.append(
                (
                    "palm",
                    rng.uniform(0, self._RECYCLE_RANGE),
                    int(rng.choice([-1, 1])),
                    rng.uniform(10, 26),
                    rng.uniform(30, 46),
                )
            )
        for i in range(self._N_LAMPS):
            z = (i + 0.5) * self._RECYCLE_RANGE / self._N_LAMPS
            objs.append(("lamp", z, 1 if i % 2 else -1, 3.0, 44.0))
        self._objs = objs
        self._palms: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}

        # Two mountain ranges, periodic over L so they wrap as the heading turns
        L = max(1, w * 2)
        self._L = L
        far = 0.55 + periodic_noise(rng, L, [(3, 0.25), (7, 0.18), (17, 0.1), (41, 0.05)])
        near = 0.3 + periodic_noise(rng, L, [(5, 0.16), (11, 0.12), (29, 0.06), (71, 0.03)])
        self._far_h = np.clip(far, 0.12, 1.0) * hz * 0.55
        self._near_h = np.clip(near, 0.05, 1.0) * hz * 0.3

        # Stars, kept out of the sun's disc and the mountains
        n = max(1, int(w * hz / 90))
        sx = rng.randint(0, max(1, w), n)
        sy = rng.randint(0, max(1, hz), n)
        sun_cx, sun_r = w * 0.5, hz * 0.95
        ok = ((sx - sun_cx) ** 2 + (sy - hz) ** 2) > (sun_r + 3) ** 2
        ok &= sy < hz - self._far_h.max() - 1
        self._star_x, self._star_y = sx[ok], sy[ok]
        self._star_b = rng.uniform(0.2, 1.0, len(self._star_x)).astype(np.float32)
        self._star_ph = rng.uniform(0, math.tau, len(self._star_x)).astype(np.float32)

        self._mats = {k: _car_materials(k) for k in _YAWS}
        if abs(s - 1.0) > 1e-3:
            ch = max(1, int(round(_CAR_H * s)))
            cw = max(1, int(round(_CAR_W * s)))
            yi = np.minimum(_CAR_H - 1, (np.arange(ch) / s).astype(np.int32))
            xi = np.minimum(_CAR_W - 1, (np.arange(cw) / s).astype(np.int32))
            self._mats = {k: m[yi][:, xi] for k, m in self._mats.items()}
        self._last_t = None
        self._bg_key = None

    # ------------------------------------------------------------- road maths

    def _curve_raw(self, scroll):
        return (
            np.sin(scroll * self._CURVE_F1) * 0.85
            + np.sin(scroll * self._CURVE_F2 + 1.3) * 0.28
            + np.sin(scroll * self._CURVE_F3 + 2.7) * 0.08
        )

    def _compute_curve_scale(self) -> float:
        peak = float(np.abs(self._curve_raw(np.arange(0, 50000, 5, dtype=np.float64))).max())
        return 1.0 / (peak**self._CURVE_POW)

    def _curve_value(self, scroll: float) -> float:
        raw = float(self._curve_raw(scroll))
        return math.copysign(abs(raw) ** self._CURVE_POW * self._curve_scale, raw)

    @staticmethod
    def _yaw_step(cv: float) -> int:
        a = abs(cv)
        k = 2 if a > 0.6 else 1 if a > 0.2 else 0
        return k if cv >= 0 else -k

    # ------------------------------------------------------------ simulation

    def _step(self, dt: float) -> None:
        cv = self._curve_value(self._scroll)
        factor = 1.0 - self._CORNER_SLOWDOWN * min(1.0, abs(cv))
        # Brake lights flare while the car is slowing for a bend
        slowing = (self._factor - factor) / dt
        self._brake = max(self._brake - dt * 2.5, min(1.0, slowing * 4.0))
        self._factor = factor
        self._scroll += dt * self._SPEED * factor
        self._obj_scroll += dt * self._OBJECT_SPEED * factor
        self._heading += cv * dt * 30.0
        self._fire = max(0.0, self._fire - dt * 3.5)
        self._flick = 0.6 + 0.4 * self._rng.random_sample()
        self._next_shift -= dt
        if self._next_shift <= 0:
            self._next_shift = self._rng.uniform(self._SHIFT_MIN, self._SHIFT_MAX)
            self._fire = 1.0

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        w, h, hz = self._w, self._h, self._hz
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)

        def mix(base, col, k: float = 0.2) -> np.ndarray:
            return np.array(base, dtype=np.float32) * (1 - k) + col * k

        # Sky: deep violet overhead to a hot magenta haze at the horizon
        bg = np.zeros((h, w, 3), dtype=np.float32)
        top = mix((6, 3, 20), dim, 0.3)
        low = mix((150, 30, 100), acc * 0.5 + sec * 0.5, 0.25)
        if hz > 0:
            f = (np.arange(hz, dtype=np.float32) / hz)[:, None] ** 1.8
            bg[:hz] = (top * (1 - f) + low * f)[:, None, :]
            # Banded sun sitting on the horizon, with a soft halo
            R = hz * 0.95
            cx, cy = w * 0.5, float(hz)
            yy = np.arange(hz, dtype=np.float32)[:, None] + 0.5
            xx = np.arange(w, dtype=np.float32)[None, :] + 0.5
            d = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
            v = np.clip((yy - (cy - R)) / R, 0, 1)  # 0 at the top of the sun, 1 at the horizon
            sun_top = mix((255, 236, 120), hi, 0.25)
            sun_mid = mix((255, 120, 60), sec, 0.25)
            sun_low = mix((240, 40, 130), acc, 0.25)
            g = np.where(
                v[..., None] < 0.5,
                sun_top + (sun_mid - sun_top) * (v[..., None] * 2),
                sun_mid + (sun_low - sun_mid) * ((v[..., None] - 0.5) * 2),
            )
            band = v * 6.0
            gap = (v > 0.42) & ((band - np.floor(band)) < (v - 0.42) * 1.1)
            disc = (d <= R) & ~gap
            halo = np.exp(-np.maximum(0, d - R) / max(1.0, R * 0.5)) * (d > R)
            bg[:hz] += halo[..., None] * (sun_low * 0.35)
            bg[:hz] = np.where(disc[..., None], g, bg[:hz])
        self._bg = bg

        # Mountain textures (wrap-padded), neon rim along each ridge
        L = self._L

        def ridge(heights: np.ndarray, base, rim_col, k_rim: float):
            tex = np.zeros((hz + 1, L + w, 3), dtype=np.float32)
            msk = np.zeros((hz + 1, L + w), dtype=bool)
            if hz <= 0:
                return tex, msk
            hh = np.concatenate([heights, heights[:w]])
            top_y = (hz - hh).astype(np.int32)
            y = np.arange(hz + 1)[:, None]
            msk[:] = y >= top_y[None, :]
            shade = np.clip((y - top_y[None, :]) / max(1.0, hz * 0.5), 0, 1)
            col = base[None, None, :] * (1.0 - 0.5 * shade[..., None])
            tex[:] = col
            rim = y == top_y[None, :]
            tex[rim] = rim_col * k_rim
            return tex, msk

        self._far_tex = ridge(
            self._far_h, mix((50, 16, 76), sec), mix((255, 60, 200), acc, 0.3), 0.7
        )
        self._near_tex = ridge(
            self._near_h, mix((18, 6, 32), dim), mix((120, 220, 255), pri, 0.3), 0.6
        )

        # Ground and road colours
        self._ground = mix((14, 4, 26), dim)
        self._haze = low * 0.55
        self._grid_col = mix((255, 40, 210), sec, 0.3) * 0.6
        self._asphalt = (mix((34, 30, 46), dim), mix((40, 36, 54), dim))
        self._rumble = (mix((220, 30, 70), pri, 0.25), mix((225, 225, 235), hi))
        self._lane_col = mix((235, 235, 225), hi)
        self._star_col = mix((255, 255, 255), hi)
        self._palm_col = mix((10, 4, 18), dim)
        self._palm_rim = mix((255, 80, 150), acc, 0.3) * 0.45
        self._pole_col = mix((60, 56, 76), dim)

        # Car colours, tinted strongly by the palette
        # Paint: the palette's most vivid (warmest on a tie) colour over a red base
        def vivid(c: np.ndarray) -> float:
            return float(c.max() - c.min()) + 0.25 * float(c.max()) + 0.1 * float(c[0])

        paint = max((pri, sec, acc), key=vivid)
        body = mix((205, 35, 60), paint, 0.45)
        if body.max() < 150:
            body = body * (150.0 / max(1.0, float(body.max())))
        lut = np.zeros((len(_MATS), 3), dtype=np.float32)
        glass = mix((16, 12, 30), dim, 0.3)
        lut[_M["tire"]] = (14, 14, 18)
        lut[_M["tire_hi"]] = (36, 36, 42)
        lut[_M["body_dark"]] = body * 0.42
        lut[_M["body"]] = body
        lut[_M["body_hi"]] = np.minimum(255, body * 1.2 + 40)
        lut[_M["side"]] = body * 0.78
        lut[_M["trim"]] = (8, 8, 12)
        lut[_M["glass"]] = glass
        lut[_M["glass_hi"]] = glass + mix((120, 110, 160), hi) * 0.5
        lut[_M["tail"]] = (160, 18, 30)
        lut[_M["tail_hot"]] = (255, 70, 70)
        lut[_M["plate"]] = (190, 188, 172)
        lut[_M["exhaust"]] = (120, 120, 130)
        lut[_M["exhaust_in"]] = (10, 10, 10)
        alpha = np.ones(len(_MATS), dtype=np.float32)
        alpha[0] = 0.0
        alpha[_M["shadow"]] = 0.6
        self._car = {k: (lut[m], alpha[m]) for k, m in self._mats.items()}

        s = max(0.3, self._s)
        self._tail_glow = glow_kernel(max(2, int(10 * s)), (255, 30, 40), 3.5 * s)
        self._fire_glow = glow_kernel(max(2, int(8 * s)), (255, 130, 30), 2.6 * s)
        self._fire_core = glow_kernel(max(1, int(3 * s)), (255, 240, 180), 1.2 * s)
        lamp = mix((255, 200, 150), acc, 0.3)
        self._lamp_glows = [glow_kernel(r, lamp, r * 0.4) for r in range(1, 15)]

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

        frame = self._bg.copy()
        self._draw_sky(frame, t)
        centers = self._draw_road(frame)
        self._draw_objects(frame, centers)
        self._draw_car(frame)
        return np.clip(frame, 0, 255).astype(np.uint8)

    def _draw_sky(self, frame: np.ndarray, t: float) -> None:
        hz, w = self._hz, self._w
        if hz <= 0:
            return
        tw = 0.6 + 0.4 * np.sin(t * 2.3 + self._star_ph)
        frame[self._star_y, self._star_x] += self._star_col * (self._star_b * tw * 0.8)[:, None]
        for (tex, msk), k in ((self._far_tex, 0.15), (self._near_tex, 0.35)):
            o = int(self._heading * k) % self._L
            np.copyto(frame[: hz + 1], tex[:, o : o + w], where=msk[:, o : o + w, None])

    def _draw_road(self, frame: np.ndarray) -> np.ndarray:
        h, w, hz = self._h, self._w, self._hz
        n = h - 1 - hz
        if n <= 0:
            return np.full(1, w / 2.0, dtype=np.float32)
        depth = np.arange(1, n + 1, dtype=np.float32)
        span = float(n)
        world_z = self._CAMERA_C / depth
        scale = depth / span
        half = self._road_half * scale
        rumble = half + np.maximum(1.0, self._road_half * self._RUMBLE_FRACTION * scale + 1)
        a = (world_z + self._scroll) * self._STRIPE_DENSITY
        seg = (np.floor(a).astype(np.int64) % 2).astype(bool)

        cv = self._curve_value(self._scroll) * self._CURVE_STRENGTH * (w / 768.0)
        k = np.arange(n, dtype=np.float32)
        centers = (w / 2 + cv * k * (k + 1) / 2.0)[::-1]

        dx = np.arange(w, dtype=np.float32)[None, :] - centers[:, None]
        adx = np.abs(dx)
        road = adx < half[:, None]
        rum = ~road & (adx < rumble[:, None])

        # Ground: dark, hazy towards the horizon, with a scrolling neon grid
        fog = ((1.0 - scale) ** 3)[:, None]
        region = np.empty((n, w, 3), dtype=np.float32)
        region[:] = (self._ground + self._haze * fog)[:, None, :]
        sp = self._GRID * (w / 768.0) * scale
        u = dx / np.maximum(sp, 1e-3)[:, None]
        vfade = np.clip((sp - 3.0) / 8.0, 0.0, 1.0)
        # A line through the vanishing point moves |dx|/depth px per row; widen
        # it by that much so it stays solid instead of breaking into dots
        hw = 0.5 + 0.5 * adx / depth[:, None]
        dist = np.abs(u - np.round(u)) * sp[:, None]
        vline = np.clip(hw + 0.5 - dist, 0.0, 1.0) / hw**0.5
        ga = a * 0.5  # one cross line every other stripe
        ga_next = np.append(ga[1:], 2 * ga[-1] - ga[-2]) if n > 1 else ga - 0.1
        dga = ga - ga_next
        hline = np.floor(ga) != np.floor(ga_next)
        hint = np.where(dga < 0.5, hline * 1.0, 0.0)
        grid = np.maximum(vline * vfade[:, None], hint[:, None]) * (0.25 + 0.75 * scale)[:, None]
        grid *= ~road & ~rum
        region += grid[..., None] * self._grid_col

        a0, a1 = self._asphalt
        road_rows = np.where(seg[:, None], a1, a0) + self._haze * fog * 0.6
        np.copyto(region, road_rows[:, None, :], where=road[..., None])
        r0, r1 = self._rumble
        rum_rows = np.where(seg[:, None], r1, r0) * (0.45 + 0.55 * scale[:, None])
        np.copyto(region, rum_rows[:, None, :], where=rum[..., None])
        lw = np.maximum(0.5, 3.0 * scale * (w / 768.0))[:, None]
        lane = (np.abs(adx - half[:, None] / 3.0) < lw) & ~seg[:, None]
        lane |= np.abs(adx - (half[:, None] - 2 * lw)) < lw * 0.6
        lane &= road
        lane_c = self._lane_col * (0.4 + 0.6 * scale)[:, None]
        np.copyto(region, lane_c[:, None, :], where=lane[..., None])
        frame[hz + 1 :] = region
        # Glowing horizon line
        frame[hz] += self._haze * 0.9
        return centers

    def _draw_objects(self, frame: np.ndarray, centers: np.ndarray) -> None:
        h, w, hz = self._h, self._w, self._hz
        n = h - 1 - hz
        if n <= 0:
            return
        span = float(n)
        wk = w / 768.0
        items = []
        for kind, z0, side, lat, ht in self._objs:
            z = (z0 - self._obj_scroll) % self._RECYCLE_RANGE + self._NEAR_CLIP
            depth = self._CAMERA_C / z
            if depth < 0.6:
                continue
            items.append((depth, kind, side, lat, ht))
        items.sort(key=lambda it: it[0])
        for depth, kind, side, lat, ht in items:
            sc = depth / span
            yb = hz + int(depth)
            row = min(n - 1, max(0, int(depth) - 1))
            half = self._road_half * sc
            edge = half + max(1.0, self._road_half * self._RUMBLE_FRACTION * sc)
            x = int(centers[row] + side * (edge + (3 + lat) * sc * wk * 1.5))
            H = int(ht * sc * self._s)
            if H < 2:
                continue
            if kind == "palm":
                self._blit_palm(frame, x, yb, H, side)
            else:
                self._draw_lamp(frame, x, yb, H, side, sc)

    def _blit_palm(self, frame: np.ndarray, x: int, yb: int, H: int, side: int) -> None:
        key = (H, side)
        pr = self._palms.get(key)
        if pr is None:
            pr = _palm(H, side)
            if len(self._palms) < 400:
                self._palms[key] = pr
        mask, rim = pr
        ph, pw = mask.shape
        x0, y0 = x - pw // 2, yb - ph
        h, w = frame.shape[:2]
        fx0, fy0, fx1, fy1 = max(0, x0), max(0, y0), min(w, x0 + pw), min(h, y0 + ph)
        if fx1 <= fx0 or fy1 <= fy0:
            return
        m = mask[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0]
        r = rim[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0]
        reg = frame[fy0:fy1, fx0:fx1]
        np.copyto(reg, self._palm_col, where=m[..., None])
        reg += r[..., None] * self._palm_rim

    def _draw_lamp(self, frame: np.ndarray, x: int, yb: int, H: int, side: int, sc: float) -> None:
        h, w = frame.shape[:2]
        pw = max(1, int(round(1.6 * sc * self._s)))
        y0 = yb - H
        arm = max(1, int(round(H * 0.28)))
        ax = x - side * arm  # the arm reaches out over the road
        ys, ye = max(0, y0), min(h, yb)
        px0, px1 = max(0, x - pw // 2), min(w, x - pw // 2 + pw)
        if ys < ye and px0 < px1:
            frame[ys:ye, px0:px1] = self._pole_col
        lo, hi_ = sorted((x, ax))
        lo, hi_ = max(0, lo), min(w, hi_ + 1)
        if 0 <= y0 < h and lo < hi_:
            frame[y0 : min(h, y0 + pw), lo:hi_] = self._pole_col
        r = min(len(self._lamp_glows), max(1, int(round(5 * sc * self._s + 1))))
        add_kernel(frame, self._lamp_glows[r - 1], ax, y0 + pw, 1.0)
        if 0 <= y0 + pw < h and 0 <= ax < w:
            frame[y0 + pw, ax] += 120.0

    def _draw_car(self, frame: np.ndarray) -> None:
        h, w = frame.shape[:2]
        if h < 12 or w < 24:
            return
        cv = self._curve_value(self._scroll)
        k = self._yaw_step(cv)
        rgb, alpha = self._car[k]
        ch, cw = alpha.shape
        bob = 1 if math.sin(self._scroll * 0.41) > 0.9 else 0
        cx = int(w / 2 - cv * 38 * (w / 768.0))
        x0, y0 = cx - cw // 2, h - ch - bob
        fx0, fy0, fx1, fy1 = max(0, x0), max(0, y0), min(w, x0 + cw), min(h, y0 + ch)
        if fx1 <= fx0 or fy1 <= fy0:
            return
        a = alpha[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0, None]
        reg = frame[fy0:fy1, fx0:fx1]
        reg += (rgb[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0] - reg) * a
        # Taillight glow (brighter under braking) and exhaust pops
        s = self._s
        rf = cx - k * 3.0 * s
        ty = y0 + int(13 * s)
        g = 0.35 + 0.75 * self._brake
        for side in (-1, 1):
            add_kernel(frame, self._tail_glow, int(rf + side * 30 * s), ty, g)
        if self._fire > 0:
            f = self._fire * self._flick
            ey = y0 + int(23 * s)
            for side in (-1, 1):
                ex = int(rf + side * 14 * s)
                add_kernel(frame, self._fire_glow, ex, ey + 1, f)
                add_kernel(frame, self._fire_core, ex, ey, f)


outrun = _OutrunEffect()
