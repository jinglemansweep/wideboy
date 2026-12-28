from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import add_kernel, glow_kernel

# Parts. '#' body, '+' lit, '-' shaded, 'k' dark detail, 'w' white detail
_BLANK = [
    "          ",
    "          ",
    "          ",
    " ++++++++ ",
    " ######## ",
    " ######-- ",
    " ------- -",
]
_SHAPES = (
    [  # gear
        "   #  #   ",
        " ######## ",
        "##++###-##",
        " #+#kk#-# ",
        "##+#kk#-##",
        " ###--### ",
        "   #  #   ",
    ],
    [  # tin can
        " ++++++++ ",
        " #++###-# ",
        " #+####-# ",
        " kkkkkkkk ",
        " #+####-# ",
        " #+####-# ",
        " -------- ",
    ],
    [  # toy duck
        "     ++   ",
        "    #+wk  ",
        "    ####kk",
        " +  ###   ",
        "#++#####  ",
        " ######-  ",
        "  -----   ",
    ],
    [  # ball
        "   ++++   ",
        "  ++####  ",
        " ++###kk# ",
        " +###kk#- ",
        " #####--- ",
        "  ##----  ",
        "   ----   ",
    ],
    [  # toy robot
        "    kk    ",
        "  ++++++  ",
        "  #w##w-  ",
        "  ######  ",
        " k+####-k ",
        "  #+##--  ",
        "  k    k  ",
    ],
)
_SPR_H, _SPR_W = 7, 10

# Indexing cycle: the belt moves one station on, then dwells while every
# station does its job
_MOVE = 1.5
_DWELL = 1.5
_CYCLE = _MOVE + _DWELL
_SLOTS = 8
_CRATE_CAP = 6


def _masks(art: list[str]) -> dict[str, np.ndarray]:
    arr = np.array([list(r.ljust(_SPR_W)[:_SPR_W]) for r in art])
    return {ch: arr == ch for ch in "#+-kw"}


_BLANK_M = _masks(_BLANK)
_SHAPE_M = [_masks(a) for a in _SHAPES]


class _Item:
    __slots__ = ("slot", "x", "y", "vy", "kind", "stage", "paint", "col", "gloss", "bad", "state")

    def __init__(self, x: float, y: float) -> None:
        self.slot = 0
        self.x, self.y, self.vy = x, y, 0.0
        self.kind = -1  # -1 blank, else a shape
        self.stage = 0
        self.paint = 0.0
        self.col = 0
        self.gloss = 0.0
        self.bad = False
        self.state = "drop"  # drop / belt / held / reject / crate


