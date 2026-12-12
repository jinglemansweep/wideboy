"""Fireplace: a cosy Christmas living room panorama lit by a crackling fire.

Left to right: a snowy window between curtains, an armchair, a brick chimney breast
with wreath, candles, garland and swaying stockings over a cellular fire, a rug where
a black cat sometimes comes to sit, and a twinkling Christmas tree. The whole room is
lit by the flickering firelight. Every few seconds a log crackles: the fire flares,
sparks burst up the chimney and embers pop out onto the hearth.
"""

from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import add_kernel, glow_kernel, ramp_lut

# Fire colour by heat (0 = cold, 1 = hottest)
_FIRE_RAMP = np.array(
    [
        [0, 0, 0],
        [70, 8, 2],
        [170, 34, 6],
        [235, 96, 14],
        [255, 168, 40],
        [255, 228, 120],
        [255, 250, 220],
    ],
    dtype=np.float32,
)
_SPARK_RAMP = np.array(
    [[40, 6, 0], [200, 70, 10], [255, 170, 50], [255, 240, 170]], dtype=np.float32
)

# Particle kinds
_SPARK, _EMBER = 0, 1
_GRAVITY = np.array([-38.0, 150.0], dtype=np.float32)
_DRAG = np.array([1.2, 0.2], dtype=np.float32)

_TREE_LIGHTS = np.array(
    [[255, 50, 40], [60, 230, 90], [70, 130, 255], [255, 190, 40], [255, 90, 200]],
    dtype=np.float32,
)

# Cat sprites face left (toward the fire); "e" is the eye
_CAT_SIT = [
    "k.k.....",
    "kkk.....",
    "kek.....",
    "kkkk....",
    ".kkkk...",
    ".kkkkk..",
    ".kkkkkk.",
    ".kkkkkk.",
    ".kk.kkk.",
]
_CAT_TAIL = [  # tail pixel offsets relative to the sit sprite, two swish poses
    [(7, 8), (8, 8), (9, 7), (9, 6), (9, 5)],
    [(7, 8), (8, 7), (8, 6), (8, 5), (7, 4)],
]
_CAT_WALK = [
    [
        "k.k.........",
        "kkk.........",
        "kekkkkkkkk.k",
        ".kkkkkkkkkk.",
        ".kk.....kk..",
        ".k.k...k.k..",
    ],
    [
        "k.k.........",
        "kkk........k",
        "kekkkkkkkkk.",
        ".kkkkkkkkkk.",
        "..kk...kk...",
        "..kk...kk...",
    ],
]
_STOCKING = [
    "WWWW..",
    "WWWW..",
    "RRRR..",
    "RSRR..",
    "RRRR..",
    "RRSR..",
    "RRRR..",
    "RRRRR.",
    "RRRRRR",
    "RRRRRR",
    ".RRRR.",
]


def _rect(a: np.ndarray, x0, y0, x1, y1, col) -> None:
    h, w = a.shape[:2]
    x0, x1 = max(0, int(x0)), min(w, int(x1))
    y0, y1 = max(0, int(y0)), min(h, int(y1))
    if x1 > x0 and y1 > y0:
        a[y0:y1, x0:x1] = col


def _sprite(art: list[str], facing_left: bool = True):
    """Return (ys, xs, kind) for a char sprite; kind 0 body, 1 eye, 2 fire-side rim."""
    pts = {(x, y): ch for y, row in enumerate(art) for x, ch in enumerate(row) if ch != "."}
    width = max(len(r) for r in art)
    ys, xs, ks = [], [], []
    for (x, y), ch in pts.items():
        rim = (x - 1, y) not in pts
        ys.append(y)
        xs.append(x if facing_left else width - 1 - x)
        ks.append(1 if ch == "e" else (2 if rim else 0))
    return np.array(ys), np.array(xs), np.array(ks)


