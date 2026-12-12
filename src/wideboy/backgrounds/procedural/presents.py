from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import ramp_lut

# Camera pitch: looking slightly down so the tops of the boxes show
_PITCH = 0.5
_COS_P, _SIN_P = math.cos(_PITCH), math.sin(_PITCH)
_VIEW = np.array([0.0, _SIN_P, _COS_P])  # towards the viewer
_LIGHT = np.array([-0.45, 0.8, 0.55])
_LIGHT /= np.linalg.norm(_LIGHT)

# (paper, pattern, ribbon)
_WRAPS = [
    ((200, 28, 40), (250, 230, 200), (245, 200, 80)),  # red / cream, gold ribbon
    ((24, 120, 60), (220, 40, 40), (245, 245, 250)),  # green / red, white ribbon
    ((30, 70, 170), (235, 235, 250), (220, 40, 50)),  # blue / white, red ribbon
    ((240, 240, 245), (210, 30, 40), (30, 140, 70)),  # white / red, green ribbon
    ((235, 180, 50), (255, 240, 180), (190, 20, 40)),  # gold, red ribbon
    ((120, 40, 150), (245, 200, 90), (245, 200, 90)),  # purple, gold
    ((20, 150, 160), (240, 245, 250), (240, 245, 250)),  # teal, silver
    ((210, 60, 120), (255, 220, 235), (250, 240, 250)),  # pink
]

# Particle kinds
_SPARK, _PUFF = 0, 1
_ADDITIVE = np.array([True, False])
_GRAVITY = np.array([25.0, -4.0], dtype=np.float32)
_DRAG = np.array([1.8, 3.5], dtype=np.float32)
_SPARK_RAMP = np.array(
    [[40, 20, 6], [200, 120, 30], [255, 210, 90], [255, 250, 220]],
    dtype=np.float32,
)

_BULB_COLS = [(255, 60, 50), (60, 220, 90), (255, 200, 60), (70, 130, 255), (255, 240, 220)]


def _rot(yaw: float, roll: float) -> np.ndarray:
    cy, sy = math.cos(yaw), math.sin(yaw)
    cr, sr = math.cos(roll), math.sin(roll)
    ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    rz = np.array([[cr, -sr, 0], [sr, cr, 0], [0, 0, 1]])
    return rz @ ry


def _proj(p: np.ndarray) -> tuple[float, float]:
    """World (x right, y up, z to viewer) -> screen offset (x right, y down)."""
    return float(p[0]), float(-(p[1] * _COS_P - p[2] * _SIN_P))


def _glow_kernel(radius: int, color, falloff: float) -> np.ndarray:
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


