from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import ramp_lut

# ---------------------------------------------------------------------------
# Toys that pop out of the crackers (char grids; "." is transparent)
# ---------------------------------------------------------------------------

_TOYS: list[tuple[list[str], dict[str, tuple[int, int, int]]]] = [
    (  # wrapped gift
        [
            "..b...b..",
            "...b.b...",
            "RRRRYRRRR",
            "RRRRYRRRR",
            "YYYYYYYYY",
            "RRRRYRRRR",
            "RRRRYRRRR",
            "rrrrYrrrr",
        ],
        {"R": (215, 35, 45), "r": (150, 20, 30), "Y": (250, 205, 70), "b": (250, 205, 70)},
    ),
    (  # spinning top
        [
            "....h....",
            "....h....",
            ".RRRRRRR.",
            "RYYYYYYYR",
            ".RRRRRRR.",
            "..YYYYY..",
            "...RRR...",
            "....R....",
        ],
        {"h": (150, 100, 50), "R": (220, 40, 40), "Y": (250, 210, 60)},
    ),
    (  # whistle
        [
            "..........",
            ".SSSSSSS..",
            "SWWWWWWSSS",
            "SWWWWWWS.S",
            ".SSSSSSSSS",
            "......SS..",
        ],
        {"S": (150, 156, 172), "W": (225, 230, 240)},
    ),
    (  # ring with gem
        [
            "...GG...",
            "..GBBG..",
            "..YYYY..",
            ".Y....Y.",
            "Y......Y",
            "Y......Y",
            ".Y....Y.",
            "..YYYY..",
        ],
        {"G": (180, 220, 255), "B": (60, 110, 240), "Y": (245, 195, 60)},
    ),
    (  # fortune fish
        [
            "......RR...",
            "...RRRRRR.R",
            ".RRRRRRRRRR",
            "RReRRRRRRR.",
            ".RRRRRRRRRR",
            "...RRRRRR.R",
        ],
        {"R": (230, 40, 50), "e": (20, 10, 10)},
    ),
    (  # rubber duck
        [
            "...YYY...",
            "..YYeYO..",
            "..YYYYOO.",
            "Y..YYY...",
            "YYYYYYYY.",
            "YYYYYYYYY",
            ".YYYYYYY.",
        ],
        {"Y": (250, 215, 50), "e": (20, 20, 20), "O": (245, 130, 30)},
    ),
    (  # dice
        [
            "WWWWWWW",
            "WkWWWWW",
            "WWWWWWW",
            "WWWkWWW",
            "WWWWWWW",
            "WWWWWkW",
            "WWWWWWW",
        ],
        {"W": (240, 240, 245), "k": (30, 30, 40)},
    ),
    (  # tiny car
        [
            "...BBBB....",
            "..BccBcB...",
            "RRRRRRRRRRR",
            "RRRRRRRRRRY",
            ".kk....kk..",
        ],
        {
            "R": (220, 35, 40),
            "B": (180, 25, 30),
            "c": (150, 210, 240),
            "k": (25, 25, 30),
            "Y": (255, 230, 120),
        },
    ),
    (  # bauble
        [
            "...gg...",
            "..gggg..",
            ".BBBBBB.",
            "BBWBBBBB",
            "BWBBBBBB",
            "BBBBBBBB",
            ".BBBBBB.",
            "..BBBB..",
        ],
        {"g": (220, 180, 60), "B": (40, 160, 90), "W": (220, 255, 230)},
    ),
]

_FOILS = [
    (200, 25, 35),
    (22, 140, 62),
    (225, 172, 42),
    (32, 82, 205),
    (132, 42, 172),
    (178, 182, 198),
    (228, 70, 140),
]
_PATTERN_COLS = [(250, 212, 92), (245, 245, 250), (200, 25, 35), (22, 140, 62), (190, 195, 210)]
_GOLD = np.array([245, 200, 80], dtype=np.float32)
_PAPER = np.array([238, 232, 214], dtype=np.float32)

