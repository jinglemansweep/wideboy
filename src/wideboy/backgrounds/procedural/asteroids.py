from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import add_kernel, box_blur, glow_kernel

# Mining ship, pointing right (rotated copies are pre-rendered)
_SHIP = [
    "  hh       ",
    " hbbbh     ",
    "kbbbbbbh   ",
    "kbbwwbbbbcc",
    "kbbbbbbh   ",
    " hbbbh     ",
    "  hh       ",
]
_SHIP_COLS = {
    "b": (150, 155, 170),
    "h": (95, 100, 115),
    "k": (60, 62, 70),
    "w": (120, 200, 255),
    "c": (230, 230, 235),
}
_N_ROT = 32
_SIZES = (12.0, 7.5, 4.5)  # rock radius px at h=64 per size class
_LIGHT = np.array((-0.55, -0.45, 0.70), dtype=np.float32) / np.linalg.norm((-0.55, -0.45, 0.70))


class _Rock:
    __slots__ = ("x", "y", "vx", "vy", "rot", "spin", "size", "prof", "tex", "heat", "hp")

    def __init__(self, x, y, vx, vy, size, rng):
        self.x, self.y, self.vx, self.vy = x, y, vx, vy
        self.rot = rng.uniform(0, math.tau)
        self.spin = rng.uniform(-0.8, 0.8)
        self.size = size
        k = np.arange(32)
        prof = 0.8 + 0.1 * np.sin(k * math.tau / 32 * 2 + rng.uniform(0, 6))
        prof += 0.08 * np.sin(k * math.tau / 32 * 5 + rng.uniform(0, 6)) + rng.uniform(
            -0.05, 0.05, 32
        )
        self.prof = prof.astype(np.float32)
        self.tex = int(rng.randint(0, 4))
        self.heat = 0.0
        self.hp = (3.0, 2.0, 1.3)[size]