class _FireplaceEffect(Effect):
    name = "fireplace"
    default_palette = "sunset"
    tags = ("festive", "calm", "nostalgic")

    _MAX_PARTICLES = 400
    _FIRE_HZ = 45.0
    _POP_GAP = (3.5, 8.0)
    _N_SNOW = 60

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        world = np.random.RandomState(1225)
        self._rng = np.random.RandomState(31)
        self._time = 0.0
        self._bg_key = None

        # Layout (fractions of the panel so any size works)
        self._G = G = min(h, max(2, int(round(h * 0.9))))  # floor line
        self._cx = cx = w * 0.5
        bw = max(12.0, min(w * 0.24, 190.0))
        self._bx0, self._bx1 = int(cx - bw / 2), int(cx + bw / 2)
        self._m0 = int(h * 0.27)  # mantel top
        fw = bw * 0.6
        self._fx0, self._fx1 = int(cx - fw / 2), int(cx + fw / 2)
        self._fy0, self._fy1 = int(h * 0.53), G - 1
        self._win = (
            int(w * 0.07),
            int(h * 0.1),
            min(w, int(w * 0.07 + max(8, w * 0.15))),
            min(h, int(h * 0.68)),
        )
        self._chair = (int(w * 0.285), int(w * 0.355))
        self._tree_cx = w * 0.84
        self._tree_top = max(1, int(h * 0.07))
        self._tree_base = G - 6
        self._tree_hw = max(4.0, min(w * 0.04, h * 0.5))

        # Fire grid
        fh = max(2, self._fy1 - self._fy0)
        fwi = max(2, self._fx1 - self._fx0)
        self._heat = np.zeros((fh, fwi), dtype=np.float32)
        u = np.linspace(-1, 1, fwi, dtype=np.float32)
        self._src_profile = (0.15 + 0.85 * np.exp(-((u / 0.55) ** 2))) * (np.abs(u) < 0.92)
        self._fire_acc = 0.0
        self._flare = 0.0
        self._intensity = 1.0

        # Logs: (x0, x1, y, thickness) in firebox coords
        self._logs = [
            (fwi * 0.12, fwi * 0.62, fh - 3, 3),
            (fwi * 0.40, fwi * 0.90, fh - 2, 3),
            (fwi * 0.25, fwi * 0.75, fh - 5, 3),
        ]
        ne = max(1, fwi // 3)
        self._ember_x = world.randint(
            int(fwi * 0.15), max(int(fwi * 0.15) + 1, int(fwi * 0.85)), ne
        )
        self._ember_y = fh - world.randint(2, 7, ne)
        self._ember_ph = world.uniform(0, math.tau, ne).astype(np.float32)

        # Stockings along the mantel
        ns = 4
        span = self._bx1 - self._bx0
        self._stockings = [
            (int(self._bx0 + span * (i + 0.5) / ns) - 3, world.uniform(0, math.tau), i % 2)
            for i in range(ns)
        ]

        # Window snow
        wx0, wy0, wx1, wy1 = self._win
        n = self._N_SNOW
        self._sn_x = world.uniform(wx0, wx1, n).astype(np.float32)
        self._sn_y = world.uniform(wy0, wy1, n).astype(np.float32)
        self._sn_v = world.uniform(4, 11, n).astype(np.float32)
        self._sn_ph = world.uniform(0, math.tau, n).astype(np.float32)

        # Tree lights: points scattered inside the cone
        pts = []
        while len(pts) < 34 and h > 8:
            fy = world.uniform(0.12, 0.95)
            y = self._tree_top + fy * (self._tree_base - self._tree_top)
            half = self._tree_hw * fy * 0.85
            pts.append((self._tree_cx + world.uniform(-half, half), y))
        self._tl = np.array(pts, dtype=np.float32).reshape(-1, 2)
        self._tl_ci = np.arange(len(self._tl)) % len(_TREE_LIGHTS)
        self._tl_ph = world.uniform(0, math.tau, len(self._tl)).astype(np.float32)

        # Ceiling swags (skip the chimney breast)
        sw = max(16.0, w / 8)
        xs = np.arange(w, dtype=np.float32)
        u = (xs % sw) / sw
        self._swag_y = (1 + max(2.0, h * 0.1) * 4 * u * (1 - u)).astype(np.int32)
        self._swag_on = (xs < self._bx0 - 2) | (xs >= self._bx1 + 2)
        sl = np.arange(int(sw / 6), w, int(max(4, sw / 6)))
        sl = sl[self._swag_on[sl]]
        self._sl_x = sl
        self._sl_y = self._swag_y[sl] + 1
        self._sl_ci = np.arange(len(sl)) % len(_TREE_LIGHTS)
        self._sl_ph = world.uniform(0, math.tau, len(sl)).astype(np.float32)

        # Garland lights along the mantel
        self._gl_x = np.arange(self._bx0 - 4, self._bx1 + 5, 5)
        self._gl_ph = world.uniform(0, math.tau, len(self._gl_x)).astype(np.float32)

        # Cat state machine
        self._cat_sit = _sprite(_CAT_SIT)
        self._cat_walk_l = [_sprite(a) for a in _CAT_WALK]
        self._cat_walk_r = [_sprite(a, facing_left=False) for a in _CAT_WALK]
        self._cat_state = "away"
        self._cat_timer = 6.0
        self._cat_x = float(w + 4)
        self._cat_spot = float(min(w - 12, cx + (self._bx1 - self._bx0) * 0.36))
        self._blink = 0.0

        self._pop_timer = 2.0
        self._glow_fire = glow_kernel(5, (255, 150, 50), 2.0)
        self._glow_star = glow_kernel(6, (255, 220, 120), 2.0)
        self._glow_candle = glow_kernel(5, (255, 170, 70), 1.8)

        m = self._MAX_PARTICLES
        self._p_x = np.zeros(m, dtype=np.float32)
        self._p_y = np.zeros(m, dtype=np.float32)
        self._p_vx = np.zeros(m, dtype=np.float32)
        self._p_vy = np.zeros(m, dtype=np.float32)
        self._p_life = np.zeros(m, dtype=np.float32)
        self._p_max = np.ones(m, dtype=np.float32)
        self._p_kind = np.zeros(m, dtype=np.int32)
        self._p_cursor = 0

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w, G = self._h, self._w, self._G
        world = np.random.RandomState(77)

        def mix(base, col, k=0.2) -> np.ndarray:
            return np.array(base, dtype=np.float32) * (1 - k) + np.array(col, dtype=np.float32) * k

        s = np.zeros((h, w, 3), dtype=np.float32)
        xs = np.arange(w)

        # Wallpaper with faint stripes, wainscot, floorboards
        wall = mix((70, 40, 34), palette.dim, 0.3)
        s[:, :] = wall
        s[:, (xs % 8) < 3] = wall * 0.86
        wy = G - max(2, int(h * 0.16))
        _rect(s, 0, wy, w, G, mix((58, 34, 22), palette.dim, 0.15))
        s[wy:G, (xs % 24) == 0] *= 0.7
        _rect(s, 0, wy, w, wy + 1, mix((96, 60, 38), palette.highlight, 0.1))
        floor = mix((92, 56, 32), palette.dim, 0.15)
        _rect(s, 0, G, w, h, floor)
        for y in range(G, h):
            off = (y - G) * 37
            s[y, ((xs + off) % 41) == 0] = floor * 0.6
        if G < h:
            s[G, :] = floor * 1.25

        # Window: night sky, moon, snowy rooftops, frame, sill, curtains
        wx0, wy0, wx1, wy1 = self._win
        self._glass = np.zeros((h, w), dtype=bool)
        if wx1 > wx0 + 2 and wy1 > wy0 + 2:
            f = (np.arange(wy0, wy1, dtype=np.float32) - wy0) / max(1, wy1 - wy0)
            top, bot = (
                mix((2, 4, 18), palette.secondary, 0.06),
                mix((14, 22, 58), palette.secondary, 0.1),
            )
            s[wy0:wy1, wx0:wx1] = (top * (1 - f[:, None]) + bot * f[:, None])[:, None, :]
            mx, my = int(wx0 + (wx1 - wx0) * 0.72), int(wy0 + (wy1 - wy0) * 0.25)
            g = np.arange(-4, 5)
            d = np.sqrt(g[:, None] ** 2 + g[None, :] ** 2)
            for (yy, xx), dd in np.ndenumerate(d):
                py, px = my + yy - 4, mx + xx - 4
                if wy0 <= py < wy1 and wx0 <= px < wx1:
                    if dd <= 2.6:
                        s[py, px] = (235, 235, 210)
                    elif dd <= 4.4:
                        s[py, px] += (40, 40, 50)
            roof = wy1 - 3 - 3 * (np.sin(np.arange(wx0, wx1) * 0.21) > 0.2)
            for i, x in enumerate(range(wx0, wx1)):
                _rect(s, x, roof[i], x + 1, wy1, (200, 210, 235))
            self._glass[wy0:wy1, wx0:wx1] = True
            frame_col = mix((150, 110, 76), palette.highlight, 0.1)
            mxc = (wx0 + wx1) // 2
            for x0, x1 in ((wx0 - 2, wx0), (wx1, wx1 + 2), (mxc, mxc + 1)):
                _rect(s, x0, wy0 - 2, x1, wy1 + 1, frame_col)
                self._glass[max(0, wy0 - 2) : wy1 + 1, max(0, x0) : max(0, x1)] = False
            my_ = (wy0 + wy1) // 2
            _rect(s, wx0, wy0 - 2, wx1, wy0, frame_col)
            _rect(s, wx0, my_, wx1, my_ + 1, frame_col)
            self._glass[max(0, wy0 - 2) : wy0, wx0:wx1] = False
            self._glass[my_ : my_ + 1, wx0:wx1] = False
            _rect(s, wx0 - 4, wy1 + 1, wx1 + 4, wy1 + 3, frame_col * 1.1)
            curtain = mix((150, 30, 38), palette.accent, 0.3)
            cw = max(3, (wx1 - wx0) // 6)
            for c0 in (wx0 - cw - 1, wx1 - 1):
                for x in range(c0, c0 + cw + 2):
                    shade = 0.75 + 0.25 * math.sin(x * 1.3)
                    _rect(s, x, max(0, wy0 - 4), x + 1, wy1 + 6, curtain * shade)
                    self._glass[:, x : x + 1][max(0, wy0 - 4) : wy1 + 6] = False
            _rect(s, wx0 - cw - 4, max(0, wy0 - 5), wx1 + cw + 4, max(0, wy0 - 3), (60, 44, 30))

        # Armchair, side-on, facing the fire
        c0, c1 = self._chair
        chair = mix((110, 30, 36), palette.primary, 0.25)
        if c1 > c0 + 6:
            cy0, seat, arm = int(h * 0.4), int(h * 0.7), int(h * 0.6)
            # Wing back with a rounded top, leaning slightly away from the fire
            for y in range(cy0, seat):
                inset = 2 if y == cy0 else (1 if y == cy0 + 1 else 0)
                lean = (seat - y) // 8
                _rect(s, c0 + inset - lean, y, c0 + 7 - inset - lean, y + 1, chair * 0.8)
                _rect(s, c0 + 6 - inset - lean, y, c0 + 7 - lean, y + 1, chair * 1.05)
            _rect(s, c0, seat, c1, G - 3, chair * 0.85)  # base
            _rect(s, c0 + 6, seat - 2, c1 - 4, seat, chair * 1.1)  # cushion
            _rect(s, c0 + 6, seat - 2, c1 - 4, seat - 1, chair * 1.3)
            # Rolled arm
            _rect(s, c1 - 6, arm + 1, c1, G - 3, chair * 0.95)
            _rect(s, c1 - 7, arm, c1 + 1, arm + 2, chair * 1.15)
            _rect(s, c1 - 6, arm - 1, c1, arm, chair * 1.3)
            _rect(s, c0, G - 4, c1, G - 3, chair * 0.6)
            for lx in (c0 + 1, c1 - 2):
                _rect(s, lx, G - 3, lx + 1, G, (40, 24, 16))

        # Chimney breast: bricks
        bx0, bx1, m0 = self._bx0, self._bx1, self._m0
        brick = mix((128, 52, 38), palette.primary, 0.12)
        mortar = mix((70, 54, 48), palette.dim, 0.2)
        if bx1 > bx0:
            sub = np.empty((G, bx1 - bx0, 3), dtype=np.float32)
            sub[:] = brick
            yy, xx = np.mgrid[0:G, 0 : bx1 - bx0]
            row = yy // 4
            joint = (yy % 4 == 3) | (((xx + (row % 2) * 5) % 10) == 0)
            sub *= world.uniform(0.82, 1.08, (G // 4 + 1, (bx1 - bx0) // 10 + 2))[
                row, (xx + (row % 2) * 5) // 10
            ][..., None]
            sub[joint] = mortar
            x0c = max(0, bx0)
            sub = sub[:, x0c - bx0 : min(w, bx1) - bx0]
            s[:G, x0c : min(w, bx1)] = sub
            # Shade the sides for depth
            _rect(s, bx0, 0, bx0 + 2, G, brick * 0.55)
            _rect(s, bx1 - 2, 0, bx1, G, brick * 0.55)

        # Firebox: sooty interior with a stone surround and hearth slab
        fx0, fx1, fy0, fy1 = self._fx0, self._fx1, self._fy0, self._fy1
        stone = mix((120, 112, 104), palette.dim, 0.2)
        _rect(s, fx0 - 3, fy0 - 3, fx1 + 3, G, stone)
        _rect(s, fx0 - 3, fy0 - 3, fx1 + 3, fy0 - 2, stone * 1.25)
        soot = np.array([14, 9, 8], dtype=np.float32)
        _rect(s, fx0, fy0, fx1, G, soot)
        for y in range(fy0, G):  # back wall bricks, barely visible
            if (y - fy0) % 4 == 3:
                _rect(s, fx0 + 3, y, fx1 - 3, y + 1, soot * 1.8)
        _rect(s, bx0 - 6, G - 1, bx1 + 6, G + 2, stone * 0.9)
        _rect(s, bx0 - 6, G - 1, bx1 + 6, G, stone * 1.2)
        # Andirons
        for ax in (fx0 + 4, fx1 - 6):
            _rect(s, ax, fy1 - 5, ax + 2, fy1, (30, 28, 30))
            _rect(s, ax, fy1 - 6, ax + 2, fy1 - 5, (90, 80, 70))

        # Mantel shelf
        wood = mix((110, 66, 36), palette.highlight, 0.08)
        _rect(s, bx0 - 6, m0, bx1 + 6, m0 + 4, wood)
        _rect(s, bx0 - 6, m0, bx1 + 6, m0 + 1, wood * 1.35)
        _rect(s, bx0 - 6, m0 + 3, bx1 + 6, m0 + 4, wood * 0.6)
        # Garland on the mantel
        green = mix((26, 80, 34), palette.secondary, 0.1)
        for x in range(bx0 - 5, bx1 + 6):
            bump = 1 + int(1.5 + 1.5 * math.sin(x * 0.8))
            _rect(s, x, m0 - bump, x + 1, m0, green * (0.8 + 0.2 * math.sin(x * 2.1)))
            sag = int(2.5 + 2.5 * abs(math.sin((x - bx0) * math.pi / max(1, (bx1 - bx0) / 3))))
            _rect(s, x, m0 + 4, x + 1, m0 + 4 + sag // 2 + 1, green * 0.8)
        # Candles at the mantel ends
        self._candles = []
        for cxn in (bx0 + 4, bx1 - 6):
            ch = 6
            _rect(s, cxn, m0 - ch, cxn + 2, m0 - 1, (236, 226, 200))
            _rect(s, cxn - 1, m0 - 2, cxn + 3, m0, (180, 150, 60))
            self._candles.append((cxn, m0 - ch - 1))
        # Wreath on the breast
        wcx, wcy = int(self._cx), max(5, m0 // 2 - 1)
        rr = max(2, min(7, m0 // 2 - 2))
        g = np.arange(-rr - 1, rr + 2)
        d = np.sqrt(g[:, None] ** 2 + g[None, :] ** 2)
        for (iy, ix), dd in np.ndenumerate(d):
            px, py = wcx + ix - rr - 1, wcy + iy - rr - 1
            if 0 <= px < w and 0 <= py < h and rr - 2.2 <= dd <= rr + 0.6:
                n = world.rand()
                s[py, px] = (210, 30, 40) if n < 0.12 else green * (0.8 + 0.5 * n)
        _rect(
            s, wcx - 2, wcy + rr - 1, wcx + 3, wcy + rr + 1, mix((210, 30, 40), palette.accent, 0.2)
        )

        # Ceiling swags of greenery
        for x in np.flatnonzero(self._swag_on):
            y = int(self._swag_y[x])
            shade = 0.75 + 0.25 * math.sin(x * 1.9)
            _rect(s, x, y - 1, x + 1, y + 2, green * shade)
            if x % 3 == 0:
                _rect(s, x, y + 2, x + 1, y + 3, green * 0.6)

        # Rug in front of the hearth
        rug = mix((120, 34, 40), palette.accent, 0.3)
        r0, r1 = int(self._cx - (bx1 - bx0) * 0.55), int(self._cx + (bx1 - bx0) * 0.55)
        _rect(s, r0, G + 2, r1, h, rug)
        _rect(s, r0 + 2, G + 3, r1 - 2, h, rug * 0.75)
        _rect(s, r0 + 4, G + 4, r1 - 4, h, rug)

        # Christmas tree: tiered cone, trunk, pot, baubles, presents
        tcx, tt, tb, hw = self._tree_cx, self._tree_top, self._tree_base, self._tree_hw
        tgreen = mix((24, 96, 46), palette.secondary, 0.15)
        tiers = 4
        for y in range(tt, tb):
            fy = (y - tt) / max(1, tb - tt)
            tier_f = (fy * tiers) % 1.0
            half = hw * (0.25 + 0.75 * fy) * (0.55 + 0.45 * tier_f)
            xa, xb = int(tcx - half), int(tcx + half) + 1
            _rect(s, xa, y, xb, y + 1, tgreen)
            if xb > xa:
                s[y, max(0, xa) : min(w, xa + 2)] = tgreen * 0.6
                s[y, max(0, int(tcx)) : min(w, xb)] *= 0.85
        _rect(s, tcx - 2, tb, tcx + 2, G - 2, (70, 40, 20))
        _rect(s, tcx - 5, G - 4, tcx + 5, G, mix((150, 40, 40), palette.accent, 0.2))
        for i in range(10):
            fy = world.uniform(0.2, 0.9)
            y = int(tt + fy * (tb - tt))
            x = int(tcx + world.uniform(-1, 1) * hw * fy * 0.7)
            _rect(s, x, y, x + 2, y + 2, ((220, 190, 60), (200, 40, 60), (180, 190, 220))[i % 3])
        gifts = [
            (-hw - 10, 7, 6, (200, 40, 50)),
            (hw + 2, 9, 5, (50, 140, 80)),
            (hw + 12, 6, 8, (60, 90, 200)),
        ]
        for ox, gw, gh, col in gifts:
            gx = int(tcx + ox)
            col = mix(col, palette.primary, 0.2)
            _rect(s, gx, G - gh, gx + gw, G, col)
            _rect(s, gx + gw // 2, G - gh, gx + gw // 2 + 1, G, (240, 210, 90))
            _rect(s, gx, G - gh + 2, gx + gw, G - gh + 3, (240, 210, 90))

        self._scene = s

        # Lighting: ambient room level plus a warm firelight falloff from the hearth
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        fcx, fcy = self._cx, (self._fy0 + self._fy1) / 2
        dist = np.sqrt(
            ((xx - fcx) / max(1.0, w * 0.28)) ** 2 + ((yy - fcy) / max(1.0, h * 1.2)) ** 2
        )
        light = np.exp(-dist * 2.2)
        amb = np.where(self._glass, 1.0, 0.32).astype(np.float32)
        light = np.where(self._glass, 0.0, light)
        warm = np.array([1.0, 0.72, 0.42], dtype=np.float32)
        self._amb = amb[..., None]
        self._light = (light[..., None] * warm).astype(np.float32)
        self._tl_cols = (
            _TREE_LIGHTS * 0.75
            + np.array(
                [
                    palette.primary,
                    palette.secondary,
                    palette.accent,
                    palette.highlight,
                    palette.primary,
                ],
                dtype=np.float32,
            )
            * 0.25
        )
        self._st_cols = {
            "R": [
                mix((200, 30, 40), palette.accent, 0.2),
                mix((40, 140, 70), palette.secondary, 0.2),
            ],
            "W": np.array([235, 235, 240], dtype=np.float32),
            "S": np.array([250, 210, 80], dtype=np.float32),
        }
        self._stock_spr = []
        for variant in range(2):
            ys, xs_, cs = [], [], []
            for y, row in enumerate(_STOCKING):
                for x, ch in enumerate(row):
                    if ch == ".":
                        continue
                    col = self._st_cols[ch][variant] if ch == "R" else self._st_cols[ch]
                    ys.append(y)
                    xs_.append(x)
                    cs.append(col * (0.8 if x == 0 else 1.0))
            self._stock_spr.append((np.array(ys), np.array(xs_), np.array(cs, dtype=np.float32)))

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

    def _update_particles(self, dt: float) -> None:
        alive = self._p_life > 0
        if not alive.any():
            return
        k = self._p_kind[alive]
        drag = 1.0 - np.minimum(1.0, _DRAG[k] * dt)
        wob = np.sin(self._time * 9 + np.flatnonzero(alive)) * 14 * (k == _SPARK)
        self._p_vx[alive] = self._p_vx[alive] * drag + wob * dt
        self._p_vy[alive] = self._p_vy[alive] * drag + _GRAVITY[k] * dt
        self._p_x[alive] += self._p_vx[alive] * dt
        self._p_y[alive] += self._p_vy[alive] * dt
        self._p_life[alive] -= dt
        # Embers land and rest on the hearth; sparks vanish up the chimney
        hearth = self._G - 1
        landed = alive & (self._p_kind == _EMBER) & (self._p_y >= hearth)
        self._p_y[landed] = hearth
        self._p_vy[landed] = 0
        self._p_vx[landed] *= 0.85
        gone = alive & (self._p_kind == _SPARK) & (self._p_y < self._fy0 - 1)
        self._p_life[gone] = 0

    def _draw_particles(self, frame: np.ndarray) -> None:
        idx = np.flatnonzero(self._p_life > 0)
        if not len(idx):
            return
        h, w = self._h, self._w
        a = self._p_life[idx] / self._p_max[idx]
        x = self._p_x[idx].astype(np.int32)
        y = self._p_y[idx].astype(np.int32)
        m = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        if not m.any():
            return
        kind = self._p_kind[idx[m]]
        flick = 0.7 + 0.3 * np.sin(self._time * 17 + idx[m] * 2.3)
        col = ramp_lut(_SPARK_RAMP, a[m] * np.where(kind == _EMBER, 0.85, 1.0) * flick)
        np.add.at(frame, (y[m], x[m]), col)

    # ------------------------------------------------------------- simulation

    def _step_fire(self) -> None:
        rng = self._rng
        heat = self._heat
        fh, fw = heat.shape
        inten = 1.0 + 0.45 * self._flare
        flick = 0.75 + 0.35 * rng.rand(fw).astype(np.float32)
        heat[-1] = np.clip(self._src_profile * flick * inten, 0, 1)
        xs = np.arange(fw)
        sway = int(round(math.sin(self._time * 0.7) * 0.6))
        off = rng.randint(-1, 2, (fh - 1, fw)) + sway
        cols = np.clip(xs[None, :] + off, 0, fw - 1)
        rows = np.arange(1, fh)[:, None]
        decay = rng.rand(fh - 1, fw).astype(np.float32) * (2.6 / fh) / inten
        heat[:-1] = np.maximum(0, heat[rows, cols] - decay)

    def _step_cat(self, dt: float) -> None:
        rng = self._rng
        self._cat_timer -= dt
        st = self._cat_state
        if st == "away" and self._cat_timer <= 0:
            self._cat_state, self._cat_x = "in", float(self._w + 4)
        elif st == "in":
            self._cat_x -= 24 * dt
            if self._cat_x <= self._cat_spot:
                self._cat_x = self._cat_spot
                self._cat_state, self._cat_timer = "sit", float(rng.uniform(12, 22))
        elif st == "sit" and self._cat_timer <= 0:
            self._cat_state = "out"
        elif st == "out":
            self._cat_x += 26 * dt
            if self._cat_x > self._w + 4:
                self._cat_state, self._cat_timer = "away", float(rng.uniform(15, 35))
        if self._blink > 0:
            self._blink -= dt
        elif rng.rand() < dt * 0.3:
            self._blink = 0.15

    def _step(self, dt: float) -> None:
        self._time += dt
        rng = self._rng

        self._fire_acc = min(self._fire_acc + dt * self._FIRE_HZ, 4.0)
        while self._fire_acc >= 1.0:
            self._fire_acc -= 1.0
            self._step_fire()

        # Crackle: flare, spark burst, embers popping onto the hearth
        self._pop_timer -= dt
        fx0, fx1 = self._fx0, self._fx1
        if self._pop_timer <= 0:
            self._pop_timer = float(rng.uniform(*self._POP_GAP))
            self._flare = 1.0
            px = float(rng.uniform(fx0 + (fx1 - fx0) * 0.25, fx0 + (fx1 - fx0) * 0.75))
            py = float(self._fy1 - 5)
            n = 26
            ang = rng.uniform(-math.pi * 0.9, -math.pi * 0.1, n)
            sp = rng.uniform(15, 60, n)
            self._emit(px, py, np.cos(ang) * sp, np.sin(ang) * sp, rng.uniform(0.6, 1.5, n), _SPARK)
            ne = int(rng.randint(1, 4))
            d = np.where(rng.rand(ne) < 0.5, -1, 1)
            self._emit(
                px,
                py,
                d * rng.uniform(20, 45, ne),
                rng.uniform(-50, -30, ne),
                rng.uniform(2.5, 4.5, ne),
                _EMBER,
            )
        # Ambient sparks drifting up
        if rng.rand() < dt * 6:
            x = float(rng.uniform(fx0 + 4, max(fx0 + 5, fx1 - 4)))
            self._emit(
                x,
                self._fy1 - 4,
                rng.uniform(-8, 8, 1),
                rng.uniform(-30, -12, 1),
                rng.uniform(0.5, 1.2, 1),
                _SPARK,
            )
        self._flare *= math.exp(-dt * 1.8)

        # Firelight follows the fire's heat, smoothed
        target = float(self._heat[-8:].mean()) * 2.4 + 0.35 * self._flare
        self._intensity += (target - self._intensity) * min(1.0, dt * 10)

        # Window snow
        wx0, wy0, wx1, wy1 = self._win
        self._sn_y += self._sn_v * dt
        self._sn_x += np.sin(self._time * 0.8 + self._sn_ph) * 4 * dt
        over = self._sn_y >= wy1
        self._sn_y[over] -= max(1, wy1 - wy0)
        self._sn_x = wx0 + (self._sn_x - wx0) % max(1, wx1 - wx0)

        self._step_cat(dt)
        self._update_particles(dt)

    # ----------------------------------------------------------------- render

    def _draw_snow(self, frame: np.ndarray) -> None:
        h, w = self._h, self._w
        x = self._sn_x.astype(np.int32)
        y = self._sn_y.astype(np.int32)
        m = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        x, y = x[m], y[m]
        g = self._glass[y, x]
        frame[y[g], x[g]] = (215, 225, 245)

    def _draw_stockings(self, frame: np.ndarray) -> None:
        h, w = self._h, self._w
        top = self._m0 + 4
        for sx, ph, variant in self._stockings:
            ys, xs, cs = self._stock_spr[variant]
            sway = math.sin(self._time * 1.1 + ph) * 1.2 + self._flare * 0.6 * math.sin(
                self._time * 7
            )
            px = sx + xs + np.round(sway * ys / len(_STOCKING)).astype(np.int32)
            py = top + ys
            m = (px >= 0) & (px < w) & (py >= 0) & (py < h)
            frame[py[m], px[m]] = cs[m]

    def _draw_cat(self, frame: np.ndarray) -> None:
        if self._cat_state == "away":
            return
        h, w, G = self._h, self._w, self._G
        body = np.array([20, 16, 18], dtype=np.float32)
        rim = np.array([150, 80, 34], dtype=np.float32) * min(1.2, self._intensity)
        eye = body if self._blink > 0 else np.array([120, 230, 90], dtype=np.float32)
        if self._cat_state == "sit":
            ys, xs, ks = self._cat_sit
            swish = int(self._time * 1.4) % 2
            tail = np.array(_CAT_TAIL[swish])
            ys = np.concatenate([ys, tail[:, 1]])
            xs = np.concatenate([xs, tail[:, 0]])
            ks = np.concatenate([ks, np.zeros(len(tail), dtype=ks.dtype)])
            oy = G + 2 - len(_CAT_SIT)
        else:
            frames = self._cat_walk_l if self._cat_state == "in" else self._cat_walk_r
            ys, xs, ks = frames[int(self._time * 8) % 2]
            oy = G + 2 - len(_CAT_WALK[0])
        px = int(self._cat_x) + xs
        py = oy + ys
        m = (px >= 0) & (px < w) & (py >= 0) & (py < h)
        cols = np.where((ks == 1)[:, None], eye, np.where((ks == 2)[:, None], rim, body))
        frame[py[m], px[m]] = cols[m]

    def _draw_fire(self, frame: np.ndarray) -> None:
        fy0, fx0 = self._fy0, self._fx0
        heat = self._heat
        fh, fw = heat.shape
        y1, x1 = min(self._h, fy0 + fh), min(self._w, fx0 + fw)
        if y1 <= max(0, fy0) or x1 <= max(0, fx0):
            return
        hy0, hx0 = max(0, -fy0), max(0, -fx0)
        sub = heat[hy0 : y1 - fy0, hx0 : x1 - fx0]
        col = ramp_lut(_FIRE_RAMP, sub.ravel()).reshape(sub.shape + (3,))
        region = frame[max(0, fy0) : y1, max(0, fx0) : x1]
        region += col

        # Logs over the flames' base, with glowing embers along their tops
        t = self._time
        for lx0, lx1, ly, th in self._logs:
            ax, bx = int(fx0 + lx0), int(fx0 + lx1)
            ay = fy0 + int(ly)
            _rect(frame, ax, ay, bx, ay + th, (52, 30, 18))
            _rect(frame, ax, ay, bx, ay + 1, (82, 46, 24))
            _rect(frame, ax, ay, ax + 2, ay + th, (150, 90, 40))
            _rect(frame, bx - 2, ay, bx, ay + th, (150, 90, 40))
        ex = fx0 + self._ember_x
        ey = fy0 + self._ember_y
        m = (ex >= 0) & (ex < self._w) & (ey >= 0) & (ey < self._h)
        pulse = 0.5 + 0.5 * np.sin(t * 2.3 + self._ember_ph[m])
        frame[ey[m], ex[m]] += np.array([255, 90, 15], dtype=np.float32)[None, :] * (
            0.4 + 0.6 * pulse[:, None]
        )

    def _draw_emissive(self, frame: np.ndarray) -> None:
        h, w, t = self._h, self._w, self._time
        # Tree lights and star
        if len(self._tl):
            x = self._tl[:, 0].astype(np.int32)
            y = self._tl[:, 1].astype(np.int32)
            b = 0.5 + 0.8 * (0.5 + 0.5 * np.sin(t * 1.7 + self._tl_ph)) ** 2
            m = (x >= 0) & (x < w) & (y >= 0) & (y < h)
            col = self._tl_cols[self._tl_ci] * b[:, None]
            for ox, oy, k in ((0, 0, 1.0), (-1, 0, 0.35), (1, 0, 0.35), (0, 1, 0.3), (0, -1, 0.3)):
                px, py = x + ox, y + oy
                mm = m & (px >= 0) & (px < w) & (py >= 0) & (py < h)
                np.add.at(frame, (py[mm], px[mm]), col[mm] * k)
        sx, sy = int(self._tree_cx), self._tree_top - 1
        for ox, oy in ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)):
            if 0 <= sx + ox < w and 0 <= sy + oy < h:
                frame[sy + oy, sx + ox] = (255, 230, 120)
        add_kernel(frame, self._glow_star, sx, sy, 0.5 + 0.15 * math.sin(t * 2))

        # Ceiling swag lights
        if len(self._sl_x):
            b = 0.35 + 0.65 * (0.5 + 0.5 * np.sin(t * 2.0 + self._sl_ph)) ** 2
            col = self._tl_cols[self._sl_ci] * b[:, None]
            y = self._sl_y
            m = (y >= 0) & (y < h)
            np.add.at(frame, (y[m], self._sl_x[m]), col[m])
            m2 = (y + 1 >= 0) & (y + 1 < h)
            np.add.at(frame, (y[m2] + 1, self._sl_x[m2]), col[m2] * 0.4)

        # Garland lights
        gx = self._gl_x
        gy = self._m0 - 1 - (np.arange(len(gx)) % 2)
        b = 0.4 + 0.6 * (0.5 + 0.5 * np.sin(t * 2.2 + self._gl_ph))
        m = (gx >= 0) & (gx < w) & (gy >= 0) & (gy < h)
        frame[gy[m], gx[m]] += np.array([255, 200, 120], dtype=np.float32) * b[m, None]

        # Candle flames
        for i, (cx, cy) in enumerate(self._candles):
            fl = 0.8 + 0.2 * math.sin(t * 13 + i * 2.1) * math.sin(t * 7.3 + i)
            if 0 <= cx < w and 1 <= cy < h:
                frame[cy, cx : cx + 2] += np.array([255, 200, 90], dtype=np.float32) * fl
                frame[cy - 1, cx + (int(t * 5 + i) % 2)] += (
                    np.array([255, 150, 50], dtype=np.float32) * fl
                )
            add_kernel(frame, self._glow_candle, cx, cy, 0.35 * fl)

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
        frame = self._scene.copy()
        self._draw_snow(frame)
        self._draw_stockings(frame)
        self._draw_cat(frame)
        frame *= self._amb + self._light * (0.75 * self._intensity)
        self._draw_fire(frame)
        self._draw_emissive(frame)
        self._draw_particles(frame)
        return np.clip(frame, 0, 255).astype(np.uint8)


fireplace = _FireplaceEffect()