_CONFETTI = np.array(
    [
        [255, 60, 60],
        [60, 220, 90],
        [70, 140, 255],
        [255, 210, 50],
        [255, 100, 220],
        [245, 245, 255],
        [255, 150, 40],
    ],
    dtype=np.float32,
)
_SPARK_RAMP = np.array(
    [[0, 0, 0], [140, 70, 10], [255, 170, 50], [255, 230, 140], [255, 255, 240]],
    dtype=np.float32,
)
_SPARK, _CONF = 0, 1


def _compile_rgba(art: list[str], colors: dict[str, tuple[int, int, int]]):
    hgt, wid = len(art), max(len(r) for r in art)
    img = np.zeros((hgt, wid, 3), dtype=np.float32)
    alpha = np.zeros((hgt, wid), dtype=bool)
    for y, row in enumerate(art):
        for x, ch in enumerate(row):
            if ch in colors:
                img[y, x] = colors[ch]
                alpha[y, x] = True
    return img, alpha


def _draw_rotated(
    frame: np.ndarray,
    img: np.ndarray,
    alpha: np.ndarray,
    pivot: tuple[float, float],
    pos: tuple[float, float],
    theta: float,
) -> None:
    """Draw a sprite rotated by theta about pivot (sprite coords) placed at pos (screen)."""
    h, w = frame.shape[:2]
    hs, ws = alpha.shape
    px, py = pivot
    reach = math.ceil(math.hypot(max(px, ws - px), max(py, hs - py))) + 1
    x0 = max(0, int(pos[0]) - reach)
    x1 = min(w, int(pos[0]) + reach + 1)
    y0 = max(0, int(pos[1]) - reach)
    y1 = min(h, int(pos[1]) + reach + 1)
    if x1 <= x0 or y1 <= y0:
        return
    dx = np.arange(x0, x1, dtype=np.float32)[None, :] + 0.5 - pos[0]
    dy = np.arange(y0, y1, dtype=np.float32)[:, None] + 0.5 - pos[1]
    c, s = math.cos(theta), math.sin(theta)
    sx = np.floor(c * dx + s * dy + px).astype(np.int32)
    sy = np.floor(-s * dx + c * dy + py).astype(np.int32)
    ok = (sx >= 0) & (sx < ws) & (sy >= 0) & (sy < hs)
    sx = np.where(ok, sx, 0)
    sy = np.where(ok, sy, 0)
    ok &= alpha[sy, sx]
    if not ok.any():
        return
    region = frame[y0:y1, x0:x1]
    region[ok] = img[sy[ok], sx[ok]]