class _AsteroidsEffect(Effect):
    """A mining ship working an asteroid field.

    Rocks tumble through space, solid and lit by a distant star, their
    craters turning as they spin. A small mining ship steers among them,
    playing its laser across one until it glows red-hot and cracks apart
    into smaller rocks; the smallest shatter into glowing ore crystals,
    which the ship reels in with a tractor beam to fill its hold. Rocks
    that drift into the ship bounce off its shield in a flash, and fresh
    rocks drift in from the edge as the field is cleared.
    """

    name = "asteroids"
    default_palette = "neon"
    tags = ("game", "retro", "energetic")
    capture_at = 18.4

    _MAX_ROCKS = 14
    _MIN_ROCKS = 6
    _THRUST = 70.0
    _VMAX = 70.0
    _TURN = 3.2
    _LASER_RANGE = 90.0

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
        self._rocks: list[_Rock] = []
        for _ in range(9):
            self._spawn_rock(0, rng.uniform(0, w), rng.uniform(0, h))
        self._sx, self._sy = w * 0.5, h * 0.5
        self._svx = self._svy = 0.0
        self._ang = 0.0
        self._target = None
        self._laser = 0.0
        self._think = 0.0
        self._shield = 0.0
        self._cargo = 0
        self._unload = 0.0
        self._tractor: list[list] = []
        self._thrusting = False
        self._shield_ang = 0.0
        self._gems: list[list] = []  # [x, y, vx, vy, role, pulled]
        n = 220
        self._px = np.zeros(n, dtype=np.float32)
        self._py = np.zeros(n, dtype=np.float32)
        self._pvx = np.zeros(n, dtype=np.float32)
        self._pvy = np.zeros(n, dtype=np.float32)
        self._pl = np.zeros(n, dtype=np.float32)
        self._pk = np.zeros(n, dtype=np.int32)
        self._pn = 0
        self._time = 0.0
        # Rock textures (crater noise) and per-size pixel grids
        self._tex = []
        for _ in range(4):
            t = rng.random_sample((32, 32)).astype(np.float32)
            t = box_blur(box_blur(t, 1), 1)
            craters = np.zeros((32, 32), dtype=np.float32)
            yy, xx = np.mgrid[0:32, 0:32]
            for _ in range(7):
                cx, cy, r = rng.uniform(4, 28), rng.uniform(4, 28), rng.uniform(1.5, 4.5)
                d = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) / r
                craters += np.where(d < 1, -0.5 + 0.7 * d**2, 0) + np.where(
                    (d >= 1) & (d < 1.3), 0.25, 0
                )
            self._tex.append(((t - t.mean()) * 2.5 + craters).astype(np.float32))
        self._grids = []
        for r in _SIZES:
            R = int(math.ceil(r * s * 1.05)) + 1
            o = np.arange(-R, R + 1, dtype=np.float32)
            dx, dy = np.meshgrid(o, o)
            self._grids.append((R, dx, dy, np.sqrt(dx * dx + dy * dy), np.arctan2(dy, dx)))
        # Stars: two parallax layers
        n = max(10, int(w * h * 0.003))
        self._st_x = rng.uniform(0, w, n).astype(np.float32)
        self._st_y = rng.uniform(0, h, n).astype(np.float32)
        self._st_b = (rng.random_sample(n) ** 2 * 0.9 + 0.1).astype(np.float32)
        self._st_d = (rng.random_sample(n) < 0.3).astype(np.float32) * 0.6 + 0.2
        self._ship_spr = None
        self._last_t = None
        self._bg_key = None

    def _spawn_rock(
        self, size: int, x: float, y: float, vx: float | None = None, vy: float | None = None
    ) -> None:
        if len(self._rocks) >= self._MAX_ROCKS:
            return
        rng = self._rng
        s = self._s
        if vx is None or vy is None:
            a = rng.uniform(0, math.tau)
            sp = rng.uniform(6, 16) * s
            vx, vy = math.cos(a) * sp * 1.6, math.sin(a) * sp * 0.5
        self._rocks.append(_Rock(x, y, vx, vy, size, rng))

    def _emit(
        self, x: float, y: float, n: int, kind: int, spd: float, vx0: float = 0.0, vy0: float = 0.0
    ) -> None:
        rng = self._rng
        slot = (self._pn + np.arange(n)) % len(self._px)
        self._pn = int((self._pn + n) % len(self._px))
        a = rng.uniform(0, math.tau, n)
        v = rng.uniform(0.2, 1.0, n) * spd
        self._px[slot] = x
        self._py[slot] = y
        self._pvx[slot] = np.cos(a) * v + vx0
        self._pvy[slot] = np.sin(a) * v + vy0
        self._pl[slot] = rng.uniform(0.4, 1.0, n) * (1.6 if kind == 0 else 0.6)
        self._pk[slot] = kind

    # ------------------------------------------------------------ simulation

    def _wrapd(self, dx: float, dy: float) -> tuple[float, float]:
        w, h = self._w, self._h
        return (dx + w / 2) % w - w / 2, (dy + h / 2) % h - h / 2

    def _crack(self, rock: _Rock) -> None:
        rng = self._rng
        s = self._s
        self._rocks.remove(rock)
        r = _SIZES[rock.size] * s
        self._emit(rock.x, rock.y, 26, 0, 40 * s, rock.vx, rock.vy)  # debris
        self._emit(rock.x, rock.y, 14, 1, 70 * s, rock.vx, rock.vy)  # sparks
        if rock.size < 2:
            for _ in range(2 + int(rng.random_sample() < 0.4)):
                a = rng.uniform(0, math.tau)
                sp = rng.uniform(10, 24) * s
                self._spawn_rock(
                    rock.size + 1,
                    rock.x + math.cos(a) * r * 0.4,
                    rock.y + math.sin(a) * r * 0.4,
                    rock.vx + math.cos(a) * sp,
                    rock.vy + math.sin(a) * sp * 0.6,
                )
        else:
            for _ in range(int(rng.randint(1, 4))):
                a = rng.uniform(0, math.tau)
                sp = rng.uniform(4, 12) * s
                self._gems.append(
                    [
                        rock.x,
                        rock.y,
                        rock.vx + math.cos(a) * sp,
                        rock.vy + math.sin(a) * sp,
                        int(rng.randint(0, 4)),
                        False,
                    ]
                )
        if self._target is rock:
            self._target = None

    def _step(self, dt: float) -> None:
        self._time += dt
        rng = self._rng
        w, h, s = self._w, self._h, self._s
        self._shield = max(0.0, self._shield - dt * 2.5)
        if self._unload > 0:  # hold full: the pips blink, then empty
            self._unload -= dt
            if self._unload <= 0:
                self._cargo = 0
        elif self._cargo >= 20:
            self._unload = 2.0

        for r in self._rocks:
            r.x = (r.x + r.vx * dt) % w
            r.y = (r.y + r.vy * dt) % h
            r.rot += r.spin * dt
            r.heat = max(0.0, r.heat - dt * 0.35)
        for g in self._gems:
            g[0] = (g[0] + g[2] * dt) % w
            g[1] = (g[1] + g[3] * dt) % h
            g[2] *= 1 - 0.3 * dt
            g[3] *= 1 - 0.3 * dt
        if len(self._rocks) < self._MIN_ROCKS:
            # A fresh rock drifts in from off the left or right edge
            side = rng.random_sample() < 0.5
            self._spawn_rock(0, -10.0 if side else w + 10.0, rng.uniform(0, h))

        # Choose what to do: collect a nearby crystal, else mine the nearest rock
        self._think -= dt
        if (
            self._think <= 0
            or self._target is None
            or (isinstance(self._target, _Rock) and self._target not in self._rocks)
        ):
            self._think = rng.uniform(1.5, 3.0)
            best, bd = None, 1e9
            for g in self._gems:
                dx, dy = self._wrapd(g[0] - self._sx, g[1] - self._sy)
                d = math.hypot(dx * 0.7, dy)
                if d < bd:
                    best, bd = g, d * 0.6  # crystals are worth a detour
            for r in self._rocks:
                dx, dy = self._wrapd(r.x - self._sx, r.y - self._sy)
                d = math.hypot(dx * 0.7, dy) * (1.0 + 0.3 * r.size)
                if d < bd:
                    best, bd = r, d
            self._target = best

        tgt = self._target
        if isinstance(tgt, list) and tgt not in self._gems:
            tgt = self._target = None
        tx, ty = (
            (self._sx + 60 * s * math.cos(self._time * 0.3), self._sy)
            if tgt is None
            else ((tgt.x, tgt.y) if isinstance(tgt, _Rock) else (tgt[0], tgt[1]))
        )
        dx, dy = self._wrapd(tx - self._sx, ty - self._sy)
        dist = math.hypot(dx, dy)
        want = math.atan2(dy, dx)
        da = (want - self._ang + math.pi) % math.tau - math.pi
        self._ang += max(-self._TURN * dt, min(self._TURN * dt, da * 4.0 * dt))
        stand = (_SIZES[tgt.size] * s + 26 * s) if isinstance(tgt, _Rock) else 0.0
        go = max(-1.0, min(1.0, (dist - stand) / (40 * s)))
        thrust = go * self._THRUST * s * (1.0 if abs(da) < 0.8 else 0.2)
        self._thrusting = thrust > 5 * s
        self._svx += (math.cos(self._ang) * thrust - self._svx * 1.2) * dt
        self._svy += (math.sin(self._ang) * thrust - self._svy * 1.2) * dt
        sp = math.hypot(self._svx, self._svy)
        if sp > self._VMAX * s:
            self._svx *= self._VMAX * s / sp
            self._svy *= self._VMAX * s / sp
        self._sx = (self._sx + self._svx * dt) % w
        self._sy = (self._sy + self._svy * dt) % h

        # Mining laser
        self._laser = 0.0
        if isinstance(tgt, _Rock) and dist < self._LASER_RANGE * s and abs(da) < 0.25:
            self._laser = 1.0
            tgt.heat = min(1.5, tgt.heat + dt * 0.9)
            tgt.hp -= dt
            hx, hy = self._hit_point(tgt)
            if rng.random_sample() < 0.6:
                self._emit(hx, hy, 2, 1, 40 * s)
            if tgt.hp <= 0:
                self._crack(tgt)
        # Tractor beam reels crystals in
        self._tractor = []
        for g in list(self._gems):
            gx, gy = self._wrapd(g[0] - self._sx, g[1] - self._sy)
            d = math.hypot(gx, gy)
            if d < 40 * s:
                self._tractor.append(g)
                g[2] -= gx / max(d, 1) * 120 * s * dt
                g[3] -= gy / max(d, 1) * 120 * s * dt
                if d < 4 * s:
                    self._gems.remove(g)
                    self._cargo += 1
                    self._emit(self._sx, self._sy, 8, 2, 30 * s)
        # Rocks bounce off the shield
        for r in self._rocks:
            dx, dy = self._wrapd(r.x - self._sx, r.y - self._sy)
            d = math.hypot(dx, dy)
            rr = _SIZES[r.size] * s + 6 * s
            if d < rr and d > 0:
                nx, ny = dx / d, dy / d
                vn = (r.vx - self._svx) * nx + (r.vy - self._svy) * ny
                if vn < 0:
                    r.vx -= 1.8 * vn * nx
                    r.vy -= 1.8 * vn * ny
                    self._shield = 1.0
                    self._shield_ang = math.atan2(dy, dx)

        # Particles
        a = self._pl > 0
        if a.any():
            drag = np.where(self._pk[a] == 0, 0.6, 2.0)
            self._pvx[a] -= self._pvx[a] * drag * dt
            self._pvy[a] -= self._pvy[a] * drag * dt
            self._px[a] = (self._px[a] + self._pvx[a] * dt) % w
            self._py[a] = (self._py[a] + self._pvy[a] * dt) % h
            self._pl[a] -= dt

    def _hit_point(self, r: _Rock) -> tuple[float, float]:
        dx, dy = self._wrapd(r.x - self._sx, r.y - self._sy)
        d = max(1e-3, math.hypot(dx, dy))
        rad = _SIZES[r.size] * self._s * 0.8
        return self._sx + dx * (1 - rad / d), self._sy + dy * (1 - rad / d)

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w
        rng = np.random.RandomState(5)
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)

        def mix(base, col, f=0.2) -> np.ndarray:
            return np.array(base, dtype=np.float32) * (1 - f) + col * f

        # Space with a faint nebula
        neb = rng.random_sample((h // 2 + 1, w // 2 + 1)).astype(np.float32)
        neb = box_blur(box_blur(box_blur(neb, 3), 3), 3)
        neb = np.repeat(np.repeat(neb, 2, 0), 2, 1)[:h, :w]
        neb = box_blur(neb, 1)
        neb = np.clip((neb - neb.mean()) / max(1e-6, float(neb.std())) * 0.35 + 0.25, 0, 1) ** 1.5
        space = mix((4, 4, 10), dim, 0.4)
        nebc = mix((40, 16, 50), pri * 0.5 + sec * 0.5, 0.45)
        self._bg = (space + neb[..., None] * nebc * 0.45).astype(np.float32)
        self._star_col = mix((220, 225, 255), hi, 0.2)
        self._rock_col = mix((120, 108, 96), dim, 0.15)
        self._heat_col = np.array((255, 90, 20), np.float32)
        self._laser_col = mix((255, 60, 60), acc, 0.55)
        self._tractor_col = mix((80, 200, 255), sec, 0.4)
        self._roles = np.stack([pri, sec, acc, hi]) * 0.8 + 50
        self._gem_k = [glow_kernel(max(1, int(round(3 * self._s))), c, 1.2) for c in self._roles]
        self._spark_k = glow_kernel(
            max(1, int(round(2 * self._s))), mix((255, 200, 120), acc, 0.3), 1.0
        )
        self._shield_col = mix((90, 180, 255), sec, 0.4)
        self._ship_glow = glow_kernel(
            max(2, int(round(9 * self._s))), mix((60, 90, 140), sec, 0.3), 3.0 * self._s
        )
        self._debris_col = self._rock_col * 0.9
        self._spark_col = mix((255, 200, 120), acc, 0.3)
        self._flame_col = mix((255, 160, 60), acc, 0.3)
        self._build_ship()

    def _build_ship(self) -> None:
        art = _SHIP
        H, W = len(art), max(len(r) for r in art)
        src = np.zeros((H, W, 3), dtype=np.float32)
        m = np.zeros((H, W), dtype=bool)
        for y, row in enumerate(art):
            for x, ch in enumerate(row):
                if ch in _SHIP_COLS:
                    src[y, x] = _SHIP_COLS[ch]
                    m[y, x] = True
        R = int(math.ceil(math.hypot(H, W) / 2)) + 1
        o = np.arange(-R, R + 1, dtype=np.float32)
        ox, oy = np.meshgrid(o, o)
        cx, cy = (W - 1) / 2 - 1, (H - 1) / 2
        self._ship_spr = []
        for k in range(_N_ROT):
            a = k * math.tau / _N_ROT
            c, sn = math.cos(a), math.sin(a)
            sx = np.rint(ox * c + oy * sn + cx).astype(np.int32)
            sy = np.rint(-ox * sn + oy * c + cy).astype(np.int32)
            ok = (sx >= 0) & (sx < W) & (sy >= 0) & (sy < H)
            ok[ok] = m[sy[ok], sx[ok]]
            ys, xs = np.nonzero(ok)
            self._ship_spr.append((ys - R, xs - R, src[sy[ok], sx[ok]]))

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
        # Stars drift gently against the ship's motion (parallax)
        sx = ((self._st_x - self._sx * self._st_d * 0.15) % w).astype(np.int32)
        sy = ((self._st_y - self._sy * self._st_d * 0.15) % h).astype(np.int32)
        frame[sy, sx] += (self._st_b * (0.7 + 0.3 * np.sin(self._time * 2 + self._st_x)))[
            :, None
        ] * self._star_col

        for r in self._rocks:
            self._draw_rock(frame, r)
        self._draw_particles(frame)
        for g in self._gems:
            self._draw_wrapped_kernel(
                frame, self._gem_k[g[4]], g[0], g[1], 0.9 + 0.3 * math.sin(self._time * 6 + g[0])
            )
        self._draw_beams(frame)
        self._draw_ship(frame)
        self._draw_cargo(frame)
        np.clip(frame, 0, 255, out=frame)
        return frame.astype(np.uint8)

    def _draw_wrapped_kernel(
        self, frame: np.ndarray, k: np.ndarray, x: float, y: float, scale: float
    ) -> None:
        w, h = self._w, self._h
        R = k.shape[0] // 2
        for ox in (0, -w, w) if (x < R or x > w - R - 1) else (0,):
            for oy in (0, -h, h) if (y < R or y > h - R - 1) else (0,):
                add_kernel(frame, k, int(x) + ox, int(y) + oy, scale)

    def _draw_rock(self, frame: np.ndarray, r: _Rock) -> None:
        w, h, s = self._w, self._h, self._s
        R, dx, dy, dist, ang = self._grids[r.size]
        rad = _SIZES[r.size] * s
        idx = (((ang - r.rot) / math.tau) % 1.0 * 32).astype(np.int32) & 31
        edge = r.prof[idx] * rad
        a = np.clip(edge - dist + 0.5, 0.0, 1.0)
        q = np.clip(dist / np.maximum(edge, 0.5), 0, 1)
        nx, ny = dx / np.maximum(edge, 0.5), dy / np.maximum(edge, 0.5)
        nz = np.sqrt(np.clip(1 - q * q, 0, 1))
        lam = np.clip(nx * _LIGHT[0] + ny * _LIGHT[1] + nz * _LIGHT[2], 0, 1)
        c, sn = math.cos(r.rot), math.sin(r.rot)
        u = ((dx * c + dy * sn) / (2 * R) + 0.5) * 31
        v = ((-dx * sn + dy * c) / (2 * R) + 0.5) * 31
        tex = self._tex[r.tex][
            np.clip(v, 0, 31).astype(np.int32), np.clip(u, 0, 31).astype(np.int32)
        ]
        shade = np.clip((0.12 + 0.95 * lam) * (1.0 + 0.45 * tex), 0, 1.6)
        col = shade[..., None] * self._rock_col
        if r.heat > 0:
            hx, hy = self._hit_point(r)
            hdx, hdy = self._wrapd(hx - r.x, hy - r.y)
            spot = np.exp(-((dx - hdx) ** 2 + (dy - hdy) ** 2) / (2 * (rad * 0.5) ** 2))
            col = col + (r.heat * (0.25 + 0.75 * spot))[..., None] * self._heat_col * 0.7
        x0, y0 = int(round(r.x)) - R, int(round(r.y)) - R
        n = 2 * R + 1
        for ox in (0, -w, w) if (x0 < 0 or x0 + n > w) else (0,):
            for oy in (0, -h, h) if (y0 < 0 or y0 + n > h) else (0,):
                xa, ya = x0 + ox, y0 + oy
                fx0, fy0 = max(0, xa), max(0, ya)
                fx1, fy1 = min(w, xa + n), min(h, ya + n)
                if fx1 <= fx0 or fy1 <= fy0:
                    continue
                sl = (slice(fy0 - ya, fy1 - ya), slice(fx0 - xa, fx1 - xa))
                reg = frame[fy0:fy1, fx0:fx1]
                reg += (col[sl] - reg) * a[sl][..., None]

    def _line(
        self,
        frame: np.ndarray,
        x0: float,
        y0: float,
        dx: float,
        dy: float,
        col: np.ndarray,
        width: float,
    ) -> None:
        w, h = self._w, self._h
        n = int(max(abs(dx), abs(dy))) + 1
        tt = np.linspace(0, 1, n, dtype=np.float32)
        xs = (x0 + dx * tt) % w
        ys = (y0 + dy * tt) % h
        xi, yi = xs.astype(np.int32), ys.astype(np.int32)
        np.add.at(frame, (yi, xi), col)
        if width > 0:
            np.add.at(frame, ((yi + 1) % h, xi), col * width)
            np.add.at(frame, ((yi - 1) % h, xi), col * width)

    def _draw_beams(self, frame: np.ndarray) -> None:
        s = self._s
        nose = 6 * s
        nx = self._sx + math.cos(self._ang) * nose
        ny = self._sy + math.sin(self._ang) * nose
        if self._laser > 0 and isinstance(self._target, _Rock):
            hx, hy = self._hit_point(self._target)
            dx, dy = self._wrapd(hx - nx, hy - ny)
            flick = 0.8 + 0.2 * math.sin(self._time * 60)
            self._line(frame, nx, ny, dx, dy, self._laser_col * flick, 0.3)
            self._draw_wrapped_kernel(frame, self._spark_k, hx, hy, 1.3 * flick)
        for g in self._tractor:
            dx, dy = self._wrapd(g[0] - self._sx, g[1] - self._sy)
            self._line(frame, self._sx, self._sy, dx, dy, self._tractor_col * 0.25, 0.0)

    def _draw_ship(self, frame: np.ndarray) -> None:
        if not self._ship_spr:
            return
        w, h, s = self._w, self._h, self._s
        k = int(round(self._ang / math.tau * _N_ROT)) % _N_ROT
        ys, xs, cs = self._ship_spr[k]
        x0, y0 = int(round(self._sx)), int(round(self._sy))
        add_kernel(frame, self._ship_glow, x0, y0, 0.6)
        frame[(ys + y0) % h, (xs + x0) % w] = cs
        # Engine flame and nav lights
        if self._thrusting:
            for i in range(1, 4):
                fl = (1.0 - i / 4) * (0.7 + 0.3 * math.sin(self._time * 50 + i))
                fx = int(round(self._sx - math.cos(self._ang) * (5 + i) * s)) % w
                fy = int(round(self._sy - math.sin(self._ang) * (5 + i) * s)) % h
                frame[fy, fx] += self._flame_col * fl
        if int(self._time * 2) % 2 == 0:
            for side, col in ((1, (255, 40, 40)), (-1, (40, 255, 80))):
                px = int(round(self._sx + math.cos(self._ang + side * 1.9) * 4 * s)) % w
                py = int(round(self._sy + math.sin(self._ang + side * 1.9) * 4 * s)) % h
                frame[py, px] = col
        if self._shield > 0:
            n = 40
            aa = np.linspace(-1.2, 1.2, n) + self._shield_ang
            rr = 8 * s
            xi = ((self._sx + np.cos(aa) * rr) % w).astype(np.int32)
            yi = ((self._sy + np.sin(aa) * rr) % h).astype(np.int32)
            np.add.at(frame, (yi, xi), self._shield_col * self._shield * 0.8)

    def _draw_particles(self, frame: np.ndarray) -> None:
        a = self._pl > 0
        if not a.any():
            return
        k = self._pk[a]
        life = np.clip(self._pl[a], 0, 1)[:, None]
        col = np.where((k == 0)[:, None], self._debris_col, self._spark_col) * life
        col = np.where((k == 2)[:, None], self._tractor_col * life, col)
        xi = self._px[a].astype(np.int32) % self._w
        yi = self._py[a].astype(np.int32) % self._h
        np.add.at(frame, (yi, xi), col)

    def _draw_cargo(self, frame: np.ndarray) -> None:
        """A row of little crystal pips for what's in the hold."""
        h, w = self._h, self._w
        if h < 12 or w < 70:
            return
        if self._unload > 0 and int(self._time * 6) % 2:
            return
        for i in range(min(self._cargo, 20)):
            x = w - 4 - i * 3
            frame[h - 3, x] = self._roles[i % 4]
            frame[h - 3, x + 1] = self._roles[i % 4] * 0.5


asteroids = _AsteroidsEffect()