class _ConveyorEffect(Effect):
    """A night shift on a little factory production line.

    The belt indexes one station along, pauses while every station works at
    once, then moves on again. A hopper drops a blank; a press slams down
    and stamps it into a gear, a tin, a toy duck, a ball or a robot in a
    burst of sparks; a booth sprays it with paint; it glows under a drying
    lamp; a laser scanner sweeps it, and a stack light shows green or red.
    Rejects drop through a trapdoor into a bin with a red beacon spinning.
    An overhead gantry picks the good ones off the end and packs them into
    a crate, and a full crate is lidded and slides away for an empty one.
    """

    name = "conveyor"
    default_palette = "neon"
    tags = ("linear", "retro")
    capture_at = 31.85

    _REJECT_P = 0.09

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
        self._pitch = w / _SLOTS
        self._k = k = max(1, int(round(2 * s)))
        self._iw, self._ih = _SPR_W * k, _SPR_H * k
        self._masks = [
            {ch: np.kron(m[ch], np.ones((k, k), dtype=bool)) for ch in m}
            for m in [_BLANK_M] + _SHAPE_M
        ]
        self._belt_y = int(round(h * 0.70))  # belt top surface
        self._rail_y = max(1, int(round(5 * s)))
        self._items: list[_Item] = []
        self._clock = 0.0
        self._cycle_n = 0
        self._shake = 0.0
        self._crate_n = 0
        self._crate_x = 0.0  # slide offset of the crate
        self._crate_state = "fill"  # fill / out / in
        self._crate_t = 0.0
        self._lamp = 0  # 0 off, 1 green, 2 red
        self._beacon = 0.0
        self._flap = 0.0
        self._held: _Item | None = None
        self._gx = self._slot_x(6) + self._iw / 2
        self._gdepth = 0.0
        self._bin_n = 0
        n = 260
        self._px = np.zeros(n, dtype=np.float32)
        self._py = np.zeros(n, dtype=np.float32)
        self._pvx = np.zeros(n, dtype=np.float32)
        self._pvy = np.zeros(n, dtype=np.float32)
        self._pl = np.zeros(n, dtype=np.float32)
        self._pg = np.zeros(n, dtype=np.float32)  # gravity per particle
        self._pc = np.zeros((n, 3), dtype=np.float32)
        self._pn = 0
        # Prefill the line so it starts mid-shift
        for k in range(_SLOTS - 2):
            it = _Item(self._slot_x(k), self._belt_y - self._ih)
            it.slot, it.state = k, "belt"
            self._advance(it, k)
            self._items.append(it)
        self._last_t = None
        self._bg_key = None

    def _advance(self, it: _Item, upto: int) -> None:
        """Bring a pre-placed item up to what it would look like at slot upto."""
        rng = self._rng
        if upto >= 1:
            it.kind, it.stage = int(rng.randint(0, len(_SHAPES))), 1
        if upto >= 2:
            it.paint, it.col = 1.0, int(rng.randint(0, 4))
        if upto >= 3:
            it.gloss = 1.0

    def _slot_x(self, k: float) -> float:
        return (k + 0.5) * self._pitch - self._iw / 2

    # ------------------------------------------------------------ simulation

    def _emit(self, x, y, n, col, spd, grav=60.0, life=0.6, up=0.0, spread=math.tau) -> None:
        rng = self._rng
        slot = (self._pn + np.arange(n)) % len(self._px)
        self._pn = int((self._pn + n) % len(self._px))
        a = rng.uniform(-spread / 2, spread / 2, n) - math.pi / 2
        v = rng.uniform(0.3, 1.0, n) * spd
        self._px[slot] = x
        self._py[slot] = y
        self._pvx[slot] = np.cos(a) * v
        self._pvy[slot] = np.sin(a) * v - up
        self._pl[slot] = rng.uniform(0.5, 1.0, n) * life
        self._pg[slot] = grav * self._s
        self._pc[slot] = col

    def _phase(self) -> tuple[str, float]:
        c = self._clock % _CYCLE
        return ("move", c / _MOVE) if c < _MOVE else ("dwell", c - _MOVE)

    def _step(self, dt: float) -> None:
        s = self._s
        prev_phase, prev_p = self._phase()
        self._clock += dt
        phase, p = self._phase()
        self._shake = max(0.0, self._shake - dt * 4)
        self._beacon = max(0.0, self._beacon - dt * 0.4)
        by = self._belt_y

        # Start of a dwell: everything on the belt has moved one slot along
        if phase == "dwell" and prev_phase == "move":
            self._cycle_n += 1
            for it in self._items:
                if it.state == "belt":
                    it.slot += 1
            # The hopper drops a fresh blank
            it = _Item(self._slot_x(0), by - 30 * s)
            self._items.append(it)
            self._lamp = 0
        if phase == "move" and prev_phase == "dwell":
            self._flap = 0.0

        ease = 0.5 - 0.5 * math.cos(math.pi * min(1.0, p)) if phase == "move" else 0.0
        for it in list(self._items):
            if it.state == "belt":
                it.x = self._slot_x(it.slot + ease)
                it.y = by - self._ih
                if phase == "dwell":
                    self._station(it, p, prev_p if prev_phase == "dwell" else -1.0, dt)
            elif it.state in ("drop", "reject"):
                it.vy += 160 * s * dt
                it.y += it.vy * dt
                floor = by - self._ih if it.state == "drop" else self._h - self._ih - 4 * s
                if it.y >= floor:
                    it.y = floor
                    if it.state == "drop":
                        it.state = "belt"
                        self._emit(it.x + 5, by, 5, self._dust_col, 18 * s, grav=30)
                    else:
                        self._items.remove(it)
                        self._bin_n += 1
                        self._emit(it.x + 5, floor + 3, 6, self._spark_col, 25 * s)

        self._step_gantry(phase, p)
        self._step_crate(dt)

        a = self._pl > 0
        if a.any():
            self._pvy[a] += self._pg[a] * dt
            self._px[a] += self._pvx[a] * dt
            self._py[a] += self._pvy[a] * dt
            self._pl[a] -= dt

    def _crossed(self, p: float, prev: float, at: float) -> bool:
        return prev < at <= p

    def _station(self, it: _Item, p: float, prev: float, dt: float) -> None:
        rng = self._rng
        s = self._s
        cx = it.x + self._iw / 2
        by = self._belt_y
        if it.slot == 1 and self._crossed(p, prev, 0.3) and it.kind < 0:
            # Press: stamp the blank into a shape
            it.kind = int(rng.randint(0, len(_SHAPES)))
            it.stage = 1
            self._shake = 0.5
            self._emit(cx, by - 3, 18, self._spark_col, 70 * s, grav=110, life=0.7, spread=2.6)
        elif it.slot == 2:
            if 0.2 <= p <= 1.1:
                if it.paint == 0.0:
                    it.col = int(rng.randint(0, 4))
                it.paint = min(1.0, it.paint + dt / 0.8)
                if rng.random_sample() < 0.9:
                    nx = cx + rng.uniform(-5, 5) * s
                    self._emit(
                        nx,
                        by - 21 * s,
                        3,
                        self._paint_cols[it.col] * 0.6,
                        14 * s,
                        grav=25,
                        life=0.8,
                        spread=1.2,
                    )
        elif it.slot == 3:
            it.gloss = min(1.0, it.gloss + dt / 1.2)
            if rng.random_sample() < 0.3:
                self._emit(
                    cx + rng.uniform(-8, 8) * s,
                    by - 15 * s,
                    1,
                    self._steam_col,
                    8 * s,
                    grav=-12,
                    life=1.2,
                    spread=0.6,
                )
        elif it.slot == 4 and self._crossed(p, prev, 1.05):
            it.bad = rng.random_sample() < self._REJECT_P
            self._lamp = 2 if it.bad else 1
        elif it.slot == 5 and it.bad:
            if self._crossed(p, prev, 0.25):
                self._flap = 1.0
                it.state = "reject"
                it.vy = 0.0
                self._beacon = 1.0
        elif it.slot >= 7:
            # Missed by the gantry: falls off the end (shouldn't happen)
            it.state = "reject"

    def _gantry_pos(self, phase: str, p: float) -> tuple[float, float, str]:
        """Gantry gripper x, drop depth (0 up .. 1 down) and what it's doing."""
        pick_x = self._slot_x(6) + self._iw / 2
        crate_x = self._slot_x(7) + self._iw / 2
        t = p if phase == "dwell" else _DWELL + p * _MOVE  # time since dwell start
        if t < 0.35:
            return pick_x, t / 0.35, "down"
        if t < 0.7:
            return pick_x, 1 - (t - 0.35) / 0.35, "up"
        if t < 1.4:
            q = (t - 0.7) / 0.7
            q = q * q * (3 - 2 * q)
            return pick_x + (crate_x - pick_x) * q, 0.0, "across"
        if t < 1.7:
            return crate_x, (t - 1.4) / 0.3 * 0.6, "lower"
        if t < 2.0:
            return crate_x, 0.6 * (1 - (t - 1.7) / 0.3), "release"
        q = min(1.0, (t - 2.0) / 0.8)
        q = q * q * (3 - 2 * q)
        return crate_x + (pick_x - crate_x) * q, 0.0, "back"

    def _step_gantry(self, phase: str, p: float) -> None:
        gx, depth, mode = self._gantry_pos(phase, p)
        self._gx, self._gdepth = gx, depth
        if mode in ("down", "up") and depth > 0.8 and self._held is None and phase == "dwell":
            for it in self._items:
                if it.state == "belt" and it.slot == 6:
                    it.state = "held"
                    self._held = it
                    break
        if self._held is not None:
            it = self._held
            it.x = gx - self._iw / 2
            it.y = self._grip_y(depth) + 1
            if mode == "release":
                self._items.remove(it)
                self._held = None
                if self._crate_state == "fill":
                    self._crate_n += 1
                    self._emit(gx, self._belt_y - 2, 4, self._dust_col, 14 * self._s, grav=30)

    def _grip_y(self, depth: float) -> float:
        top = self._rail_y + 6 * self._s
        low = self._belt_y - self._ih - 1
        return top + (low - top) * depth

    def _step_crate(self, dt: float) -> None:
        if self._crate_state == "fill" and self._crate_n >= _CRATE_CAP and self._held is None:
            self._crate_state = "out"
            self._crate_t = 0.0
        if self._crate_state == "out":
            self._crate_t += dt
            self._crate_x = (self._crate_t / 1.0) ** 2 * self._pitch * 1.2
            if self._crate_t >= 1.0:
                self._crate_state = "in"
                self._crate_t = 0.0
                self._crate_n = 0
        elif self._crate_state == "in":
            self._crate_t += dt
            q = min(1.0, self._crate_t / 0.8)
            self._crate_x = (1 - q) ** 2 * self._pitch * 1.2
            if q >= 1.0:
                self._crate_state = "fill"
                self._crate_x = 0.0

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w, s = self._h, self._w, self._s
        P = self._pitch
        by = self._belt_y
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)

        def mix(base, col, f=0.2) -> np.ndarray:
            return np.array(base, dtype=np.float32) * (1 - f) + col * f

        def boost(c: np.ndarray) -> np.ndarray:
            return np.clip(c * (220.0 / max(float(c.max()), 1.0)) + 15, 0, 255)

        def rect(img, x0, y0, x1, y1, col):
            x0, x1 = max(0, int(x0)), min(w, int(x1))
            y0, y1 = max(0, int(y0)), min(h, int(y1))
            if x1 > x0 and y1 > y0:
                img[y0:y1, x0:x1] = col

        Y = np.arange(h, dtype=np.float32)[:, None]
        X = np.arange(w, dtype=np.float32)[None, :]
        # Factory wall: dark panels with seams and a row of high windows
        wall = mix((22, 24, 30), dim, 0.3)
        bg = np.broadcast_to(wall, (h, w, 3)).astype(np.float32).copy()
        bg *= (0.75 + 0.25 * (Y / h))[..., None]
        seam = (X % max(8, int(32 * s)) == 0) & (Y < by)
        bg[np.broadcast_to(seam, (h, w))] *= 0.7
        wy0, wy1 = int(9 * s), int(19 * s)
        for i in range(_SLOTS):
            cx = (i + 0.5) * P
            rect(bg, cx - 12 * s, wy0, cx + 12 * s, wy1, mix((16, 22, 40), sec, 0.1))
            rect(bg, cx - 0.5, wy0, cx + 0.5, wy1, wall * 0.6)
            rect(bg, cx - 12 * s, (wy0 + wy1) // 2, cx + 12 * s, (wy0 + wy1) // 2 + 1, wall * 0.6)
        # Work lamps hanging between stations, with warm cones of light
        lamp = mix((255, 210, 150), hi, 0.15)
        for i in range(1, _SLOTS):
            lx_ = i * P
            ly_ = int(14 * s)
            rect(bg, lx_ - 0.5, int(3 * s), lx_ + 0.5, ly_, wall * 0.5)
            rect(bg, lx_ - 3 * s, ly_, lx_ + 3 * s, ly_ + 2 * s, mix((60, 62, 70), dim, 0.2))
            rect(bg, lx_ - 2 * s, ly_ + 2 * s, lx_ + 2 * s, ly_ + 2 * s + 1, lamp)
            dy = Y - (ly_ + 2 * s)
            cone = (
                np.exp(-(((X - lx_) / (2 * s + np.maximum(dy, 0) * 0.55)) ** 2))
                * (dy > 0)
                * np.exp(-dy / (h * 0.6))
            )
            bg += cone[..., None] * lamp * 0.07
        # Pipes along the top
        rect(bg, 0, int(3 * s) - 1, w, int(3 * s) + 1, mix((60, 62, 70), dim, 0.2))
        # Floor with hazard stripes
        floor = mix((30, 30, 34), dim, 0.2)
        fy = h - max(2, int(4 * s))
        rect(bg, 0, fy, w, h, floor)
        stripe = ((X + Y) // max(2, int(3 * s)) % 2 == 0) & (Y >= fy) & (Y < fy + max(1, int(s)))
        bg[np.broadcast_to(stripe, (h, w))] = mix((200, 160, 30), acc, 0.15)
        # Belt frame and legs
        frame_col = mix((70, 74, 84), dim, 0.2)
        rect(bg, 0, by + 3, w, by + 5, frame_col)
        for x in np.arange(P * 0.5, w, P):
            rect(bg, x - 1, by + 5, x + 1, fy, frame_col * 0.8)
        # Station housings
        hous = mix((58, 64, 78), dim, 0.25)
        hous_d = hous * 0.65
        sx = [(k + 0.5) * P for k in range(_SLOTS)]
        # Hopper funnel over slot 0
        for y in range(int(6 * s), int(by - 32 * s)):
            q = (y - 6 * s) / max(1.0, by - 38 * s)
            half = 16 * s - 8 * s * q
            rect(bg, sx[0] - half, y, sx[0] + half, y + 1, hous if y % 4 else hous_d)
        rect(bg, sx[0] - 8 * s, by - 32 * s, sx[0] + 8 * s, by - 30 * s, hous_d)
        # Press frame over slot 1
        rect(bg, sx[1] - 17 * s, int(6 * s), sx[1] - 14 * s, by, hous)
        rect(bg, sx[1] + 14 * s, int(6 * s), sx[1] + 17 * s, by, hous)
        rect(bg, sx[1] - 17 * s, int(6 * s), sx[1] + 17 * s, int(11 * s), hous)
        # Paint booth hood over slot 2
        rect(bg, sx[2] - 14 * s, int(8 * s), sx[2] + 14 * s, by - 24 * s, hous)
        rect(bg, sx[2] - 1 * s, by - 24 * s, sx[2] + 1 * s, by - 21 * s, hous_d)
        # Drying lamp over slot 3
        rect(bg, sx[3] - 14 * s, int(8 * s), sx[3] + 14 * s, by - 22 * s, hous)
        lamp_col = mix((255, 120, 40), acc, 0.25)
        rect(bg, sx[3] - 12 * s, by - 22 * s, sx[3] + 12 * s, by - 21 * s, lamp_col)
        glow = np.exp(-(((X - sx[3]) / (13 * s)) ** 2)) * np.clip(
            1 - np.abs(Y - (by - 11 * s)) / (11 * s), 0, 1
        )
        bg += glow[..., None] * lamp_col * 0.3
        # Scanner arch over slot 4, with a stack light
        rect(bg, sx[4] - 14 * s, by - 24 * s, sx[4] - 12 * s, by, hous)
        rect(bg, sx[4] + 12 * s, by - 24 * s, sx[4] + 14 * s, by, hous)
        rect(bg, sx[4] - 14 * s, by - 24 * s, sx[4] + 14 * s, by - 22 * s, hous)
        rect(bg, sx[4] + 13 * s - 1, by - 33 * s, sx[4] + 13 * s + 1, by - 24 * s, hous_d)
        # Reject bin under slot 5
        bin_col = mix((140, 40, 40), pri, 0.15)
        rect(bg, sx[5] - 13 * s, by + 6 * s, sx[5] + 13 * s, fy, bin_col * 0.55)
        rect(bg, sx[5] - 13 * s, by + 6 * s, sx[5] + 13 * s, by + 7 * s, bin_col)
        # Gantry rail across slots 6-7
        rect(bg, sx[6] - 14 * s, self._rail_y, w, self._rail_y + max(1, int(2 * s)), hous)
        self._bg = bg.astype(np.float32)

        self._belt_cols = (mix((44, 44, 48), dim, 0.2), mix((70, 72, 78), dim, 0.2))
        self._roller_col = mix((95, 100, 110), dim, 0.2)
        self._metal = np.array((150, 156, 168), np.float32)
        self._blank_col = np.array((105, 100, 98), np.float32)
        self._paint_cols = [boost(c) for c in (pri, sec, acc, hi)]
        self._spark_col = mix((255, 210, 120), acc, 0.25)
        self._dust_col = np.array((70, 68, 64), np.float32)
        self._steam_col = np.array((90, 90, 95), np.float32)
        self._ram_col = mix((120, 126, 140), dim, 0.2)
        self._hous = hous
        self._laser_col = mix((255, 40, 40), pri, 0.3)
        self._green = np.array((40, 255, 90), np.float32)
        self._red = np.array((255, 40, 30), np.float32)
        self._crate_col = mix((150, 105, 60), dim, 0.15)
        self._glow_red = glow_kernel(max(2, int(round(6 * s))), (255, 40, 30), 2.5 * s)
        self._glow_grn = glow_kernel(max(2, int(round(4 * s))), (40, 255, 90), 1.8 * s)
        self._spark_k = glow_kernel(max(2, int(round(5 * s))), self._spark_col, 2.0 * s)

    # ------------------------------------------------------------------ draw

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        self._build_bg(palette)
        if self._last_t is None or t < self._last_t:
            dt = 1 / 30
        else:
            dt = min(0.1, t - self._last_t)
        self._last_t = t
        if dt > 0:
            self._step(dt)

        frame = self._bg.copy()
        self._draw_belt(frame)
        self._draw_crate(frame, back=True)
        for it in self._items:
            self._draw_item(frame, it)
        self._draw_stations(frame)
        self._draw_crate(frame, back=False)
        self._draw_particles(frame)
        if self._shake > 0 and self.shake_enabled and h > 4:
            k = int(round(self._shake * 2 * math.sin(self._clock * 80)))
            if k:
                frame = np.roll(frame, k, axis=0)
        np.clip(frame, 0, 255, out=frame)
        return frame.astype(np.uint8)

    def _belt_offset(self) -> float:
        phase, p = self._phase()
        e = 0.5 - 0.5 * math.cos(math.pi * p) if phase == "move" else 0.0
        return (self._cycle_n + e) * self._pitch

    def _draw_belt(self, frame: np.ndarray) -> None:
        w, by = self._w, self._belt_y
        off = self._belt_offset()
        if not (0 <= by < self._h - 3):
            return
        x = np.arange(w, dtype=np.float32)
        stripe = ((x - off) % 6 < 3)[:, None]
        frame[by : by + 3] = np.where(stripe, self._belt_cols[1], self._belt_cols[0])[None, :, :]
        frame[by] *= 1.25
        # Rollers turning under the belt
        ry = by + 3
        for rx in np.arange(4, w, 12):
            xi = int(rx)
            ang = off / 3.0
            frame[ry, xi - 1 : xi + 2] = self._roller_col
            dx = int(round(math.cos(ang)))
            if 0 <= xi + dx < w:
                frame[ry, xi + dx] = self._roller_col * 1.5

    def _item_rgb(self, it: _Item) -> tuple[dict[str, np.ndarray], np.ndarray]:
        if it.kind < 0:
            return self._masks[0], self._blank_col
        base = self._metal * (1 - it.paint) + self._paint_cols[it.col] * it.paint
        return self._masks[it.kind + 1], base

    def _draw_item(self, frame: np.ndarray, it: _Item) -> None:
        h, w = self._h, self._w
        m, base = self._item_rgb(it)
        x0, y0 = int(round(it.x)), int(round(it.y))
        xa, xb = max(0, x0), min(w, x0 + self._iw)
        ya, yb = max(0, y0), min(h, y0 + self._ih)
        if xb <= xa or yb <= ya:
            return
        sl = (slice(ya - y0, yb - y0), slice(xa - x0, xb - x0))
        reg = frame[ya:yb, xa:xb]
        lit = np.minimum(base * (1.3 + 0.3 * it.gloss) + 25 * it.gloss, 255)
        for ch, col in (
            ("#", base),
            ("+", lit),
            ("-", base * 0.6),
            ("k", base * 0.2 + 10),
            ("w", np.full(3, 240.0)),
        ):
            mk = m[ch][sl]
            if mk.any():
                reg[mk] = col

    def _draw_stations(self, frame: np.ndarray) -> None:
        h, w, s = self._h, self._w, self._s
        P, by = self._pitch, self._belt_y
        phase, p = self._phase()
        sx = [(k + 0.5) * P for k in range(_SLOTS)]

        def rect(x0, y0, x1, y1, col, add=False):
            x0, x1 = max(0, int(x0)), min(w, int(x1))
            y0, y1 = max(0, int(y0)), min(h, int(y1))
            if x1 > x0 and y1 > y0:
                if add:
                    frame[y0:y1, x0:x1] += col
                else:
                    frame[y0:y1, x0:x1] = col

        # Press ram: slams down at 0.3 s into the dwell, then rises
        top = 11 * s
        if phase == "dwell":
            if p < 0.3:
                q = (p / 0.3) ** 2
            elif p < 0.45:
                q = 1.0
            else:
                q = max(0.0, 1 - (p - 0.45) / 0.7)
        else:
            q = 0.0
        low = by - self._ih - 1
        ram_y = top + (low - 4 * s - top) * q
        rect(sx[1] - 2 * s, top, sx[1] + 2 * s, ram_y, self._ram_col * 0.8)
        rect(sx[1] - 12 * s, ram_y, sx[1] + 12 * s, ram_y + 4 * s, self._ram_col)
        rect(sx[1] - 12 * s, ram_y + 4 * s - 1, sx[1] + 12 * s, ram_y + 4 * s, self._ram_col * 0.6)
        if phase == "dwell" and 0.28 < p < 0.4:
            add_kernel(frame, self._spark_k, int(sx[1]), int(by - 3), 1.0)
        # Scanner beam sweeps across slot 4 during the dwell
        if phase == "dwell" and 0.1 < p < 1.05:
            bx = sx[4] - 11 * s + (p - 0.1) / 0.95 * 22 * s
            xi = int(bx)
            if 0 <= xi < w:
                frame[int(by - 22 * s) : by, xi] += self._laser_col * 0.9
                if xi + 1 < w:
                    frame[int(by - 22 * s) : by, xi + 1] += self._laser_col * 0.3
        # Stack light
        lx, ly = int(sx[4] + 13 * s), int(by - 34 * s)
        if 0 <= ly < h:
            if self._lamp == 1:
                add_kernel(frame, self._glow_grn, lx, ly, 1.0)
                rect(lx - 1, ly - 1, lx + 2, ly + 1, self._green)
            elif self._lamp == 2 and int(self._clock * 6) % 2 == 0:
                add_kernel(frame, self._glow_red, lx, ly, 1.0)
                rect(lx - 1, ly - 1, lx + 2, ly + 1, self._red)
            else:
                rect(lx - 1, ly - 1, lx + 2, ly + 1, self._hous * 0.8)
        # Trapdoor and the spinning beacon over the reject bin
        if self._flap > 0:
            rect(sx[5] - 10 * s, by, sx[5] + 10 * s, by + 3, np.full(3, 4.0))
        if self._beacon > 0:
            bxi, byi = int(sx[5] + 12 * s), int(h - 14 * s)
            f = 0.5 + 0.5 * math.sin(self._clock * 14)
            add_kernel(frame, self._glow_red, bxi, byi, self._beacon * f * 1.2)
        # Gantry carriage and gripper
        gx = self._gx
        gy = self._grip_y(self._gdepth)
        rect(gx - 5 * s, self._rail_y, gx + 5 * s, self._rail_y + 4 * s, self._ram_col)
        rect(gx - 0.5, self._rail_y + 4 * s, gx + 1, gy, self._ram_col * 0.8)
        grip_open = self._held is None
        jaw = 12 * s if grip_open else 10 * s
        rect(gx - jaw, gy - 1, gx + jaw + 1, gy, self._ram_col)
        rect(gx - jaw, gy, gx - jaw + 1, gy + 3 * s, self._ram_col)
        rect(gx + jaw, gy, gx + jaw + 1, gy + 3 * s, self._ram_col)

    def _draw_crate(self, frame: np.ndarray, back: bool) -> None:
        h, w, s = self._h, self._w, self._s
        cx = self._slot_x(7) + self._iw / 2 + self._crate_x
        cw = 15 * s
        top = self._belt_y - 8 * s
        bot = h - max(2, int(4 * s))
        x0, x1 = max(0, int(cx - cw)), min(w, int(cx + cw))
        if x1 <= x0:
            return
        y0, y1 = max(0, int(top)), min(h, int(bot))
        if back:
            frame[y0:y1, x0:x1] = self._crate_col * 0.35
            # Contents peeking over the rim
            n = self._crate_n
            for i in range(min(n, _CRATE_CAP)):
                px = int(cx - cw + 2 + (i % 3) * (cw * 2 - 4) / 3)
                py = int(top - 1 - (i // 3) * 2)
                c = self._paint_cols[i % 4]
                if 0 <= py < h:
                    frame[py, max(0, px) : max(0, min(w, px + int(8 * s)))] = c
            return
        fy = int(top + 2 * s)
        frame[fy:y1, x0:x1] = self._crate_col
        for yy in range(fy, y1, max(2, int(3 * s))):
            frame[yy, x0:x1] = self._crate_col * 0.7
        frame[fy:y1, x0] = self._crate_col * 0.6
        frame[fy:y1, x1 - 1] = self._crate_col * 0.6
        if self._crate_state != "fill":  # lidded
            frame[max(0, int(top) - 2) : fy, x0:x1] = self._crate_col * 1.1

    def _draw_particles(self, frame: np.ndarray) -> None:
        a = self._pl > 0
        if not a.any():
            return
        xi = self._px[a].astype(np.int32)
        yi = self._py[a].astype(np.int32)
        m = (xi >= 0) & (xi < self._w) & (yi >= 0) & (yi < self._h)
        if not m.any():
            return
        col = self._pc[a][m] * np.clip(self._pl[a][m] * 2, 0, 1)[:, None]
        np.add.at(frame, (yi[m], xi[m]), col)


conveyor = _ConveyorEffect()
