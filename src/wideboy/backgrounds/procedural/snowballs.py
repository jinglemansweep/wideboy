"""Snowball fight: two teams of kids lob snowballs between forts on a winter night.

Each team has two kids crouched behind a crenellated snow fort and one in the open.
Kids crouch to pack a snowball, pop up, aim and throw on solved ballistic arcs across
the whole panel. Balls can hit the fort (chipping it, and the kids patch it back up),
a kid (knocking them flat in a puff of snow) or the snowman in the middle, whose hat
gets knocked flying. Every so often one team stands up together and fires a volley.
"""

from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import compile_sprite, glow_kernel, periodic_noise

# Kid sprites face right. B bobble, H hat, S skin, e eye, M scarf, C coat,
# P trousers, b boots.
_KID_STAND = [
    "..B..",
    ".HHH.",
    "HHHHH",
    ".SSe.",
    ".SSS.",
    "MMMMM",
    "CCCCM",
    "CCCCC",
    "CCCCC",
    ".P.P.",
    ".b.b.",
]
_KID_CROUCH = [
    "..B..",
    ".HHH.",
    "HHHHH",
    ".SSe.",
    "MMMMM",
    "CCCCC",
    "CCCCC",
    "bP.Pb",
]
# Throwing arm offsets (x, y, code) relative to the standing sprite, facing right
_ARM_WINDUP = [(0, 5, "C"), (-1, 4, "C"), (-1, 3, "m"), (-1, 2, "w")]
_ARM_RELEASE = [(4, 5, "C"), (5, 4, "C"), (6, 3, "m")]
_ARM_PACK = [(4, 6, "C"), (5, 7, "m")]

_TEAM_COATS = [
    [(200, 40, 46), (220, 110, 30), (170, 40, 120)],
    [(40, 90, 210), (30, 150, 110), (90, 60, 190)],
]
_HATS = [(240, 200, 60), (235, 235, 240), (60, 190, 90), (230, 70, 70), (80, 140, 240)]
_SKINS = [(240, 196, 160), (200, 150, 110), (150, 100, 70)]
_KID_FIXED = {
    "e": (30, 24, 24),
    "P": (40, 44, 70),
    "b": (36, 26, 22),
    "m": (230, 230, 235),
    "w": (235, 240, 255),
}

# Kid states
_MAKE, _STAND, _WINDUP, _RELEASE, _DUCK, _DOWN, _GETUP = range(7)
_CROUCHED = (_MAKE, _DUCK, _GETUP)