def _render_box(g: dict, scale: float = 1.0):
    """Rasterise a wrapped box to an (img, mask, ox, oy) patch.

    (ox, oy) is the patch position of the box centre. Each visible face is
    inverse-mapped so wrapping-paper patterns and ribbons follow the faces.
    """
    sq = g["sq"]
    half = np.array(
        [
            g["bw"] * 0.5 * (1 + sq * 0.5) * scale,
            g["bh"] * 0.5 * (1 - sq) * scale,
            g["bd"] * 0.5 * (1 + sq * 0.5) * scale,
        ]
    )
    rot = _rot(g["yaw"], g["roll"])
    reach = int(math.ceil(float(np.linalg.norm(half)))) + 2
    bow_extra = int(math.ceil(half[0] * 0.5)) + 3
    size_x = 2 * reach + 1
    size_y = 2 * reach + 1 + bow_extra
    ox, oy = reach + 0.5, reach + bow_extra + 0.5
    px = np.arange(size_x, dtype=np.float32)[None, :] + 0.5 - ox
    py = np.arange(size_y, dtype=np.float32)[:, None] + 0.5 - oy
    img = np.zeros((size_y, size_x, 3), dtype=np.float32)
    mask = np.zeros((size_y, size_x), dtype=bool)

    paper = np.array(g["paper"], dtype=np.float32)
    pat = np.array(g["pattern"], dtype=np.float32)
    ribbon = np.array(g["ribbon"], dtype=np.float32)
    style = g["style"]
    rib_w = max(1.6, 0.16 * min(half[0], half[2]) * 2)
    top_visible = False

    for axis in range(3):
        b, c = [a for a in range(3) if a != axis]
        for sign in (-1.0, 1.0):
            n_world = rot[:, axis] * sign
            facing = float(n_world @ _VIEW)
            if facing <= 0.05:
                continue
            if axis == 1 and sign > 0:
                top_visible = True
            centre = rot[:, axis] * sign * half[axis]
            e1 = rot[:, b] * 2 * half[b]
            e2 = rot[:, c] * 2 * half[c]
            o = centre - e1 / 2 - e2 / 2
            ox2, oy2 = _proj(o)
            ax, ay = _proj(e1)
            bx, by = _proj(e2)
            det = ax * by - ay * bx
            if abs(det) < 0.3:
                continue
            dx = px - ox2
            dy = py - oy2
            u = (dx * by - dy * bx) / det
            v = (ax * dy - ay * dx) / det
            inside = (u >= 0) & (u < 1) & (v >= 0) & (v < 1)
            if not inside.any():
                continue
            la, lb = 2 * half[b], 2 * half[c]
            a_ = u * la
            b_ = v * lb
            # Wrapping-paper pattern in face units
            if style == 1:
                on = ((a_ + b_) % 5.0) < 2.0
            elif style == 2:
                on = ((a_ % 4.0) < 1.3) & ((b_ % 4.0) < 1.3)
            elif style == 3:
                on = ((a_ // 3 + b_ // 3) % 2) == 0
            elif style == 4:
                on = (b_ % 4.0) < 1.5
            else:
                on = np.zeros_like(inside)
            col = np.where(on[..., None], pat, paper)
            # Ribbons: around the vertical sides, crossed on top and bottom
            rib = np.zeros_like(inside)
            for ax_i, coord, length in ((b, a_, la), (c, b_, lb)):
                if ax_i == 1:
                    continue  # ribbons run vertically on the sides, crossed on top
                rib |= np.abs(coord - length / 2) < rib_w / 2
            col = np.where(rib[..., None], ribbon * 1.05, col)
            shade = 0.42 + 0.62 * max(0.0, float(n_world @ _LIGHT))
            # Darken the outer pixel ring so the edges read
            edge = (a_ < 0.9) | (a_ > la - 0.9) | (b_ < 0.9) | (b_ > lb - 0.9)
            k = np.where(edge, shade * 0.72, shade)[..., None]
            img[inside] = (col * k)[inside]
            mask |= inside

    if top_visible and g["bow"]:
        tcx, tcy = _proj(rot[:, 1] * half[1])
        side = rot[:, 0] * half[0] * 0.38
        rx = max(1.6, half[0] * 0.3)
        ry = rx * 0.72
        for s in (-1.0, 1.0):
            lx, ly = _proj(rot[:, 1] * half[1] + side * s)
            cx, cy = lx, ly - ry * 0.7
            d = ((px - cx) / rx) ** 2 + ((py - cy) / ry) ** 2
            loop = d <= 1.0
            hole = d <= 0.25
            img[loop] = ribbon * np.where(hole, 0.55, 1.0)[loop][:, None]
            img[loop & (py < cy - ry * 0.3)] *= 1.15
            mask |= loop
        knot = ((px - tcx) ** 2 + (py - (tcy - 1.0)) ** 2) <= max(1.0, rx * 0.45) ** 2
        img[knot] = ribbon * 0.85
        mask |= knot
    np.clip(img, 0, 255, out=img)
    return img, mask, ox, oy


class _PresentsEffect(Effect):
    name = "presents"
    default_palette = "ocean"
    tags = ("festive", "calm")

    _MAX_GIFTS = 34
    _MAX_PARTICLES = 500
    _GIFT_GRAVITY = 95.0
    _TERMINAL = 75.0
    _N_DUST = 110

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        world = np.random.RandomState(1225)

        # Fairy-light swags hanging along the top edge
        self._bulbs: list[tuple[int, int, int, float]] = []
        n_swags = max(1, w // 128)
        span = w / n_swags
        wire = []
        for s in range(n_swags):
            x0 = s * span
            sag = h * 0.12
            for x in range(int(x0), int(x0 + span)):
                f = (x - x0) / span
                wire.append((x, int(1 + sag * 4 * f * (1 - f))))
            n_b = int(span // 21)
            for i in range(n_b):
                f = (i + 0.5) / n_b
                bx = x0 + f * span
                by = 1 + sag * 4 * f * (1 - f) + 2
                ci = (s * 3 + i) % len(_BULB_COLS)
                self._bulbs.append((int(bx), int(by), ci, world.uniform(0, math.tau)))
        self._wire = (
            np.array([p[1] for p in wire], dtype=np.int32),
            np.array([p[0] for p in wire], dtype=np.int32),
        )
        self._glows = [_glow_kernel(7, c, 2.4) for c in _BULB_COLS]

        # Floor glints
        self._glints = [
            (int(world.randint(0, w)), int(world.randint(h - 4, h)), world.uniform(0, math.tau))
            for _ in range(40)
        ]

        self._rng = np.random.RandomState(2512)
        rng = self._rng
        self._time = 0.0
        self._gifts: list[dict] = []
        self._spawn_timer = 0.3
        self._flash = 0.0

        self._dx = rng.uniform(0, w, self._N_DUST).astype(np.float32)
        self._dy = rng.uniform(0, h, self._N_DUST).astype(np.float32)
        self._dv = rng.uniform(2.0, 6.0, self._N_DUST).astype(np.float32)
        self._dph = rng.uniform(0, math.tau, self._N_DUST).astype(np.float32)

        n = self._MAX_PARTICLES
        self._p_x = np.zeros(n, dtype=np.float32)
        self._p_y = np.zeros(n, dtype=np.float32)
        self._p_vx = np.zeros(n, dtype=np.float32)
        self._p_vy = np.zeros(n, dtype=np.float32)
        self._p_life = np.zeros(n, dtype=np.float32)
        self._p_max = np.ones(n, dtype=np.float32)
        self._p_kind = np.zeros(n, dtype=np.int32)
        self._p_cursor = 0
        self._bg_key = None

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w

        def mix(base, col) -> np.ndarray:
            return np.array(base, dtype=np.float32) * 0.8 + np.array(col, dtype=np.float32) * 0.2

        top = mix((4, 6, 20), palette.dim)
        mid = mix((14, 20, 50), palette.primary) * 0.8
        f = (np.arange(h, dtype=np.float32) / (h - 1))[:, None, None]
        bg = np.repeat(top * (1 - f) + mid * f, w, axis=1)

        # Warm glow from behind the pile
        xx = np.arange(w, dtype=np.float32)[None, :, None]
        for cx in (w * 0.2, w * 0.55, w * 0.85):
            pool = np.exp(-(((xx - cx) / (w * 0.12)) ** 2)) * f**3
            bg += pool * mix((90, 50, 30), palette.secondary) * 0.35

        # Snowy floor with a soft lit edge
        snow = mix((150, 170, 205), palette.highlight)
        floor_top = h - 6
        for y in range(floor_top, h):
            k = (y - floor_top) / max(1, h - 1 - floor_top)
            bg[y] = snow * (0.55 - 0.2 * k)
        bg[floor_top] = snow * 0.75
        ys, xs = self._wire
        m = (ys >= 0) & (ys < h)
        bg[ys[m], xs[m]] = mix((30, 40, 30), palette.dim)
        self._bg = bg.astype(np.float32)
        self._glint_col = mix((255, 255, 255), palette.highlight)
        self._dust_col = mix((200, 215, 255), palette.highlight)
        self._puff_col = snow * 1.1
        self._bulb_tint = [
            np.clip(np.array(c, dtype=np.float32) * 0.85 + np.array(palette.accent) * 0.15, 0, 255)
            for c in _BULB_COLS
        ]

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

    def _burst(self, x, y, n, kind, speed, life, spread_x=1.0, vy_bias=0.0) -> None:
        rng = self._rng
        ang = rng.uniform(0, math.tau, n)
        sp = rng.uniform(speed * 0.2, speed, n)
        self._emit(
            x + rng.uniform(-spread_x, spread_x, n),
            y + rng.uniform(-1, 1, n),
            np.cos(ang) * sp,
            np.sin(ang) * sp * 0.6 + vy_bias,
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
        self._p_x[alive] += self._p_vx[alive] * dt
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
        if not m.any():
            return
        if additive:
            np.add.at(frame, (y[m], x[m]), ramp_lut(_SPARK_RAMP, a[m]))
        else:
            alpha = (0.7 * a[m])[:, None]
            frame[y[m], x[m]] = frame[y[m], x[m]] * (1 - alpha) + self._puff_col * alpha

    # ------------------------------------------------------------------ gifts

    def _half_width(self, g: dict) -> float:
        cy, sy = abs(math.cos(g["yaw"])), abs(math.sin(g["yaw"]))
        return 0.5 * (g["bw"] * cy + g["bd"] * sy)

    def _floor(self, g: dict) -> float:
        # Base of the box sits so its front-bottom edge is just above the bottom row
        return self._h - 2.0 - g["bd"] * 0.5 * _SIN_P

    def _top(self, g: dict) -> float:
        return g["y"] - g["bh"] * 0.5 * (1 - g["sq"]) * _COS_P

    def _support(
        self, x: float, hw: float, floor: float, exclude: dict | None, base: float = -1e9
    ) -> float:
        """Screen y of the highest resting surface under [x - hw, x + hw].

        Only surfaces at or below ``base`` (the gift's own bottom) count, so a
        gift can never rest on something above it.
        """
        s = floor
        lo, hi = x - hw * 0.8, x + hw * 0.8
        for o in self._gifts:
            if o is exclude or o["state"] not in ("rest", "land"):
                continue
            ohw = o["hw"] * 0.85
            if o["x"] + ohw <= lo or o["x"] - ohw >= hi:
                continue
            top = self._top(o)
            if top >= base - 2.0:
                s = min(s, top)
        return s

    def _spawn(self) -> None:
        rng = self._rng
        w, h = self._w, self._h
        bw = float(rng.uniform(15, 32))
        g = {
            "bw": bw,
            "bh": float(rng.uniform(11, 21)),
            "bd": float(rng.uniform(11, min(22, bw + 2))),
            "yaw": float(rng.uniform(0, math.tau)),
            "spin": float(rng.uniform(0.5, 1.3) * rng.choice([-1, 1])),
            "roll": 0.0,
            "roll_amp": float(rng.uniform(0.15, 0.4)),
            "roll_ph": float(rng.uniform(0, math.tau)),
            "sq": 0.0,
            "sqv": 0.0,
            "vy": float(rng.uniform(10, 25)),
            "state": "fall",
            "age": 0.0,
            "life": float(rng.uniform(30, 55)),
            "bow": bool(rng.random() < 0.8),
            "style": int(rng.randint(5)),
            "patch": None,
            "pose": None,
        }
        g["paper"], g["pattern"], g["ribbon"] = _WRAPS[rng.randint(len(_WRAPS))]
        g["hw"] = self._half_width(g)
        # Prefer low spots so the pile spreads across the width
        best_x, best_s = None, -1.0
        for _ in range(7):
            x = float(rng.uniform(g["hw"] + 2, w - g["hw"] - 2))
            s = self._support(x, g["hw"], self._floor(g), None)
            s += rng.uniform(0, 6)
            if s > best_s:
                best_x, best_s = x, s
        if best_s < h * 0.5:
            return  # everywhere is piled high; wait for some to pop
        g["x"] = best_x
        g["y"] = -g["bh"] - 6.0
        g["sway"] = float(rng.uniform(0, math.tau))
        self._gifts.append(g)

    def _land(self, g: dict, base_target: float) -> None:
        impact = g["vy"]
        g["y"] = base_target - g["bh"] * 0.5 * _COS_P
        bx, by = g["x"], base_target + g["bd"] * 0.25 * _SIN_P
        n = int(6 + impact * 0.2)
        self._burst(bx, by, n, _PUFF, 22 + impact * 0.25, 0.9, spread_x=g["hw"], vy_bias=-6)
        if impact > 25:
            g["vy"] = -impact * 0.22
            g["sqv"] += impact * 0.018
            g["state"] = "fall"
            g["bounced"] = True
        else:
            g["vy"] = 0.0
            g["state"] = "land"
            g["sqv"] += impact * 0.012
            self._burst(bx, self._top(g), 6, _SPARK, 30, 0.6, spread_x=g["hw"] * 0.6)

    def _pop(self, g: dict) -> None:
        g["state"] = "pop"
        g["age"] = 0.0
        cy = g["y"]
        self._burst(g["x"], cy, 34, _SPARK, 80, 0.9, spread_x=g["hw"] * 0.5, vy_bias=-15)
        self._burst(g["x"], cy, 10, _PUFF, 25, 0.8, spread_x=g["hw"] * 0.6)
        self._flash = min(1.0, self._flash + 0.25)

    # ------------------------------------------------------------- simulation

    def _step(self, dt: float) -> None:
        rng = self._rng
        self._time += dt
        t = self._time

        self._spawn_timer -= dt
        if self._spawn_timer <= 0:
            active = sum(1 for g in self._gifts if g["state"] != "pop")
            if active < self._MAX_GIFTS:
                self._spawn()
            fill = active / self._MAX_GIFTS
            self._spawn_timer = float(rng.uniform(0.4, 0.9) + 1.2 * fill)

        # Resolve bottom-up so a gift rests on ones already settled this step
        self._gifts.sort(key=lambda g: -g["y"])
        keep = []
        for g in self._gifts:
            st = g["state"]
            if st == "pop":
                g["age"] += dt
                if g["age"] < 0.35:
                    keep.append(g)
                continue

            # Squash spring
            if g["sq"] != 0.0 or g["sqv"] != 0.0:
                g["sqv"] += (-320.0 * g["sq"] - 16.0 * g["sqv"]) * dt
                g["sq"] = max(-0.25, min(0.35, g["sq"] + g["sqv"] * dt))
                if abs(g["sq"]) < 0.003 and abs(g["sqv"]) < 0.05:
                    g["sq"] = g["sqv"] = 0.0

            if st == "fall":
                g["vy"] = min(self._TERMINAL, g["vy"] + self._GIFT_GRAVITY * dt)
                g["y"] += g["vy"] * dt
                if not g.get("bounced"):
                    g["x"] += 6.0 * math.cos(t * 1.3 + g["sway"]) * dt
                    g["roll"] = g["roll_amp"] * math.sin(t * 2.2 + g["roll_ph"])
                g["yaw"] += g["spin"] * dt
                g["hw"] = self._half_width(g)
                g["x"] = min(max(g["x"], g["hw"]), self._w - g["hw"])
                prev_base = g["y"] - g["vy"] * dt + g["bh"] * 0.5 * _COS_P
                base = g["y"] + g["bh"] * 0.5 * _COS_P
                target = self._support(g["x"], g["hw"], self._floor(g), g, prev_base)
                if g["vy"] > 0 and base >= target:
                    self._land(g, target)
                keep.append(g)
                continue

            # Landed / resting: wobble out roll and spin, check support
            g["age"] += dt
            g["roll"] *= math.exp(-dt * 9.0)
            g["spin"] *= math.exp(-dt * 6.0)
            g["yaw"] += g["spin"] * dt
            if abs(g["roll"]) < 0.004 and abs(g["spin"]) < 0.03:
                g["roll"] = g["spin"] = 0.0
            g["hw"] = self._half_width(g)
            base = g["y"] + g["bh"] * 0.5 * _COS_P
            target = self._support(g["x"], g["hw"], self._floor(g), g, base)
            if target > base + 0.5:  # support vanished: fall again
                g["state"] = "fall"
                g["vy"] = 0.0
                g["bounced"] = True
            else:
                g["y"] = target - g["bh"] * 0.5 * _COS_P
                moving = g["roll"] != 0.0 or g["spin"] != 0.0 or g["sq"] != 0.0
                g["state"] = "land" if moving else "rest"
                if g["state"] == "rest" and g["age"] > g["life"]:
                    self._pop(g)
            keep.append(g)
        self._gifts = keep

        self._flash *= math.exp(-dt * 5.0)
        self._update_particles(dt)

        w, h = self._w, self._h
        self._dy += self._dv * dt
        self._dx += (2.0 + 2.5 * np.sin(t * 0.7 + self._dph)) * dt
        wrap = self._dy >= h
        self._dy[wrap] -= h
        self._dx[wrap] = rng.uniform(0, w, int(wrap.sum()))

    # ----------------------------------------------------------------- render

    def _blit_gift(self, frame: np.ndarray, g: dict) -> None:
        scale, bright = 1.0, 1.0
        if g["state"] == "pop":
            k = max(0.0, 1.0 - g["age"] / 0.35)
            scale = max(0.05, k * (1 + 0.25 * (1 - k)))
            bright = 1 + 0.8 * (1 - k)
        # Re-render only when the pose has changed enough to show at pixel scale
        pose = (g["yaw"], g["roll"], g["sq"], scale)
        old = g["pose"]
        if (
            g["patch"] is None
            or old is None
            or abs(pose[0] - old[0]) > 0.09
            or abs(pose[1] - old[1]) > 0.05
            or abs(pose[2] - old[2]) > 0.025
            or abs(pose[3] - old[3]) > 0.06
            or (pose != old and g["state"] == "rest")
        ):
            g["patch"] = _render_box(g, scale)
            g["pose"] = pose
        img, mask, ox, oy = g["patch"]
        if bright != 1.0:
            img = img * bright
        h, w = frame.shape[:2]
        ph, pw = mask.shape
        x0 = int(round(g["x"] - ox))
        y0 = int(round(g["y"] - oy))
        fx0, fy0 = max(0, x0), max(0, y0)
        fx1, fy1 = min(w, x0 + pw), min(h, y0 + ph)
        if fx1 <= fx0 or fy1 <= fy0:
            return
        sub = (slice(fy0 - y0, fy1 - y0), slice(fx0 - x0, fx1 - x0))
        np.copyto(frame[fy0:fy1, fx0:fx1], img[sub], where=mask[sub][..., None])

    def _draw_lights(self, frame: np.ndarray) -> None:
        h, w = self._h, self._w
        t = self._time
        for i, (bx, by, ci, ph) in enumerate(self._bulbs):
            chase = 0.5 + 0.5 * math.sin(t * 1.6 - i * 0.55)
            b = 0.35 + 0.65 * chase * (0.85 + 0.15 * math.sin(t * 7.0 + ph))
            _add_kernel(frame, self._glows[ci], bx, by + 1, 0.45 * b)
            if 0 <= by < h and 0 <= bx < w:
                frame[by, bx] = self._bulb_tint[ci] * (0.5 + 0.5 * b) + 60 * b
                if by + 1 < h:
                    frame[by + 1, bx] = self._bulb_tint[ci] * (0.4 + 0.5 * b)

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

        # Floor glints
        for gx, gy, ph in self._glints:
            s = math.sin(self._time * 1.7 + ph)
            if s > 0.85:
                frame[gy, gx] += self._glint_col * (s - 0.85) * 5.0

        self._draw_lights(frame)

        # Background snow dust
        dx = self._dx.astype(np.int32) % w
        dy = self._dy.astype(np.int32) % h
        tw = (0.18 + 0.12 * np.sin(self._time * 2.0 + self._dph))[:, None]
        frame[dy, dx] += tw * self._dust_col

        # Resting gifts first (lowest on screen drawn first), falling ones on top
        settled = [g for g in self._gifts if g["state"] != "fall"]
        falling = [g for g in self._gifts if g["state"] == "fall"]
        for g in sorted(settled, key=lambda g: -g["y"]):
            self._blit_gift(frame, g)
        self._draw_particles(frame, additive=False)
        for g in falling:
            self._blit_gift(frame, g)
        self._draw_particles(frame, additive=True)

        if self._flash > 0.02:
            frame += np.array([255, 230, 180], dtype=np.float32) * (self._flash * 0.12)

        return np.clip(frame, 0, 255).astype(np.uint8)


presents = _PresentsEffect()