def _build_cracker(rng: np.random.RandomState):
    """Render a cracker and split it into two torn halves.

    Returns (left, right, split_x, height, width) where each half is
    (img, alpha, pivot) in a shared canvas.
    """
    end_len = int(rng.randint(22, 31))
    waist_len = int(rng.randint(5, 8))
    body_len = int(rng.randint(78, 112))
    r_body = float(rng.uniform(7.5, 10.0))
    r_waist = float(rng.uniform(2.5, 3.8))
    r_end = r_body + float(rng.uniform(0.5, 2.5))
    total = 2 * (end_len + waist_len) + body_len
    hs = int(2 * math.ceil(r_end) + 3)
    ws = total + 2
    cy = (hs - 1) / 2.0

    # Radius profile along the cracker (left half, then mirrored)
    x = np.arange(ws, dtype=np.float32) - 1.0
    m = np.minimum(x, total - 1 - x)  # distance from nearest end
    r = np.full(ws, r_body, dtype=np.float32)
    r[m < end_len] = r_end
    flare = (m >= end_len - 6) & (m < end_len)
    r[flare] = r_end + (r_waist - r_end) * (m[flare] - (end_len - 6)) / 6.0
    waist = (m >= end_len) & (m < end_len + waist_len)
    r[waist] = r_waist
    rise = (m >= end_len + waist_len) & (m < end_len + waist_len + 3)
    r[rise] = r_waist + (r_body - r_waist) * (m[rise] - (end_len + waist_len) + 1) / 3.0
    r[(x < 0) | (x >= total)] = 0

    X = np.arange(ws)[None, :].repeat(hs, axis=0)
    Y = np.arange(hs)[:, None].repeat(ws, axis=1).astype(np.float32)
    v = (Y - cy) / np.maximum(r[X], 0.1)
    inside = np.abs(Y - cy) <= r[X] + 0.35

    foil_i = rng.randint(len(_FOILS))
    foil = np.array(_FOILS[foil_i], dtype=np.float32)
    end_i = foil_i if rng.random() < 0.6 else rng.randint(len(_FOILS))
    end_col = np.array(_FOILS[end_i], dtype=np.float32)
    pat_choices = [c for c in _PATTERN_COLS if np.abs(np.array(c) - foil).sum() > 120]
    pat = np.array(pat_choices[rng.randint(len(pat_choices))], dtype=np.float32)

    base = np.empty((hs, ws, 3), dtype=np.float32)
    base[:] = foil
    mX = m[X]
    is_end = mX < end_len
    base[is_end] = end_col

    # Body decoration
    body_x0 = 1 + end_len + waist_len
    body_x1 = body_x0 + body_len
    in_body = (X >= body_x0) & (X < body_x1)
    style = rng.randint(4)
    if style == 0:  # diagonal stripes
        stripe = ((X + Y.astype(np.int64) * 1) // 4) % 3 == 0
        base[in_body & stripe] = pat
    elif style == 1:  # stars on a grid
        gx = (X - body_x0) % 12
        gy = (Y.astype(np.int64) + ((X - body_x0) // 12) % 2 * 3) % 6
        star = ((gx == 6) & (np.abs(gy - 3) <= 1)) | ((gy == 3) & (np.abs(gx - 6) <= 1))
        base[in_body & star] = pat
    elif style == 2:  # polka dots
        gx = (X - body_x0) % 8 - 4
        gy = (Y.astype(np.int64) + ((X - body_x0) // 8) % 2 * 3) % 6 - 3
        base[in_body & (gx * gx + gy * gy <= 2)] = pat
    else:  # central band with holly
        mid = (body_x0 + body_x1) // 2
        band = in_body & (np.abs(X - mid) <= 6)
        base[band] = _GOLD
        for lx, ly in ((mid - 3, cy - 1), (mid + 3, cy - 1)):
            leaf = ((X - lx) / 2.6) ** 2 + ((Y - ly) / 1.4) ** 2 <= 1.0
            base[leaf] = (30, 130, 50)
        for bx, by in ((mid - 1, cy + 1), (mid + 1, cy + 1), (mid, cy + 2)):
            base[(X == bx) & (np.abs(Y - by) < 0.6)] = (225, 30, 40)

    # Gold trims at the body ends and around the end tubes
    trim = ((X >= body_x0) & (X < body_x0 + 2)) | ((X >= body_x1 - 2) & (X < body_x1))
    trim |= (mX >= 6) & (mX < 8)
    base[trim] = _GOLD

    # Cylindrical foil shading with a specular streak
    vv = np.clip(v, -1, 1)
    diffuse = 0.45 + 0.65 * np.sqrt(np.maximum(0.0, 1 - vv * vv))
    spec = np.exp(-(((vv + 0.42) / 0.2) ** 2)) * 0.65
    img = base * diffuse[..., None]
    img = img * (1 - spec[..., None]) + 255.0 * spec[..., None]
    # Crimp creases in the waist
    crease = waist[X] & ((X % 2) == 0)
    img[crease] *= 0.62

    # Zig-zag fringe on the open ends
    tooth = (Y.astype(np.int64) % 4).astype(np.float32)
    fringe = mX < tooth
    inside &= ~fringe

    # Jagged tear somewhere along the body
    split = int(body_x0 + body_len / 2 + rng.uniform(-14, 14))
    tear = split + np.array([0, 1, 2, 1], dtype=np.int64)[Y.astype(np.int64) % 4]
    left = inside & (X < tear)
    right = inside & (X >= tear)
    clean = np.clip(img, 0, 255).astype(np.float32)
    torn = clean.copy()
    torn[left & (X == tear - 1)] = _PAPER
    torn[right & (X == tear)] = _PAPER * 0.9

    halves = []
    for mask in (left, right):
        ys, xs = np.nonzero(mask)
        pivot = (float(xs.mean()) + 0.5, float(ys.mean()) + 0.5)
        halves.append((torn, mask, pivot, clean))
    return halves[0], halves[1], split + 1.0, hs, ws


def _ease_out_back(t: float) -> float:
    c1 = 1.4
    c3 = c1 + 1
    return 1 + c3 * (t - 1) ** 3 + c1 * (t - 1) ** 2


class _CrackersEffect(Effect):
    name = "crackers"
    default_palette = "sunset"
    tags = ("festive", "energetic")

    _N_SLOTS = 3
    _GRAVITY = 150.0
    _MAX_PARTICLES = 600

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._rng = np.random.RandomState(1224)
        self._toys = []
        for art, colors in _TOYS:
            img, alpha = _compile_rgba(art, colors)
            self._toys.append(
                (img.repeat(2, axis=0).repeat(2, axis=1), alpha.repeat(2, axis=0).repeat(2, axis=1))
            )
        self._slots = []
        for i in range(self._N_SLOTS):
            slot = {"cx": w * (i + 0.5) / self._N_SLOTS, "state": "wait", "timer": 0.4 + i * 1.3}
            self._slots.append(slot)
        self._flashes: list[list[float]] = []
        self._bg_key: tuple | None = None
        self._time = 0.0

        n = self._MAX_PARTICLES
        self._p_x = np.zeros(n, dtype=np.float32)
        self._p_y = np.zeros(n, dtype=np.float32)
        self._p_vx = np.zeros(n, dtype=np.float32)
        self._p_vy = np.zeros(n, dtype=np.float32)
        self._p_life = np.zeros(n, dtype=np.float32)
        self._p_max = np.ones(n, dtype=np.float32)
        self._p_kind = np.zeros(n, dtype=np.int32)
        self._p_col = np.zeros((n, 3), dtype=np.float32)
        self._p_ph = np.zeros(n, dtype=np.float32)
        self._p_cursor = 0

        r = np.arange(-20, 21, dtype=np.float32)
        d = np.sqrt(r[:, None] ** 2 + r[None, :] ** 2)
        self._flash_kernel = (np.exp(-d / 6.0) * (d <= 20))[..., None] * np.array(
            [255, 230, 180], dtype=np.float32
        )

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent)
        if key == self._bg_key:
            return
        self._bg_key = key
        w, h = self._w, self._h
        rng = np.random.RandomState(77)

        def mix(base, col) -> np.ndarray:
            return np.array(base, dtype=np.float32) * 0.8 + np.array(col, dtype=np.float32) * 0.2

        top = mix((24, 6, 14), palette.dim)
        bottom = mix((52, 12, 22), palette.primary) * 0.8
        f = (np.arange(h, dtype=np.float32) / (h - 1))[:, None, None]
        bg = np.repeat(top * (1 - f) + bottom * f, w * 2, axis=1)

        # Soft out-of-focus fairy lights
        yy = np.arange(h, dtype=np.float32)[:, None]
        cols = [
            mix(c, palette.accent)
            for c in ((255, 190, 90), (255, 80, 60), (90, 200, 120), (255, 220, 150))
        ]
        for _ in range(60):
            cx, cyy = rng.uniform(0, w * 2), rng.uniform(-4, h + 4)
            rad = rng.uniform(3, 9)
            # Only touch a window around the light; columns wrap so the strip tiles
            reach = int(rad) + 16
            span = np.arange(int(cx) - reach, int(cx) + reach + 1)
            d = np.sqrt((span[None, :] - cx) ** 2 + (yy - cyy) ** 2)
            disc = np.clip(rad + 0.5 - d, 0, 1) * 0.55 + np.exp(-np.maximum(d - rad, 0) / 3) * 0.15
            col = cols[rng.randint(len(cols))] * rng.uniform(0.12, 0.3)
            bg[:, span % (w * 2)] += disc[..., None] * col
        vignette = 1 - 0.35 * np.abs(np.arange(h, dtype=np.float32) / (h - 1) - 0.5)[:, None, None]
        bg *= vignette
        self._bg = np.ascontiguousarray(np.concatenate([bg, bg[:, :w]], axis=1)).astype(np.float32)

    # -------------------------------------------------------------- particles

    def _emit(self, x, y, vx, vy, life, kind, col=None) -> None:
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
        if col is not None:
            self._p_col[idx] = col
        self._p_ph[idx] = self._rng.uniform(0, math.tau, n)

    def _pop(self, x: float, y: float) -> None:
        rng = self._rng
        self._flashes.append([x, y, 0.0, rng.uniform(0, math.tau), float(rng.randint(9, 14))])
        n = 26
        ang = rng.uniform(0, math.tau, n)
        sp = rng.uniform(30, 160, n)
        self._emit(x, y, np.cos(ang) * sp, np.sin(ang) * sp * 0.7, rng.uniform(0.2, 0.6, n), _SPARK)
        n = 40
        ang = rng.uniform(math.pi * 1.1, math.pi * 1.9, n)  # mostly upwards
        sp = rng.uniform(40, 120, n)
        self._emit(
            x + rng.uniform(-2, 2, n),
            y + rng.uniform(-2, 2, n),
            np.cos(ang) * sp,
            np.sin(ang) * sp,
            rng.uniform(1.6, 3.0, n),
            _CONF,
            _CONFETTI[rng.randint(0, len(_CONFETTI), n)],
        )

    def _update_particles(self, dt: float) -> None:
        alive = self._p_life > 0
        if not alive.any():
            return
        conf = alive & (self._p_kind == _CONF)
        spark = alive & (self._p_kind == _SPARK)
        self._p_vx[spark] *= 1 - min(1.0, 3.0 * dt)
        self._p_vy[spark] = self._p_vy[spark] * (1 - min(1.0, 3.0 * dt)) + 30 * dt
        # Confetti: heavy drag, flutter sideways, slow settle
        self._p_vx[conf] *= 1 - min(1.0, 2.4 * dt)
        self._p_vy[conf] = self._p_vy[conf] * (1 - min(1.0, 2.4 * dt)) + 70 * dt
        flutter = np.sin(self._time * 9 + self._p_ph[conf]) * 14
        self._p_x[conf] += flutter * dt
        self._p_x[alive] += self._p_vx[alive] * dt
        self._p_y[alive] += self._p_vy[alive] * dt
        self._p_life[alive] -= dt

    def _draw_particles(self, frame: np.ndarray) -> None:
        h, w = self._h, self._w
        alive = np.flatnonzero(self._p_life > 0)
        if not len(alive):
            return
        x = self._p_x[alive].astype(np.int32)
        y = self._p_y[alive].astype(np.int32)
        m = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        idx, x, y = alive[m], x[m], y[m]
        a = self._p_life[idx] / self._p_max[idx]
        conf = self._p_kind[idx] == _CONF
        if conf.any():
            flip = 0.35 + 0.65 * np.abs(np.cos(self._time * 11 + self._p_ph[idx[conf]]))
            fade = np.clip(a[conf] * 3, 0, 1)
            col = self._p_col[idx[conf]] * (flip * fade)[:, None]
            frame[y[conf], x[conf]] = col
        sp = ~conf
        if sp.any():
            np.add.at(frame, (y[sp], x[sp]), ramp_lut(_SPARK_RAMP, a[sp]))

    # ------------------------------------------------------------------ slots

    def _new_cracker(self, slot: dict) -> None:
        rng = self._rng
        left, right, split, hs, ws = _build_cracker(rng)
        slot.update(
            {
                "state": "enter",
                "timer": 0.0,
                "left": left,
                "right": right,
                "split": split,
                "hs": hs,
                "ws": ws,
                "hold": float(rng.uniform(0.4, 1.1)),
                "tug_len": float(rng.uniform(1.4, 2.6)),
                "tug_freq": float(rng.uniform(1.8, 3.0)),
                "cx": self._w * (self._slots.index(slot) + 0.5) / self._N_SLOTS
                + float(rng.uniform(-30, 30)),
                "cy": self._h / 2 + float(rng.uniform(-3, 3)),
                "toy": int(rng.randint(len(self._toys))),
            }
        )

    def _half_positions(self, slot: dict, t_state: float) -> tuple:
        """Screen positions and angles of both halves while still joined."""
        ox = slot["cx"] - slot["ws"] / 2
        oy = slot["cy"] - slot["hs"] / 2
        gap = 0.0
        tilt = 0.0
        sway = 0.0
        shake = (0.0, 0.0)
        if slot["state"] == "enter":
            k = min(1.0, t_state / 0.6)
            oy += (_ease_out_back(k) - 1) * (self._h * 0.9)
        elif slot["state"] == "tug":
            p = t_state / slot["tug_len"]
            pull = abs(math.sin(math.pi * t_state * slot["tug_freq"])) ** 3
            gap = (0.6 + 3.2 * p) * pull
            tilt = 0.05 * p * math.sin(t_state * 7.0)
            sway = 4.0 * math.sin(t_state * 2 * math.pi * 0.6)
            if p > 0.6:
                amp = (p - 0.6) * 3
                shake = (self._rng.uniform(-amp, amp), self._rng.uniform(-amp, amp) * 0.6)
        lp, rp = slot["left"][2], slot["right"][2]
        lpos = (ox + lp[0] - gap / 2 + sway + shake[0], oy + lp[1] + shake[1])
        rpos = (ox + rp[0] + gap / 2 + sway - shake[0], oy + rp[1] - shake[1])
        return lpos, rpos, tilt, gap, (ox + slot["split"] + sway, oy + slot["hs"] / 2)

    def _step_slot(self, slot: dict, dt: float) -> None:
        rng = self._rng
        slot["timer"] += dt if slot["state"] != "wait" else -dt
        state = slot["state"]
        if state == "wait":
            if slot["timer"] <= 0:
                self._new_cracker(slot)
        elif state == "enter" and slot["timer"] >= 0.6:
            slot["state"], slot["timer"] = "hold", 0.0
        elif state == "hold" and slot["timer"] >= slot["hold"]:
            slot["state"], slot["timer"] = "tug", 0.0
        elif state == "tug" and slot["timer"] >= slot["tug_len"]:
            lpos, rpos, _, _, mid = self._half_positions(slot, slot["timer"])
            slot["state"], slot["timer"] = "fly", 0.0
            slot["lp"] = list(lpos)
            slot["rp"] = list(rpos)
            slot["lv"] = [-float(rng.uniform(150, 240)), -float(rng.uniform(20, 70))]
            slot["rv"] = [float(rng.uniform(150, 240)), -float(rng.uniform(20, 70))]
            slot["la"] = 0.0
            slot["ra"] = 0.0
            slot["lw"] = -float(rng.uniform(2.0, 6.0))
            slot["rw"] = float(rng.uniform(2.0, 6.0))
            slot["toy_p"] = [mid[0], mid[1]]
            slot["toy_v"] = [float(rng.uniform(-25, 25)), -float(rng.uniform(60, 90))]
            slot["toy_a"] = 0.0
            slot["toy_w"] = float(rng.uniform(3, 8) * rng.choice([-1, 1]))
            self._pop(mid[0], mid[1])
        elif state == "fly":
            g = self._GRAVITY
            for p, v, a, wkey in (("lp", "lv", "la", "lw"), ("rp", "rv", "ra", "rw")):
                slot[v][1] += g * dt
                slot[p][0] += slot[v][0] * dt
                slot[p][1] += slot[v][1] * dt
                slot[a] += slot[wkey] * dt
            slot["toy_v"][1] += g * 0.85 * dt
            slot["toy_p"][0] += slot["toy_v"][0] * dt
            slot["toy_p"][1] += slot["toy_v"][1] * dt
            slot["toy_a"] += slot["toy_w"] * dt
            if rng.random() < 0.4:
                self._emit(slot["toy_p"][0], slot["toy_p"][1], 0.0, 5.0, 0.4, _SPARK)
            off = (
                slot["toy_p"][1] > self._h + 12
                and (slot["lp"][0] < -60 or slot["lp"][1] > self._h + 40)
                and (slot["rp"][0] > self._w + 60 or slot["rp"][1] > self._h + 40)
            )
            if off or slot["timer"] > 4.0:
                slot["state"] = "wait"
                slot["timer"] = float(rng.uniform(0.3, 1.6))

    def _step(self, dt: float) -> None:
        self._time += dt
        for slot in self._slots:
            self._step_slot(slot, dt)
        for f in self._flashes:
            f[2] += dt
        self._flashes = [f for f in self._flashes if f[2] < 0.45]
        self._update_particles(dt)

    # ---------------------------------------------------------------- render

    def _draw_slot(self, frame: np.ndarray, slot: dict) -> None:
        state = slot["state"]
        if state == "wait":
            return
        (limg, lmask, lpiv, lclean), (rimg, rmask, rpiv, rclean) = slot["left"], slot["right"]
        if state == "fly":
            _draw_rotated(frame, limg, lmask, lpiv, tuple(slot["lp"]), slot["la"])
            _draw_rotated(frame, rimg, rmask, rpiv, tuple(slot["rp"]), slot["ra"])
            timg, tmask = self._toys[slot["toy"]]
            th, tw = tmask.shape
            _draw_rotated(frame, timg, tmask, (tw / 2, th / 2), tuple(slot["toy_p"]), slot["toy_a"])
            return
        lpos, rpos, tilt, gap, mid = self._half_positions(slot, slot["timer"])
        if gap > 0.5:
            # The paper snap strip stretched across the gap
            y = int(mid[1])
            x0 = int(mid[0] - gap / 2) - 1
            x1 = int(mid[0] + gap / 2) + 2
            if 0 <= y < self._h:
                xs = slice(max(0, x0), min(self._w, x1))
                frame[y, xs] = _PAPER
        # Until the halves start to part, the tear is hidden
        joined = gap < 0.5
        _draw_rotated(frame, lclean if joined else limg, lmask, lpiv, lpos, -tilt)
        _draw_rotated(frame, rclean if joined else rimg, rmask, rpiv, rpos, tilt)

    def _draw_flashes(self, frame: np.ndarray) -> None:
        h, w = self._h, self._w
        k = self._flash_kernel
        r = k.shape[0] // 2
        ray_col = np.array([255, 240, 190], dtype=np.float32)
        for x, y, age, rot, n_rays in self._flashes:
            fade = max(0.0, 1 - age / 0.45)
            cx, cy = int(x), int(y)
            x0, y0 = cx - r, cy - r
            fx0, fy0, fx1, fy1 = (
                max(0, x0),
                max(0, y0),
                min(w, x0 + 2 * r + 1),
                min(h, y0 + 2 * r + 1),
            )
            if fx1 > fx0 and fy1 > fy0:
                frame[fy0:fy1, fx0:fx1] += (
                    k[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0] * (fade**1.5) * 1.4
                )
            length = 6 + 34 * min(1.0, age / 0.15)
            inner = 4 + 30 * max(0.0, (age - 0.1) / 0.35)
            for i in range(int(n_rays)):
                a = rot + i * math.tau / n_rays
                ca, sa = math.cos(a), math.sin(a)
                ln = length * (1.0 if i % 2 == 0 else 0.6)
                for d in np.arange(inner, max(inner, ln), 0.7):
                    px, py = int(x + ca * d), int(y + sa * d * 0.75)
                    if 0 <= px < w and 0 <= py < h:
                        frame[py, px] += ray_col * fade * (1 - d / (ln + 1)) * 0.9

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

        s0 = int(self._time * 4) % (w * 2)
        frame = self._bg[:, s0 : s0 + w].copy()
        # Flying pieces of one slot should pass in front of quieter neighbours
        order = sorted(self._slots, key=lambda s: s["state"] == "fly")
        for slot in order:
            self._draw_slot(frame, slot)
        self._draw_particles(frame)
        self._draw_flashes(frame)
        return np.clip(frame, 0, 255).astype(np.uint8)


crackers = _CrackersEffect()