class _SnowballsEffect(Effect):
    name = "snowballs"
    default_palette = "ocean"
    tags = ("festive", "energetic")

    _MAX_PARTICLES = 500
    _MAX_BALLS = 24
    _N_FLAKES = 110
    _VOLLEY_GAP = (12.0, 20.0)
    _FORT_H = 5.0  # wall height; merlons add 2

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        world = np.random.RandomState(1212)
        self._rng = np.random.RandomState(99)
        self._time = 0.0
        self._bg_key = None
        self._grav = max(20.0, h * 1.15)

        # Ground line with a gentle roll; everything stands on it
        G = min(h - 1, max(2, int(round(h * 0.88))))
        roll = periodic_noise(world, max(1, w), [(3, 1.0), (7, 0.6)]) if w > 1 else np.zeros(w)
        self._gy = np.clip(G + np.round(roll).astype(np.int32), 1, h - 1)

        # Forts: per-column current and max wall height
        self._fort_max = np.zeros(w, dtype=np.float32)
        fw = max(6, int(w * 0.06))
        self._forts = []
        for team, x0 in ((0, int(w * 0.11)), (1, int(w * 0.89) - fw)):
            x0 = max(0, x0)
            x1 = min(w, x0 + fw)
            cols = np.arange(x0, x1)
            merlon = ((cols - x0) // 4) % 2 == 0
            self._fort_max[x0:x1] = self._FORT_H + 2.0 * merlon
            self._forts.append((x0, x1))
        self._fort = self._fort_max.copy()

        # Kids: two behind each wall, one in the open further back
        self._kids = []
        for team, (x0, x1) in enumerate(self._forts):
            face = 1 if team == 0 else -1
            span = max(1, x1 - x0)
            if team == 0:
                xs = [x0 + int(span * 0.2), x0 + int(span * 0.62), x0 - 18]
            else:
                xs = [x1 - int(span * 0.2) - 5, x1 - int(span * 0.62) - 5, x1 + 13]
            for i, kx in enumerate(xs):
                cols = {
                    "B": _HATS[(i * 2 + team) % len(_HATS)],
                    "H": _TEAM_COATS[team][(i + 1) % 3],
                    "S": _SKINS[int(world.randint(0, len(_SKINS)))],
                    "M": _HATS[(i + team * 2 + 1) % len(_HATS)],
                    "C": _TEAM_COATS[team][i % 3],
                    **_KID_FIXED,
                }
                self._kids.append(
                    {
                        "team": team,
                        "face": face,
                        "x": int(kx),
                        "cols": cols,
                        "walled": i < 2,
                        "state": _MAKE,
                        "timer": float(world.uniform(0.3, 2.5)),
                        "target": None,
                    }
                )
        self._compile_kids()

        # Snowman in the middle
        self._sm_x = int(w * 0.5)
        self._sm_base = int(self._gy[min(w - 1, max(0, self._sm_x))]) if w else 0
        self._hat = {"on": True, "x": 0.0, "y": 0.0, "vx": 0.0, "vy": 0.0, "timer": 0.0}

        self._balls: list[dict] = []
        self._volley_timer = 6.0
        self._shake = 0.0

        # Ambient snow (two depths) and ground sparkles
        n = self._N_FLAKES
        self._fx = world.uniform(0, max(1, w), n).astype(np.float32)
        self._fy = world.uniform(0, max(1, h), n).astype(np.float32)
        self._fnear = world.rand(n) < 0.3
        self._fv = np.where(self._fnear, world.uniform(9, 14, n), world.uniform(4, 7, n)).astype(
            np.float32
        )
        self._fph = world.uniform(0, math.tau, n).astype(np.float32)
        ns = max(1, w // 10)
        self._sp_x = world.randint(0, max(1, w), ns)
        self._sp_y = np.clip(self._gy[self._sp_x] + world.randint(0, 6, ns), 0, h - 1)
        self._sp_ph = world.uniform(0, math.tau, ns).astype(np.float32)

        m = self._MAX_PARTICLES
        self._p_x = np.zeros(m, dtype=np.float32)
        self._p_y = np.zeros(m, dtype=np.float32)
        self._p_vx = np.zeros(m, dtype=np.float32)
        self._p_vy = np.zeros(m, dtype=np.float32)
        self._p_life = np.zeros(m, dtype=np.float32)
        self._p_max = np.ones(m, dtype=np.float32)
        self._p_cursor = 0

    def _compile_kids(self) -> None:
        for k in self._kids:
            right = k["face"] > 0

            def art(a, right=right):
                return a if right else [row[::-1] for row in a]

            cols = k["cols"]
            down = ["".join(r) for r in np.rot90(np.array([list(r) for r in _KID_STAND]), 1)]
            k["spr"] = {
                "stand": compile_sprite(art(_KID_STAND), cols),
                "crouch": compile_sprite(art(_KID_CROUCH), cols),
                "down": compile_sprite(down if right else [r[::-1] for r in down], cols),
            }
            arms = {}
            for name, pts in (
                ("windup", _ARM_WINDUP),
                ("release", _ARM_RELEASE),
                ("pack", _ARM_PACK),
            ):
                xs = np.array([p[0] if right else 4 - p[0] for p in pts], dtype=np.int32)
                ys = np.array([p[1] for p in pts], dtype=np.int32)
                cs = np.array([cols[p[2]] for p in pts], dtype=np.float32)
                arms[name] = (ys, xs, cs)
            k["arms"] = arms

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w
        world = np.random.RandomState(4242)

        def mix(base, col, k=0.2) -> np.ndarray:
            return np.array(base, dtype=np.float32) * (1 - k) + np.array(col, dtype=np.float32) * k

        ys = np.arange(h, dtype=np.float32)[:, None]
        xs = np.arange(w)
        f = (ys / max(1, h - 1))[..., None]
        top = mix((4, 6, 24), palette.dim, 0.25)
        bot = mix((44, 40, 96), palette.secondary, 0.2)
        bg = np.broadcast_to(top * (1 - f) + bot * f, (h, w, 3)).astype(np.float32).copy()
        for _ in range(max(1, w // 12)):  # stars
            sx, sy = world.randint(0, max(1, w)), world.randint(0, max(1, int(h * 0.4)))
            bg[sy, sx] += world.uniform(40, 120)

        gy = self._gy.astype(np.float32)
        # Far snowy hills, then two rows of pines
        hills = gy - max(4.0, h * 0.2) + periodic_noise(world, max(1, w), [(4, 3.0), (11, 1.5)])
        depth = ys - hills[None, :]
        hm = depth >= 0
        hill_col = mix((70, 82, 130), palette.secondary, 0.15)
        bg[hm] = (hill_col * (1 - 0.3 * np.clip(depth / 8, 0, 1))[..., None])[hm]
        bg[(depth >= 0) & (depth < 1)] = hill_col * 1.3

        def pine(cx, base, ht, col, snow):
            for y in range(int(base - ht), int(base)):
                fy = (y - (base - ht)) / max(1, ht)
                half = 0.5 + fy * ht * 0.32 * (0.6 + 0.4 * ((fy * 3) % 1))
                xa, xb = int(cx - half), int(cx + half) + 1
                if 0 <= y < h and xb > 0 and xa < w:
                    bg[y, max(0, xa) : min(w, xb)] = col
                    if (fy * 3) % 1 < 0.2:
                        bg[y, max(0, xa) : min(w, xb)] = snow
            ty = int(base)
            if 0 <= ty < h and 0 <= int(cx) < w:
                bg[max(0, ty - 1) : min(h, ty + 2), int(cx)] = col * 0.6

        far_col, far_snow = (
            mix((22, 44, 56), palette.dim, 0.2),
            mix((90, 104, 140), palette.secondary, 0.1),
        )
        for cx in np.arange(world.uniform(0, 12), w, 13.0):
            ht = world.uniform(h * 0.14, h * 0.26)
            pine(
                cx + world.uniform(-4, 4),
                hills[min(w - 1, int(max(0, cx)))] + 2,
                ht,
                far_col,
                far_snow,
            )
        near_col, near_snow = (
            mix((16, 50, 40), palette.primary, 0.1),
            mix((150, 165, 200), palette.secondary, 0.1),
        )
        for cx in np.arange(world.uniform(20, 60), w, 70.0):
            cxi = min(w - 1, max(0, int(cx)))
            if any(x0 - 30 <= cx <= x1 + 30 for x0, x1 in self._forts) or abs(cx - self._sm_x) < 30:
                continue
            pine(cx, gy[cxi] + 1, world.uniform(h * 0.32, h * 0.45), near_col, near_snow)

        # Snowfield
        snow = mix((120, 134, 178), palette.secondary, 0.12)
        gd = ys - gy[None, :]
        gm = gd >= 0
        shade = (1 - 0.25 * np.clip(gd / 8, 0, 1)) * (0.95 + 0.05 * np.sin(xs * 0.13)[None, :])
        bg[gm] = (snow * shade[..., None])[gm]
        bg[(gd >= 0) & (gd < 1)] = snow * 1.18

        # Lamp posts with warm pools of light
        self._light = np.zeros((h, w), dtype=np.float32)
        warm = mix((255, 190, 110), palette.highlight, 0.15)
        self._lamps = []
        for lx in (int(w * 0.3), int(w * 0.7)):
            if not 0 <= lx < w or h < 12:
                continue
            base = int(gy[lx])
            top_y = max(1, base - int(h * 0.42))
            bg[top_y:base, lx] = (34, 34, 42)
            bg[top_y, max(0, lx - 1) : min(w, lx + 2)] = (60, 60, 70)
            if top_y + 1 < h:
                bg[top_y + 1, lx] = warm * 1.1
            yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
            d = np.sqrt(((xx - lx) / 1.6) ** 2 + (yy - top_y - 1) ** 2)
            self._light += np.exp(-d / max(4.0, h * 0.28))
            self._lamps.append((lx, top_y + 1))
        bg += self._light[..., None] * warm * 0.35
        self._lamp_glow = glow_kernel(4, warm, 1.6)
        for lx, ly in self._lamps:
            r = 4
            y0, x0 = ly - r, lx - r
            fy0, fx0 = max(0, y0), max(0, x0)
            fy1, fx1 = min(h, y0 + 2 * r + 1), min(w, x0 + 2 * r + 1)
            if fy1 > fy0 and fx1 > fx0:
                bg[fy0:fy1, fx0:fx1] += (
                    self._lamp_glow[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0] * 0.5
                )

        # Snowman body (the hat is drawn live)
        sx, sb = self._sm_x, self._sm_base
        body = mix((205, 214, 236), palette.highlight, 0.08)
        self._sm_head_y = sb
        for r, cy_off in ((6, 6), (4, 15), (3, 21)):
            cy = sb - cy_off
            g = np.arange(-r, r + 1)
            d = np.sqrt(g[:, None] ** 2 + g[None, :] ** 2)
            for (iy, ix), dd in np.ndenumerate(d):
                px, py = sx + ix - r, cy + iy - r
                if 0 <= px < w and 0 <= py < h and dd <= r + 0.3:
                    lit = 0.78 + 0.22 * (ix < r) - 0.15 * (dd > r - 1)
                    bg[py, px] = body * lit
            self._sm_head_y = cy
        hy = self._sm_head_y

        def put(x, y, c):
            if 0 <= x < w and 0 <= y < h:
                bg[y, x] = c

        put(sx - 1, hy - 1, (20, 20, 24))
        put(sx + 1, hy - 1, (20, 20, 24))
        put(sx + 1, hy, (240, 120, 30))
        put(sx + 2, hy, (240, 120, 30))
        scarf = mix((210, 40, 50), palette.accent, 0.25)
        for x in range(sx - 3, sx + 4):
            put(x, hy + 3, scarf)
        put(sx + 2, hy + 4, scarf)
        put(sx + 2, hy + 5, scarf)
        for i in range(5):  # stick arms
            put(sx - 5 - i, sb - 15 - i // 2, (90, 60, 34))
            put(sx + 5 + i, sb - 15 - i // 2, (90, 60, 34))
        for dy in (9, 13, 16):
            put(sx, sb - dy, (20, 20, 24))
        self._sm_top = hy - 3

        # Fort texture: packed snow blocks
        fort = mix((170, 184, 220), palette.secondary, 0.08)
        tex = np.broadcast_to(fort, (h, w, 3)).astype(np.float32).copy()
        row = (ys.astype(np.int32) // 3) % 2
        joint = ((ys.astype(np.int32) % 3) == 2) | (((xs[None, :] + row * 3) % 6) == 0)
        tex[joint] *= 0.78
        tex[:, (xs % 6) == 5] *= 0.92
        self._fort_tex = tex
        self._bg = bg
        self._flake_col = mix((225, 232, 250), palette.highlight, 0.05)
        self._puff_col = mix((235, 240, 255), palette.highlight, 0.05)

    # -------------------------------------------------------------- particles

    def _puff(self, x: float, y: float, n: int, speed: float, dirx: float = 0.0) -> None:
        rng = self._rng
        ang = rng.uniform(-math.pi, 0, n)
        sp = rng.uniform(speed * 0.2, speed, n)
        life = rng.uniform(0.35, 0.9, n)
        idx = (self._p_cursor + np.arange(n)) % self._MAX_PARTICLES
        self._p_cursor = int((self._p_cursor + n) % self._MAX_PARTICLES)
        self._p_x[idx] = x + rng.uniform(-1, 1, n)
        self._p_y[idx] = y + rng.uniform(-1, 1, n)
        self._p_vx[idx] = np.cos(ang) * sp + dirx
        self._p_vy[idx] = np.sin(ang) * sp
        self._p_life[idx] = life
        self._p_max[idx] = life

    def _update_particles(self, dt: float) -> None:
        alive = self._p_life > 0
        if not alive.any():
            return
        drag = 1.0 - min(1.0, 3.0 * dt)
        self._p_vx[alive] *= drag
        self._p_vy[alive] = self._p_vy[alive] * drag + self._grav * 1.2 * dt
        self._p_x[alive] += self._p_vx[alive] * dt
        self._p_y[alive] += self._p_vy[alive] * dt
        self._p_life[alive] -= dt

    def _draw_particles(self, frame: np.ndarray) -> None:
        idx = np.flatnonzero(self._p_life > 0)
        if not len(idx):
            return
        h, w = self._h, self._w
        a = self._p_life[idx] / self._p_max[idx]
        x = self._p_x[idx].astype(np.int32)
        y = self._p_y[idx].astype(np.int32)
        m = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        if m.any():
            al = (0.9 * a[m])[:, None]
            frame[y[m], x[m]] = frame[y[m], x[m]] * (1 - al) + self._puff_col * al

    # ------------------------------------------------------------- simulation

    def _kid_box(self, k: dict) -> tuple[int, int, int, int]:
        """Hit box (x0, y0, x1, y1) for the kid's current pose."""
        base = int(self._gy[min(self._w - 1, max(0, k["x"] + 2))])
        if k["state"] == _DOWN:
            return k["x"] - 3, base - 4, k["x"] + 8, base + 1
        tall = len(_KID_CROUCH) if k["state"] in _CROUCHED else len(_KID_STAND)
        return k["x"], base - tall + 1, k["x"] + 5, base + 1

    def _pick_target(self, k: dict) -> tuple[float, float]:
        rng = self._rng
        if self._hat["on"] and rng.rand() < 0.12:
            return float(self._sm_x), float(self._sm_head_y - 1)
        foes = [f for f in self._kids if f["team"] != k["team"] and f["state"] != _DOWN]
        if not foes:
            foes = [f for f in self._kids if f["team"] != k["team"]]
        wts = np.array([3.0 if f["state"] not in _CROUCHED else 1.0 for f in foes])
        f = foes[int(rng.choice(len(foes), p=wts / wts.sum()))]
        x0, y0, x1, _ = self._kid_box(f)
        return (x0 + x1) / 2 + rng.normal(0, 5), y0 + 2 + rng.normal(0, 1.5)

    def _throw(self, k: dict) -> None:
        if len(self._balls) >= self._MAX_BALLS:
            return
        base = int(self._gy[min(self._w - 1, max(0, k["x"] + 2))])
        top = base - len(_KID_STAND) + 1
        hx = k["x"] + (6 if k["face"] > 0 else -2)
        hy = top + 3
        tx, ty = k["target"] if k["target"] else self._pick_target(k)
        g = self._grav
        dx, dy = tx - hx, ty - hy
        T = float(np.clip(abs(dx) / 230.0 + self._rng.uniform(-0.1, 0.2), 0.45, 2.8))
        vy = dy / T - 0.5 * g * T
        vy_max = -math.sqrt(2 * g * max(1.0, hy - 1))  # apex must stay on screen
        if vy < vy_max:
            vy = vy_max
            T = (-vy + math.sqrt(max(0.0, vy * vy + 2 * g * dy))) / g
        self._balls.append(
            {"x": float(hx), "y": float(hy), "vx": dx / max(0.1, T), "vy": vy, "team": k["team"]}
        )

    def _step_kids(self, dt: float) -> None:
        rng = self._rng
        for k in self._kids:
            k["timer"] -= dt
            st = k["state"]
            if st == _MAKE and k["walled"]:  # patch the wall while crouched
                x0, x1 = k["x"] - 3, k["x"] + 8
                seg = slice(max(0, x0), max(0, min(self._w, x1)))
                self._fort[seg] = np.minimum(self._fort_max[seg], self._fort[seg] + 2.5 * dt)
            if k["timer"] > 0:
                continue
            if st in (_MAKE, _GETUP):
                k["state"], k["timer"] = _STAND, float(rng.uniform(0.25, 0.7))
            elif st == _STAND:
                k["target"] = self._pick_target(k)
                k["state"], k["timer"] = _WINDUP, 0.22
            elif st == _WINDUP:
                self._throw(k)
                k["state"], k["timer"] = _RELEASE, 0.25
            elif st == _RELEASE:
                if rng.rand() < 0.35:
                    k["state"], k["timer"] = _STAND, float(rng.uniform(0.6, 1.4))  # cheeky
                else:
                    k["state"], k["timer"] = _DUCK, float(rng.uniform(0.3, 1.0))
            elif st == _DUCK:
                k["state"], k["timer"] = _MAKE, float(rng.uniform(0.8, 2.2))
            elif st == _DOWN:
                k["state"], k["timer"] = _GETUP, 0.45

    def _hit(self, b: dict) -> bool:
        """Resolve a snowball against fort, kids, snowman and ground. True if it is spent."""
        w = self._w
        x, y = b["x"], b["y"]
        xi, yi = int(x), int(y)
        if xi < -6 or xi >= w + 6 or y > self._h + 2:
            return True
        dirx = 15.0 if b["vx"] > 0 else -15.0
        if 0 <= xi < w:
            gy = int(self._gy[xi])
            if self._fort_max[xi] > 0 and yi >= gy - int(round(self._fort[xi])) and yi <= gy:
                lo, hi = max(0, xi - 3), min(w, xi + 4)
                dmg = np.exp(-(((np.arange(lo, hi) - x) / 1.8) ** 2)) * 2.2
                self._fort[lo:hi] = np.maximum(0, self._fort[lo:hi] - dmg)
                self._puff(x, y, 14, 40, -dirx)
                return True
        for k in self._kids:
            if k["team"] == b["team"] or k["state"] == _DOWN:
                continue
            x0, y0, x1, y1 = self._kid_box(k)
            if x0 - 1 <= x <= x1 and y0 - 1 <= y <= y1:
                k["state"], k["timer"] = _DOWN, float(self._rng.uniform(1.6, 2.8))
                self._puff(x, y, 26, 55, dirx)
                self._shake = min(2.0, self._shake + 1.2)
                return True
        sx = self._sm_x
        if abs(x - sx) <= 6 and self._sm_top - 3 <= y <= self._sm_base:
            if self._hat["on"] and y <= self._sm_head_y + 3:
                hat = self._hat
                hat.update(on=False, x=float(sx - 2), y=float(self._sm_top - 4), timer=6.0)
                hat["vx"] = 32.0 if b["vx"] > 0 else -32.0
                hat["vy"] = -self._grav * 0.7
                self._puff(x, y, 30, 60, dirx)
            else:
                self._puff(x, y, 16, 40, -dirx)
            return True
        if 0 <= xi < w and y >= self._gy[xi]:
            self._puff(x, self._gy[xi], 10, 30)
            return True
        return False

    def _step(self, dt: float) -> None:
        self._time += dt
        rng = self._rng

        # Volley: a whole team stands up and lets fly together
        self._volley_timer -= dt
        if self._volley_timer <= 0:
            self._volley_timer = float(rng.uniform(*self._VOLLEY_GAP))
            team = int(rng.randint(0, 2))
            for i, k in enumerate(self._kids):
                if k["team"] == team and k["state"] != _DOWN:
                    k["state"], k["timer"] = _STAND, 0.15 + 0.12 * (i % 3)

        self._step_kids(dt)
        # Walls also settle back slowly everywhere, so damage never accumulates for good
        np.minimum(self._fort_max, self._fort + 0.35 * dt, out=self._fort)

        g = self._grav
        live = []
        for b in self._balls:
            b["vy"] += g * dt
            b["x"] += b["vx"] * dt
            b["y"] += b["vy"] * dt
            if not self._hit(b):
                live.append(b)
        self._balls = live

        hat = self._hat
        if not hat["on"]:
            hat["timer"] -= dt
            gy = float(self._gy[min(self._w - 1, max(0, int(hat["x"]) + 2))])
            if hat["y"] < gy - 4:
                hat["vy"] += g * dt
                hat["x"] += hat["vx"] * dt
                hat["y"] = min(gy - 4, hat["y"] + hat["vy"] * dt)
            if hat["timer"] <= 0:
                hat["on"] = True
                self._puff(self._sm_x, self._sm_top - 2, 8, 20)

        # Ambient snowfall
        h, w = self._h, self._w
        self._fy += self._fv * dt
        self._fx += np.sin(self._time * 0.7 + self._fph) * np.where(self._fnear, 6, 3) * dt
        wrap = self._fy >= h
        self._fy[wrap] -= h
        self._fx = self._fx % max(1, w)

        self._shake = max(0.0, self._shake - dt * 6)
        self._update_particles(dt)

    # ----------------------------------------------------------------- render

    def _draw_kid(self, frame: np.ndarray, k: dict) -> None:
        h, w = self._h, self._w
        base = int(self._gy[min(w - 1, max(0, k["x"] + 2))])
        st = k["state"]
        if st == _DOWN:
            spr = k["spr"]["down"]
            dx = -6 if k["face"] > 0 else 0
            ys, xs, cs = spr
            ox, oy = k["x"] + dx, base - 4
        elif st in _CROUCHED:
            ys, xs, cs = k["spr"]["crouch"]
            ox, oy = k["x"], base - len(_KID_CROUCH) + 1
        else:
            ys, xs, cs = k["spr"]["stand"]
            ox, oy = k["x"], base - len(_KID_STAND) + 1
        arm = None
        if st == _WINDUP:
            arm = k["arms"]["windup"]
        elif st == _RELEASE:
            arm = k["arms"]["release"]
        elif st == _MAKE and int(self._time * 3 + k["x"]) % 2:
            arm = k["arms"]["pack"]
            oy_arm = oy - 3  # pack arm offsets are for the standing frame
        if arm is not None:
            a_oy = oy_arm if st == _MAKE else oy
            ys = np.concatenate([ys, arm[0] + (a_oy - oy)])
            xs = np.concatenate([xs, arm[1]])
            cs = np.concatenate([cs, arm[2]])
        py, px = ys + oy, xs + ox
        m = (px >= 0) & (px < w) & (py >= 0) & (py < h)
        frame[py[m], px[m]] = cs[m]

    def _draw_forts(self, frame: np.ndarray) -> None:
        h = self._h
        for x0, x1 in self._forts:
            if x1 <= x0:
                continue
            top = self._gy[x0:x1] - np.round(self._fort[x0:x1]).astype(np.int32) + 1
            ys = np.arange(h)[:, None]
            m = (ys >= top[None, :]) & (ys <= self._gy[x0:x1][None, :])
            np.copyto(frame[:, x0:x1], self._fort_tex[:, x0:x1], where=m[..., None])
            # Bright snow cap on the current top edge
            tm = (top >= 0) & (top < h)
            cols = np.arange(x0, x1)[tm]
            frame[top[tm], cols] = self._fort_tex[top[tm], cols] * 1.22

    def _draw_hat(self, frame: np.ndarray) -> None:
        h, w = self._h, self._w
        if self._hat["on"]:
            x, y = self._sm_x - 2, self._sm_top - 3
            tilt = 0
        else:
            x, y = int(self._hat["x"]), int(self._hat["y"])
            tilt = (
                int(self._time * 10) % 2
                if self._hat["vy"] != 0 and y < self._gy[min(w - 1, max(0, x + 2))] - 4
                else 0
            )
        black, band = (22, 20, 26), (180, 30, 40)
        pts = [(1, 0), (2, 0), (3, 0), (1, 1), (2, 1), (3, 1), (1, 2), (2, 2), (3, 2)]
        pts += [(0, 3), (1, 3), (2, 3), (3, 3), (4, 3)]
        for px, py in pts:
            ax, ay = x + px, y + py + (tilt if px > 2 else 0)
            if 0 <= ax < w and 0 <= ay < h:
                frame[ay, ax] = band if py == 2 else black

    def _draw_flakes(self, frame: np.ndarray, near: bool) -> None:
        h, w = self._h, self._w
        sel = self._fnear == near
        x = self._fx[sel].astype(np.int32) % max(1, w)
        y = self._fy[sel].astype(np.int32)
        m = (y >= 0) & (y < h)
        x, y = x[m], y[m]
        lum = (0.75 if near else 0.4) + 0.6 * self._light[y, x]
        col = np.minimum(1.0, lum)[:, None] * self._flake_col
        frame[y, x] = np.maximum(frame[y, x], col)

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

        # Snow sparkles on the ground
        tw = np.clip(np.sin(self._time * 2.5 + self._sp_ph), 0, 1) ** 8
        frame[self._sp_y, self._sp_x] += (tw * 140)[:, None]

        self._draw_flakes(frame, near=False)
        self._draw_hat(frame)
        for k in self._kids:
            self._draw_kid(frame, k)
        self._draw_forts(frame)

        # Snowballs with a shadow on the ground
        shadow = np.array([0.7, 0.7, 0.8], dtype=np.float32)
        ball = self._puff_col
        for b in self._balls:
            x, y = int(b["x"]), int(b["y"])
            if 0 <= x < w:
                gy = int(self._gy[x])
                if 0 <= gy < h:
                    frame[gy, x] *= shadow
                for oy, ox, k in ((0, 0, 1.0), (0, 1, 0.85), (1, 0, 0.8), (1, 1, 0.65)):
                    px, py = x + ox, y + oy
                    if 0 <= px < w and 0 <= py < h:
                        frame[py, px] = ball * k

        self._draw_particles(frame)
        self._draw_flakes(frame, near=True)

        if self._shake > 0.3 and self.shake_enabled:
            amp = int(round(self._shake))
            frame = np.roll(frame, int(self._rng.randint(-amp, amp + 1)), axis=1)
        return np.clip(frame, 0, 255).astype(np.uint8)


snowballs = _SnowballsEffect()
