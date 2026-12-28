from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import add_kernel, glow_kernel

# Brick kinds
_EMPTY, _NORMAL, _STEEL, _BOMB = 0, 1, 2, 3
# Power-up kinds
_WIDE, _MULTI, _LASER, _SLOW = 0, 1, 2, 3

_DIGITS = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "011", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "010", "010", "010"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
}


class _BreakoutEffect(Effect):
    """A brick breaker played by an autopilot.

    A wall of glossy bevelled bricks fills the top of the panel in one of
    several patterns. The paddle reads where the ball will land and angles
    its returns at whatever is left of the wall. Steel bricks take two hits
    and crack after the first; bomb bricks blow up their neighbours, which
    can set off a chain. Broken bricks shower shards and sometimes drop a
    capsule: a wider paddle, multiball, twin lasers or a slower ball. A
    cleared wall flashes and the next pattern shimmers in. Losing the last
    ball costs a life, and the third loss brings the wall crashing down
    before the game starts again.
    """

    name = "breakout"
    default_palette = "neon"
    tags = ("game", "retro", "energetic")
    capture_at = 75.0

    _ROWS = 6
    _MAX_BALLS = 6
    _SPEED = 120.0  # ball px/s at h=64, level 0
    _PADDLE_SPEED = 520.0
    _DROP_P = 0.09

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ init

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._s = s = h / 64.0
        self._rng = np.random.RandomState(7)
        self._bw = max(3, int(round(12 * s)))
        self._bh = max(1, int(round(4 * s)))
        self._px_ = self._bw + 1  # column pitch
        self._py_ = self._bh + 1  # row pitch
        self._cols = max(1, (w - 2) // self._px_)
        self._ox = (w - (self._cols * self._px_ - 1)) // 2
        self._oy = max(0, int(round(3 * s)))
        self._paddle_y = h - max(2, int(round(5 * s)))
        self._ph = max(1, int(round(3 * s)))
        self._bake_cells()
        self._level = 0
        self._score = 0
        self._lives = 3
        self._paddle_x = w / 2
        self._wide = 0.0
        self._laser = 0.0
        self._slow = 0.0
        self._laser_cd = 0.0
        self._aim = 0.0
        self._flash = 0.0
        self._shake = 0.0
        self._time = 0.0
        self._state = "play"
        self._timer = 0.0
        self._balls: list[list[float]] = []  # [x, y, vx, vy]
        self._caps: list[list[float]] = []  # [x, y, kind]
        self._bolts: list[list[float]] = []  # [x, y]
        self._trail: list[tuple[float, float, float]] = []
        n = 320
        self._px = np.zeros(n, dtype=np.float32)
        self._py = np.zeros(n, dtype=np.float32)
        self._pvx = np.zeros(n, dtype=np.float32)
        self._pvy = np.zeros(n, dtype=np.float32)
        self._pl = np.zeros(n, dtype=np.float32)
        self._pc = np.zeros((n, 3), dtype=np.float32)
        self._pn = 0
        self._pending: list[tuple[float, int, int]] = []  # bomb chain: (time, r, c)
        self._new_wall()
        self._serve()
        self._last_t = None
        self._bg_key = None

    def _bake_cells(self) -> None:
        """Map every pixel of the wall area to its brick and bevel shade."""
        h, w = self._h, self._w
        R, C = self._ROWS, self._cols
        X = np.arange(w)[None, :] - self._ox
        Y = np.arange(h)[:, None] - self._oy
        c = X // self._px_
        r = Y // self._py_
        u = X - c * self._px_
        v = Y - r * self._py_
        inside = (
            (c >= 0)
            & (c < C)
            & (r >= 0)
            & (r < R)
            & (u < self._bw)
            & (v < self._bh)
            & (X >= 0)
            & (Y >= 0)
        )
        self._cell = np.where(inside, r * C + c, R * C).astype(np.int32)
        # Bevel: lit top/left, dark bottom/right, a gloss line just below the top
        shade = np.ones((h, w), dtype=np.float32)
        shade = np.where(v == 0, 1.45, shade)
        shade = np.where((u == 0) & (v > 0), 1.2, shade)
        shade = np.where(v == self._bh - 1, 0.55, shade)
        shade = np.where((u == self._bw - 1) & (v < self._bh - 1) & (v > 0), 0.75, shade)
        if self._bh >= 3:
            shade = np.where((v == 1) & (u > 0) & (u < self._bw - 1), 1.15, shade)
        self._shade = np.where(inside, shade, 1.0).astype(np.float32)
        self._diag = ((np.arange(w)[None, :] + 3 * np.arange(h)[:, None]) % 512).astype(np.int32)
        self._wall_h = min(h, self._oy + R * self._py_)
        self._cracked = np.zeros((h, w), dtype=bool)
        crack_pat = ((u + 2 * v) % 5 == 0) | ((u - v) % 7 == 0)
        self._crack_mask = inside & crack_pat & (u > 0) & (v > 0)

    def _new_wall(self) -> None:
        R, C = self._ROWS, self._cols
        rng = self._rng
        rr, cc = np.meshgrid(np.arange(R), np.arange(C), indexing="ij")
        pat = self._level % 5
        mid = (C - 1) / 2
        if pat == 0:
            on = np.ones((R, C), dtype=bool)
        elif pat == 1:  # diamonds
            p = max(4, C // 6)
            on = np.abs(cc % p - (p - 1) / 2) / (p / 2) + np.abs(rr - (R - 1) / 2) / (R / 2) <= 1.05
        elif pat == 2:  # rolling wave
            on = np.abs(rr - (R - 1) / 2 - (R / 2.5) * np.sin(cc * 0.35)) <= 1.4
        elif pat == 3:  # chequered blocks
            on = ((cc // 3) + (rr // 2)) % 2 == 0
        else:  # arch
            on = (np.abs(cc - mid) / (mid + 1) + (R - 1 - rr) / R * 0.6) > 0.35
        kind = np.where(on, _NORMAL, _EMPTY)
        steel = on & (rr == 0) & (cc % 4 == 1) if pat != 3 else on & (rr % 2 == 0) & (cc % 3 == 1)
        kind = np.where(steel, _STEEL, kind)
        bombs = on & ~steel & (rng.random_sample((R, C)) < 0.045)
        kind = np.where(bombs, _BOMB, kind)
        self._kind = kind.astype(np.int8)
        self._hp = np.where(kind == _STEEL, 2, 1).astype(np.int8)
        self._cracked[:] = False
        self._appear = (cc + rr * 0.5).astype(np.float32) / max(1, C) * 1.6  # fade-in delay
        self._wall_t = 0.0
        self._hue = (rr + self._level) % 5
        self._rows_of = rr

    def _serve(self) -> None:
        self._balls = [[self._paddle_x, self._paddle_y - 2.0, 0.0, 0.0]]
        self._state = "serve"
        self._timer = 0.9
        # Serve from under the middle of what's left of the wall (not from
        # wherever the paddle happens to be), within the central 60%
        w = self._w
        alive = (self._kind != _EMPTY).any(axis=0)
        if alive.any():
            cols = np.nonzero(alive)[0]
            x = self._ox + float(cols.mean()) * self._px_ + self._bw / 2
        else:
            x = w / 2
        x += self._rng.uniform(-0.12, 0.12) * w
        self._serve_x = min(w * 0.8, max(w * 0.2, x))

    def _speed(self) -> float:
        sp = self._SPEED * self._s * (1.0 + 0.08 * min(self._level, 6))
        return sp * (0.65 if self._slow > 0 else 1.0)

    # ------------------------------------------------------------ simulation

    def _emit(
        self, x: float, y: float, n: int, col: np.ndarray, spd: float, up: float = 0.0
    ) -> None:
        rng = self._rng
        slot = (self._pn + np.arange(n)) % len(self._px)
        self._pn = int((self._pn + n) % len(self._px))
        a = rng.uniform(0, math.tau, n)
        v = rng.uniform(0.3, 1.0, n) * spd
        self._px[slot] = x + rng.uniform(-self._bw / 2, self._bw / 2, n)
        self._py[slot] = y
        self._pvx[slot] = np.cos(a) * v
        self._pvy[slot] = np.sin(a) * v * 0.6 - up
        self._pl[slot] = rng.uniform(0.5, 1.2, n)
        self._pc[slot] = col

    def _brick_centre(self, r: int, c: int) -> tuple[float, float]:
        return self._ox + c * self._px_ + self._bw / 2, self._oy + r * self._py_ + self._bh / 2

    def _hit(self, r: int, c: int) -> None:
        k = int(self._kind[r, c])
        if k == _EMPTY:
            return
        x, y = self._brick_centre(r, c)
        col = self._brick_cols[r * self._cols + c]
        self._hp[r, c] -= 1
        if self._hp[r, c] > 0:  # steel cracks first
            x0 = self._ox + c * self._px_
            y0 = self._oy + r * self._py_
            self._cracked[y0 : y0 + self._bh, x0 : x0 + self._bw] = True
            self._emit(x, y, 4, self._spark_col, 40 * self._s)
            self._score += 5
            return
        self._kind[r, c] = _EMPTY
        y0 = self._oy + r * self._py_
        x0 = self._ox + c * self._px_
        self._cracked[y0 : y0 + self._bh, x0 : x0 + self._bw] = False
        self._score += 10 if k == _NORMAL else 25
        self._emit(x, y, 7, col, 45 * self._s)
        if k == _BOMB:
            self._emit(x, y, 18, self._spark_col, 90 * self._s)
            self._flash = max(self._flash, 0.5)
            self._shake = max(self._shake, 0.25)
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    rr, cc = r + dr, c + dc
                    if (dr or dc) and 0 <= rr < self._ROWS and 0 <= cc < self._cols:
                        self._pending.append((self._time + 0.12, rr, cc))
        elif self._rng.random_sample() < self._DROP_P and len(self._caps) < 4:
            self._caps.append([x, y, float(self._rng.randint(0, 4))])

    def _paddle_w(self) -> float:
        return (26.0 if self._wide <= 0 else 44.0) * self._s

    def _step(self, dt: float) -> None:
        self._time += dt
        rng = self._rng
        w, h, s = self._w, self._h, self._s
        self._flash = max(0.0, self._flash - dt * 2.0)
        self._shake = max(0.0, self._shake - dt)
        self._wall_t += dt
        for name in ("_wide", "_laser", "_slow"):
            setattr(self, name, max(0.0, getattr(self, name) - dt))

        # Bomb chain reactions
        if self._pending:
            due = [p for p in self._pending if p[0] <= self._time]
            self._pending = [p for p in self._pending if p[0] > self._time]
            for _, r, c in due:
                if self._kind[r, c] != _EMPTY:
                    self._hp[r, c] = 1
                    self._hit(r, c)

        # Particles
        a = self._pl > 0
        if a.any():
            self._pvy[a] += 90 * s * dt
            self._px[a] += self._pvx[a] * dt
            self._py[a] += self._pvy[a] * dt
            self._pl[a] -= dt * 0.9

        if self._state == "clear":
            self._timer -= dt
            if self._timer <= 0:
                self._level += 1
                self._new_wall()
                self._serve()
            self._move_paddle(dt, None)
            return
        if self._state == "over":
            self._timer -= dt
            if self._timer <= 0:
                self._level = 0
                self._score = 0
                self._lives = 3
                self._new_wall()
                self._serve()
            return

        # Paddle autopilot
        pw = self._paddle_w()
        py = self._paddle_y
        best, eta_best = None, 1e9
        for b in self._balls:
            if b[3] > 0:
                eta = (py - b[1]) / b[3]
                if eta < eta_best:
                    best, eta_best = b, eta
        target = None
        if self._state == "serve":
            target = self._serve_x
        elif best is not None and eta_best < 1.4:
            x = best[0] + best[2] * eta_best
            for _ in range(8):  # unfold wall bounces
                if x < 0:
                    x = -x
                elif x > w:
                    x = 2 * w - x
                else:
                    break
            target = x - self._aim_offset(x) * pw / 2
        elif self._caps:
            cap = max(self._caps, key=lambda c: c[1])
            target = cap[0]
        elif self._balls:
            target = self._balls[0][0] + math.sin(self._time * 1.7) * 14 * s
        self._move_paddle(dt, target)

        if self._state == "serve":
            self._balls[0][0] = self._paddle_x + pw * 0.15
            self._balls[0][1] = py - 2.0
            self._timer -= dt
            if self._timer <= 0 and abs(self._paddle_x - self._serve_x) < 2:
                self._state = "play"
                sp = self._speed()
                ang = rng.uniform(-0.6, 0.6)
                self._balls[0][2] = sp * math.sin(ang)
                self._balls[0][3] = -sp * math.cos(ang)
            return

        # Lasers
        if self._laser > 0:
            self._laser_cd -= dt
            if self._laser_cd <= 0:
                self._laser_cd = 0.35
                for side in (-1, 1):
                    self._bolts.append([self._paddle_x + side * (pw / 2 - 2), py - 1.0])
        keep = []
        for bl in self._bolts:
            bl[1] -= 200 * s * dt
            r, c = self._cell_at(bl[0], bl[1])
            if r is not None and self._kind[r, c] != _EMPTY:
                self._hit(r, c)
                self._emit(bl[0], bl[1], 3, self._laser_col, 30 * s)
                continue
            if bl[1] > -2:
                keep.append(bl)
        self._bolts = keep

        # Balls, sub-stepped so they never skip a brick
        sp = self._speed()
        steps = max(1, int(math.ceil(sp * dt / 1.0)))
        sub = dt / steps
        for b in self._balls:
            vn = math.hypot(b[2], b[3]) or 1.0
            b[2] *= sp / vn
            b[3] *= sp / vn
            for _ in range(steps):
                ox, oy = b[0], b[1]
                b[0] += b[2] * sub
                b[1] += b[3] * sub
                if b[0] < 1:
                    b[0], b[2] = 1.0, abs(b[2])
                elif b[0] > w - 2:
                    b[0], b[2] = w - 2.0, -abs(b[2])
                if b[1] < 1:
                    b[1], b[3] = 1.0, abs(b[3])
                r, c = self._cell_at(b[0], b[1])
                if r is not None and self._kind[r, c] != _EMPTY:
                    r0, c0 = self._cell_at(ox, b[1])
                    self._hit(r, c)
                    if r0 is not None and (r0, c0) == (r, c):
                        b[3] = -b[3]  # came in vertically
                    else:
                        b[2] = -b[2]
                    b[0], b[1] = ox, oy
                if (
                    b[3] > 0
                    and py - 1 <= b[1] <= py + self._ph
                    and abs(b[0] - self._paddle_x) <= pw / 2 + 1
                ):
                    hit = max(-1.0, min(1.0, (b[0] - self._paddle_x) / (pw / 2)))
                    ang = hit * 1.05
                    if abs(ang) < 0.18:
                        ang = 0.18 if ang >= 0 else -0.18
                    b[2] = sp * math.sin(ang)
                    b[3] = -sp * math.cos(ang)
                    b[1] = py - 1.5
                    self._emit(b[0], py, 3, self._paddle_col, 25 * s, up=20 * s)
        self._balls = [b for b in self._balls if b[1] < h + 2]
        self._trail = [(b[0], b[1], self._time) for b in self._balls] + [
            p for p in self._trail if self._time - p[2] < 0.25
        ][:60]

        # Capsules
        keep = []
        for cap in self._caps:
            cap[1] += 22 * s * dt
            if py - 2 <= cap[1] <= py + 2 and abs(cap[0] - self._paddle_x) <= pw / 2 + 2:
                self._power(int(cap[2]))
                continue
            if cap[1] < h + 2:
                keep.append(cap)
        self._caps = keep

        if not self._balls:
            self._lives -= 1
            self._flash = 0.6
            self._caps, self._bolts = [], []
            self._wide = self._laser = self._slow = 0.0
            if self._lives <= 0:
                self._state = "over"
                self._timer = 3.0
                self._collapse()
            else:
                self._serve()
        elif not (self._kind != _EMPTY).any():
            self._state = "clear"
            self._timer = 1.8
            self._flash = 1.0
            self._balls, self._caps, self._bolts = [], [], []
            self._score += 500

    def _power(self, k: int) -> None:
        self._emit(
            self._paddle_x, self._paddle_y, 12, self._cap_cols[k], 40 * self._s, up=30 * self._s
        )
        if k == _WIDE:
            self._wide = 12.0
        elif k == _LASER:
            self._laser = 6.0
        elif k == _SLOW:
            self._slow = 10.0
        else:
            new = []
            for b in self._balls:
                for da in (-0.45, 0.45):
                    if len(self._balls) + len(new) >= self._MAX_BALLS:
                        break
                    ca, sa = math.cos(da), math.sin(da)
                    new.append([b[0], b[1], b[2] * ca - b[3] * sa, b[2] * sa + b[3] * ca])
            self._balls += new

    def _collapse(self) -> None:
        """Game over: the whole wall comes down."""
        R, C = self._ROWS, self._cols
        for r in range(R):
            for c in range(C):
                if self._kind[r, c] != _EMPTY:
                    x, y = self._brick_centre(r, c)
                    self._emit(x, y, 2, self._brick_cols[r * C + c], 30 * self._s)
        self._kind[:] = _EMPTY
        self._cracked[:] = False
        self._shake = 0.6

    def _aim_offset(self, land_x: float) -> float:
        """Where on the paddle to take the ball so it heads for the remaining bricks."""
        alive = (self._kind != _EMPTY).any(axis=0)
        if not alive.any():
            return 0.0
        cols = np.nonzero(alive)[0]
        cx = self._ox + cols * self._px_ + self._bw / 2
        # Prefer bricks lower in the wall and nearer, with a slow drift for variety
        tx = float(cx[np.argmin(np.abs(cx - land_x - 120 * self._s * math.sin(self._time * 0.23)))])
        dy = max(8.0, self._paddle_y - self._wall_h)
        ang = math.atan2(tx - land_x, dy * 1.6)
        return max(-0.9, min(0.9, ang / 1.05))

    def _move_paddle(self, dt: float, target: float | None) -> None:
        pw = self._paddle_w()
        if target is None:
            target = self._w / 2 + math.sin(self._time * 0.8) * self._w * 0.1
        target = min(self._w - pw / 2, max(pw / 2, target))
        d = target - self._paddle_x
        mv = self._PADDLE_SPEED * self._s * dt
        self._paddle_x += max(-mv, min(mv, d))

    def _cell_at(self, x: float, y: float) -> tuple[int | None, int]:
        xi, yi = int(math.floor(x)) - self._ox, int(math.floor(y)) - self._oy
        if xi < 0 or yi < 0:
            return None, 0
        c = xi // self._px_
        r = yi // self._py_
        if r >= self._ROWS or c >= self._cols:
            return None, 0
        # The 1px mortar gaps count as part of the brick to their left/above
        return r, c

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)

        def boost(c: np.ndarray) -> np.ndarray:
            m = max(float(c.max()), 1.0)
            return np.clip(c * (200.0 / m) * 0.8 + 30, 0, 255)

        # Dark backdrop: faint dot grid and a soft glow rising from the paddle line
        Y = np.arange(h, dtype=np.float32)[:, None]
        X = np.arange(w, dtype=np.float32)[None, :]
        base = dim * 0.35 + 4
        bg = np.broadcast_to(base, (h, w, 3)).astype(np.float32).copy()
        grid = ((X % 8 == 0) & (Y % 8 == 4)).astype(np.float32)
        bg += grid[..., None] * (sec * 0.12 + 10)
        bg += (
            np.exp(-((h - 1 - Y) / max(1.0, 10 * self._s)))[..., None]
            * (pri * 0.12 + 6)
            * np.ones((1, w, 1))
        )
        self._bg = bg
        ramp = np.stack(
            [boost(hi), boost(acc), boost(pri), boost(sec), boost(pri * 0.5 + acc * 0.5)]
        )
        self._ramp = ramp * 0.82
        self._row_fall = np.linspace(1.0, 0.62, self._ROWS, dtype=np.float32)[:, None]
        self._steel = np.array((150, 160, 175), np.float32) * 0.85 + boost(sec) * 0.15
        self._bomb = np.array((255, 120, 30), np.float32) * 0.7 + boost(acc) * 0.3
        self._spark_col = np.array((255, 220, 150), np.float32) * 0.7 + boost(acc) * 0.3
        self._laser_col = np.array((255, 70, 70), np.float32) * 0.6 + boost(pri) * 0.4
        self._paddle_col = boost(hi) * 0.6 + boost(sec) * 0.4
        self._ball_k = glow_kernel(
            max(2, int(round(4 * self._s))), boost(hi) * 0.6 + 60, 1.4 * self._s
        )
        self._ball_col = np.array((255, 255, 255), np.float32) * 0.6 + boost(hi) * 0.4
        self._cap_cols = [boost(sec), boost(acc), self._laser_col, boost(hi)]
        self._digit_col = boost(sec) * 0.35
        lut = np.zeros(512, np.float32)
        lut[:40] = np.sin(np.linspace(0, math.pi, 40)) ** 2
        self._sheen_lut = lut

    # ------------------------------------------------------------------ draw

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        self._build_bg(palette)  # step needs palette colours for particles
        if self._last_t is None or t < self._last_t:
            dt = 1 / 30
        else:
            dt = min(0.1, t - self._last_t)
        self._last_t = t
        if dt > 0:
            self._step(dt)

        frame = self._bg.copy()
        self._draw_wall(frame)
        self._draw_score(frame)
        self._draw_particles(frame)
        self._draw_caps(frame)
        self._draw_paddle(frame)
        self._draw_balls(frame)
        if self._flash > 0 and self.flash_enabled:
            frame += self._flash * 0.25 * self._ramp[0]
        if self._shake > 0 and self.shake_enabled and w > 4:
            k = int(round(self._shake * 4 * math.sin(self._time * 70)))
            if k:
                frame = np.roll(frame, k, axis=1)
        np.clip(frame, 0, 255, out=frame)
        return frame.astype(np.uint8)

    @property
    def _brick_cols(self) -> np.ndarray:
        """Per-brick base colour (plus a transparent slot at the end)."""
        R, C = self._ROWS, self._cols
        cols = self._ramp[self._hue.ravel()] * self._row_fall[self._rows_of.ravel()]
        k = self._kind.ravel()
        cols = np.where((k == _STEEL)[:, None], self._steel, cols)
        cols = np.where((k == _BOMB)[:, None], self._bomb, cols)
        return np.concatenate([cols, np.zeros((1, 3), np.float32)])[: R * C + 1]

    def _draw_wall(self, frame: np.ndarray) -> None:
        R, C = self._ROWS, self._cols
        wh = self._wall_h
        if wh <= 0:
            return
        cols = self._brick_cols
        k = self._kind.ravel()
        # Fade-in for a new wall, a pulse on bombs
        a = np.clip((self._wall_t - self._appear.ravel()) * 3.0, 0, 1) * (k != _EMPTY)
        pulse = 1.0 + 0.35 * math.sin(self._time * 8)
        cols = cols.copy()
        cols[: R * C][k == _BOMB] *= pulse
        alpha = np.concatenate([a, [0.0]]).astype(np.float32)
        cell = self._cell[:wh]
        al = np.take(alpha, cell)
        col = np.take(cols, cell, axis=0) * self._shade[:wh, :, None]
        # A sheen sweeps across the wall every few seconds
        pos = int(self._time * 90) % 512
        sheen = np.take(self._sheen_lut, (self._diag[:wh] - pos) % 512)
        col += sheen[..., None] * 70.0
        col = np.where(
            self._cracked[:wh, :, None] & self._crack_mask[:wh, :, None], col * 0.35, col
        )
        reg = frame[:wh]
        reg += (col - reg) * al[..., None]

    def _draw_paddle(self, frame: np.ndarray) -> None:
        if self._state == "over":
            return
        w = self._w
        pw = self._paddle_w()
        x0 = int(round(self._paddle_x - pw / 2))
        x1 = int(round(self._paddle_x + pw / 2))
        y0, y1 = self._paddle_y, min(self._h, self._paddle_y + self._ph)
        xa, xb = max(0, x0), min(w, x1)
        if xb <= xa or y0 >= self._h:
            return
        frame[y0:y1, xa:xb] = self._paddle_col
        if y1 - y0 >= 3:
            frame[y1 - 1, xa:xb] = self._paddle_col * 0.55
        frame[y0, xa:xb] = np.minimum(self._paddle_col * 1.4 + 30, 255)
        for xe in (x0, x1 - 1):  # rounded, darker end caps
            if 0 <= xe < w:
                frame[y0:y1, xe] = self._paddle_col * 0.5
        if self._laser > 0:
            for xe in (x0 + 1, x1 - 2):
                if 0 <= xe < w and y0 - 1 >= 0:
                    frame[y0 - 1, xe] = self._laser_col
        for bl in self._bolts:
            bx, by = int(bl[0]), int(bl[1])
            if 0 <= bx < w:
                frame[max(0, by) : max(0, min(self._h, by + 3)), bx] += self._laser_col

    def _draw_balls(self, frame: np.ndarray) -> None:
        w, h = self._w, self._h
        for x, y, t0 in self._trail:
            f = 1.0 - (self._time - t0) / 0.25
            xi, yi = int(x), int(y)
            if 0 <= xi < w and 0 <= yi < h and f > 0:
                frame[yi, xi] += self._ball_col * 0.25 * f
        for b in self._balls:
            xi, yi = int(b[0]), int(b[1])
            add_kernel(frame, self._ball_k, xi, yi, 1.0)
            frame[
                max(0, yi - 1) : max(0, min(h, yi + 1)), max(0, xi - 1) : max(0, min(w, xi + 1))
            ] = self._ball_col

    def _draw_caps(self, frame: np.ndarray) -> None:
        w, h, s = self._w, self._h, self._s
        hw = max(1, int(round(3 * s)))
        blink = 0.75 + 0.25 * math.sin(self._time * 10)
        for x, y, k in self._caps:
            xi, yi = int(x), int(y)
            x0, x1 = max(0, xi - hw), min(w, xi + hw + 1)
            y0, y1 = max(0, yi - 1), min(h, yi + 1)
            if x1 > x0 and y1 > y0:
                col = self._cap_cols[int(k)]
                frame[y0:y1, x0:x1] = col * 0.7
                frame[y0, x0:x1] = col * blink + 40
                if 0 <= xi < w:
                    frame[y0:y1, xi] = 255.0

    def _draw_particles(self, frame: np.ndarray) -> None:
        a = self._pl > 0
        if not a.any():
            return
        xi = self._px[a].astype(np.int32)
        yi = self._py[a].astype(np.int32)
        m = (xi >= 0) & (xi < self._w) & (yi >= 0) & (yi < self._h)
        if not m.any():
            return
        col = self._pc[a][m] * np.clip(self._pl[a][m], 0, 1)[:, None]
        np.add.at(frame, (yi[m], xi[m]), col)

    def _draw_score(self, frame: np.ndarray) -> None:
        h, w = self._h, self._w
        if h < 20 or w < 60:
            return
        y0 = h - 6
        x = 2
        for ch in str(self._score):
            for dy, row in enumerate(_DIGITS[ch]):
                for dx, bit in enumerate(row):
                    if bit == "1":
                        frame[y0 + dy, x + dx] += self._digit_col
            x += 4
        for i in range(max(0, self._lives - 1)):  # spare balls
            xe = w - 4 - i * 4
            frame[h - 4 : h - 2, xe : xe + 2] += self._digit_col * 1.5


breakout = _BreakoutEffect()
