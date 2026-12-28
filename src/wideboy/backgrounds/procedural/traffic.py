from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import add_kernel, glow_kernel

# Lane centres and markings as fractions of h (at h=64: two lanes each way, a
# central reservation and grass verges). Traffic keeps left: the top
# carriageway runs right, the bottom one runs left; lane 0 is the slow lane.
_LANE_Y = {(1, 0): 12.0 / 64, (1, 1): 23.0 / 64, (-1, 0): 52.0 / 64, (-1, 1): 41.0 / 64}
_EDGES = (6.0 / 64, 28.5 / 64, 35.5 / 64, 57.5 / 64)  # solid edge lines
_DASHES = (17.5 / 64, 46.5 / 64)  # lane dividers
_RES = (29.5 / 64, 34.5 / 64)  # central reservation

_CAR_COLS = (
    (170, 28, 28),
    (30, 60, 160),
    (205, 205, 210),
    (130, 135, 142),
    (28, 28, 34),
    (30, 85, 52),
    (205, 170, 40),
    (200, 90, 30),
    (90, 30, 110),
)
_CAR, _TRUCK, _EMERG = 0, 1, 2


class _Vehicle:
    __slots__ = (
        "dirn",
        "lane",
        "lat",
        "lat_from",
        "lat_t",
        "s",
        "v",
        "v0",
        "length",
        "kind",
        "spr",
        "brake",
        "ind",
        "ind_t",
        "jam_t",
        "think",
    )

    def __init__(
        self, dirn: int, lane: int, s: float, v: float, v0: float, length: float, kind: int, spr
    ):
        self.dirn = dirn
        self.lane = lane
        self.lat = float(lane)  # lateral position in lane units (moves during a change)
        self.lat_from = float(lane)
        self.lat_t = 1.0  # lane change progress, 1 = settled
        self.s = s  # front bumper, distance travelled from the entry edge
        self.v = v
        self.v0 = v0
        self.length = length
        self.kind = kind
        self.spr = spr
        self.brake = False
        self.ind = 0  # indicator: lane being moved to, 0 = off
        self.ind_t = 0.0
        self.jam_t = 0.0  # forced hard braking (phantom jam beat)
        self.think = 0.0


class _TrafficEffect(Effect):
    """A motorway at night seen from above, under sodium streetlights.

    Two lanes each way flow past a lit central reservation. Cars and trucks
    follow each other with an intelligent-driver model, so traffic bunches
    and stretches as the density rises and falls. Faster cars indicate, pull
    out to overtake and pull back in. Headlights throw beams up the road and
    taillights flare when drivers brake. Every so often someone brakes hard
    and a wave of brake lights runs back up the lane, and now and then a
    police car tears through with its blues flashing as traffic moves over.
    """

    name = "traffic"
    default_palette = "neon"
    tags = ("linear", "energetic", "dark")

    _V0 = (95.0, 135.0)  # desired speed range (px/s) at h=64
    _AMAX = 70.0
    _BRAKE = 140.0
    _GAP0 = 5.0
    _HEADWAY = 0.55
    _JAM_MIN = 18.0
    _JAM_MAX = 30.0
    _EMERG_MIN = 28.0
    _EMERG_MAX = 45.0
    _MAX_VEHICLES = 60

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
        self._veh: list[_Vehicle] = []
        self._spawn_t = {k: 0.0 for k in _LANE_Y}
        self._time = 0.0
        self._next_jam = 10.0
        self._next_emerg = 14.0
        self._emerg_dir = 1
        self._car_len = max(2, int(round(15 * s)))
        self._car_wid = max(1, int(round(7 * s)))
        self._truck_len = max(3, int(round(34 * s)))
        self._truck_wid = max(1, int(round(9 * s)))
        self._lane_px = 11.0 * s
        self._sprites: dict = {}
        self._bg_key = None
        self._build_kernels()
        # Start with the road already busy
        rng = self._rng
        for key in _LANE_Y:
            dirn, lane = key
            x = rng.uniform(0, 60 * s)
            while x < w:
                kind = _TRUCK if lane == 0 and rng.random_sample() < 0.2 else _CAR
                v0 = self._pick_v0(kind, lane)
                L = self._truck_len if kind == _TRUCK else self._car_len
                self._veh.append(_Vehicle(dirn, lane, x + L, v0 * 0.9, v0, L, kind, None))
                x += L + rng.uniform(40, 130) * s
        self._assign_sprites()
        for _ in range(60):
            self._step(1 / 30, spawn=True)
        self._time = 0.0
        self._last_t = None

    def _pick_v0(self, kind: int, lane: int) -> float:
        lo, hi = self._V0
        v = self._rng.uniform(lo, hi) + (12.0 if lane == 1 else 0.0)
        if kind == _TRUCK:
            v = self._rng.uniform(lo * 0.82, lo * 0.95)
        if kind == _EMERG:
            v = hi * 1.7
        return v * self._s

    def _build_kernels(self) -> None:
        s = self._s
        # Headlight beam: a widening cone ahead of the car, fading with distance
        n = max(2, int(round(30 * s)))
        half = max(2, int(round(7 * s)))
        d = np.arange(n, dtype=np.float32)[None, :]
        y = np.arange(-half, half + 1, dtype=np.float32)[:, None]
        spread = self._car_wid * 0.5 + d * 0.18 + 0.5
        cone = (
            np.exp(-((y / spread) ** 2) * 1.6) * (1.0 - d / n) ** 1.6 * np.clip(d / 3.0, 0.25, 1.0)
        )
        self._beam = cone.astype(np.float32)  # (2*half+1, n), points right
        self._beam_half = half
        self._tail_r = max(1, int(round(3 * s)))
        self._blue_r = max(2, int(round(16 * s)))
        self._amber_r = max(1, int(round(2 * s)))

    # ------------------------------------------------------------ sprites

    def _car_sprite(self, body, dirn: int, kind: int) -> tuple:
        if kind == _TRUCK:
            L, W = self._truck_len, self._truck_wid
        else:
            L, W = self._car_len, self._car_wid
        col = np.zeros((W, L, 3), dtype=np.float32)
        a = np.ones((W, L), dtype=np.float32)
        body = np.array(body, dtype=np.float32)
        col[:] = body
        # Shade the sides, light the roof line
        if W >= 3:
            col[0] *= 0.7
            col[-1] *= 0.7
        x = np.arange(L, dtype=np.float32) / max(1, L - 1)  # 0 = rear, 1 = front
        if kind == _TRUCK:
            cab = max(1, int(round(L * 0.2)))
            col[:, L - cab :] = body * 0.9 + 20
            col[:, : L - cab - 1] = np.array((150, 150, 155), dtype=np.float32)  # trailer
            col[:, : L - cab - 1 : 4] *= 0.8  # roof ribs
            col[:, L - cab - 1] = 20
            ws = L - max(1, cab // 3)
            col[1:-1, ws - 1 : ws] = (30, 40, 55)
        else:
            glass = (35, 45, 60)
            fw = (x > 0.6) & (x < 0.75)
            rw = (x > 0.12) & (x < 0.22)
            col[1:-1, fw] = glass
            col[1:-1, rw] = glass
            roof = (x >= 0.22) & (x <= 0.6)
            col[1:-1, roof] = col[1:-1, roof] * 1.15 + 8
        # Rounded corners
        if W >= 3 and L >= 4:
            for yy, xx in ((0, 0), (0, L - 1), (W - 1, 0), (W - 1, L - 1)):
                a[yy, xx] = 0.0
        if kind == _EMERG:
            col[:] = (225, 225, 230)
            mid = L // 2
            col[1:-1, mid - 1 : mid + 1] = (40, 70, 230)  # light bar
            if W >= 5:
                col[0, ::3] = (60, 140, 230)
                col[-1, ::3] = (60, 140, 230)
        if dirn < 0:
            col = col[:, ::-1].copy()
            a = a[:, ::-1].copy()
        return col * 0.75, a[..., None]

    def _assign_sprites(self) -> None:
        for v in self._veh:
            if v.spr is None:
                v.spr = self._sprite_for(v.dirn, v.kind)

    def _sprite_for(self, dirn: int, kind: int):
        idx = 0 if kind == _EMERG else int(self._rng.randint(len(_CAR_COLS)))
        key = (dirn, kind, idx)
        if key not in self._sprites:
            body = _CAR_COLS[idx] if kind != _TRUCK else _CAR_COLS[(idx * 3) % len(_CAR_COLS)]
            self._sprites[key] = self._car_sprite(body, dirn, kind)
        return key

    # ------------------------------------------------------------ simulation

    def _spawn(self, dirn: int, lane: int, kind: int) -> bool:
        w = self._w
        L = self._truck_len if kind == _TRUCK else self._car_len
        last = None
        for v in self._veh:
            if v.dirn == dirn and v.lane == lane and (last is None or v.s < last.s):
                last = v
        v0 = self._pick_v0(kind, lane)
        if last is not None:
            gap = last.s - last.length
            if gap < (12 + last.v * 0.6) * self._s:
                return False
            v0_start = min(v0, last.v + 10 * self._s)
        else:
            v0_start = v0
        if len(self._veh) >= self._MAX_VEHICLES or w <= 0:
            return False
        car = _Vehicle(dirn, lane, 0.0, v0_start, v0, L, kind, None)
        car.spr = self._sprite_for(dirn, kind)
        self._veh.append(car)
        return True

    def _lanes(self) -> dict:
        lanes: dict = {k: [] for k in _LANE_Y}
        for v in self._veh:
            lanes[(v.dirn, v.lane)].append(v)
        for lst in lanes.values():
            lst.sort(key=lambda c: -c.s)
        return lanes

    @staticmethod
    def _neighbours(lst: list, s: float, me) -> tuple:
        """Leader and follower of position s in a lane list sorted by -s."""
        lead = fol = None
        for c in lst:
            if c is me:
                continue
            if c.s >= s:
                lead = c
            else:
                fol = c
                break
        return lead, fol

    def _step(self, dt: float, spawn: bool = True) -> None:
        self._time += dt
        rng = self._rng
        s = self._s
        w = self._w
        lanes = self._lanes()

        # Beats: a phantom jam, and a police car coming through
        self._next_jam -= dt
        if self._next_jam <= 0:
            self._next_jam = rng.uniform(self._JAM_MIN, self._JAM_MAX)
            cands = [v for v in self._veh if v.kind == _CAR and w * 0.45 < v.s < w * 0.95]
            if cands:
                cands[rng.randint(len(cands))].jam_t = 1.3
        self._next_emerg -= dt
        if self._next_emerg <= 0 and spawn:
            if self._spawn(self._emerg_dir, 1, _EMERG):
                self._next_emerg = rng.uniform(self._EMERG_MIN, self._EMERG_MAX)
                self._emerg_dir = -self._emerg_dir
            else:
                self._next_emerg = 0.5

        # Car following (intelligent driver model)
        a_max, b = self._AMAX * s, self._BRAKE * s
        g0, T = self._GAP0 * s, self._HEADWAY
        for lst in lanes.values():
            lead = None
            for c in lst:
                if lead is None:
                    gap = 1e9
                    dv = 0.0
                else:
                    gap = max(0.1, lead.s - lead.length - c.s)
                    dv = c.v - lead.v
                star = g0 + max(0.0, c.v * T + c.v * dv / (2.0 * math.sqrt(a_max * b)))
                acc = a_max * (1.0 - (c.v / c.v0) ** 4 - (star / gap) ** 2)
                if c.jam_t > 0:
                    c.jam_t -= dt
                    acc = min(acc, -b * 1.4)
                acc = max(acc, -b * 3.0)
                c.brake = acc < -b * 0.25 or c.jam_t > 0
                c.v = max(0.0, c.v + acc * dt)
                c.s += c.v * dt
                lead = c

        # Lane changes: indicate, then glide across
        for c in self._veh:
            if c.lat_t < 1.0:
                c.lat_t = min(1.0, c.lat_t + dt / 1.4)
                e = c.lat_t * c.lat_t * (3 - 2 * c.lat_t)
                c.lat = c.lat_from + (c.lane - c.lat_from) * e
                if c.lat_t >= 1.0:
                    c.ind = 0
                continue
            if c.ind != 0:
                c.ind_t += dt
                if c.ind_t > 0.9:
                    target = c.ind - 1 if c.ind > 0 else 0  # ind stores lane+1
                    if self._gap_ok(lanes, c, target, 0.6):
                        c.lat_from = float(c.lane)
                        c.lane = target
                        c.lat_t = 0.0
                    elif c.ind_t > 4.0:
                        c.ind = 0
                continue
            c.think -= dt
            if c.think > 0 or c.kind == _EMERG or not (0 < c.s < w):
                continue
            c.think = rng.uniform(0.4, 0.9)
            own = lanes[(c.dirn, c.lane)]
            lead, fol = self._neighbours(own, c.s, c)
            if c.lane == 0 and c.kind == _CAR:
                if (
                    lead is not None
                    and lead.v < c.v0 * 0.88
                    and lead.s - lead.length - c.s < 70 * s
                ):
                    if self._gap_ok(lanes, c, 1, 1.0):
                        c.ind, c.ind_t = 2, 0.0
            elif c.lane == 1:
                behind_emerg = fol is not None and fol.kind == _EMERG and c.s - fol.s < 260 * s
                ahead0, _ = self._neighbours(lanes[(c.dirn, 0)], c.s, c)
                clear = ahead0 is None or ahead0.s - ahead0.length - c.s > 110 * s
                if (behind_emerg or (clear and rng.random_sample() < 0.5)) and self._gap_ok(
                    lanes, c, 0, 0.5 if behind_emerg else 1.0
                ):
                    c.ind, c.ind_t = 1, 0.6 if behind_emerg else 0.0

        # Leave at the far edge; join at the near one
        margin = 4.0
        self._veh = [c for c in self._veh if c.s - c.length < w + margin]
        if spawn:
            dens = 0.55 + 0.45 * math.sin(self._time * math.tau / 75.0)
            for key in _LANE_Y:
                self._spawn_t[key] -= dt
                if self._spawn_t[key] <= 0:
                    dirn, lane = key
                    kind = _TRUCK if lane == 0 and rng.random_sample() < 0.2 else _CAR
                    if self._spawn(dirn, lane, kind):
                        mean = 2.6 - 1.8 * dens + (0.6 if lane == 1 else 0.0)
                        self._spawn_t[key] = rng.exponential(mean) + 0.3
                    else:
                        self._spawn_t[key] = 0.25

    def _gap_ok(self, lanes: dict, c: _Vehicle, target: int, relax: float) -> bool:
        s = self._s
        lead, fol = self._neighbours(lanes[(c.dirn, target)], c.s, c)
        if lead is not None and lead.s - lead.length - c.s < (10 + c.v * 0.45) * s * relax:
            return False
        if fol is not None and c.s - c.length - fol.s < (10 + fol.v * 0.5) * s * relax:
            return False
        return True

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w, s = self._h, self._w, self._s
        rng = np.random.RandomState(1984)
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)

        def mix(base, col) -> np.ndarray:
            return np.array(base, dtype=np.float32) * 0.8 + col * 0.2

        Y = np.arange(h, dtype=np.float32)[:, None] + 0.5
        X = np.arange(w, dtype=np.float32)[None, :] + 0.5
        bg = np.empty((h, w, 3), dtype=np.float32)
        asphalt = mix((26, 26, 30), dim)
        grass = mix((12, 30, 14), dim * 0.5 + sec * 0.5)
        hedge = mix((6, 18, 8), dim)
        noise = rng.uniform(-1, 1, (h, w)).astype(np.float32)
        road = (Y >= _EDGES[0] * h - 1.5 * s) & (Y <= _EDGES[3] * h + 1.5 * s)
        res = (Y > _RES[0] * h) & (Y < _RES[1] * h)
        bg[:] = grass
        bg *= (1.0 + 0.25 * noise)[..., None]
        on_road = (road & ~res)[..., None]
        bg = np.where(on_road, asphalt * (1.0 + 0.12 * noise)[..., None], bg)
        # Hedges along the outer verges
        hn = np.sin(X * 0.11) * 1.2 + np.sin(X * 0.031 + 1) * 1.5
        top_h = (Y < (2.6 * s + hn)) & ~road
        bot_h = (Y > h - (2.6 * s + hn)) & ~road
        bg = np.where((top_h | bot_h)[..., None], hedge * (1.0 + 0.3 * noise)[..., None], bg)

        # Markings
        paint = mix((150, 150, 140), hi)
        for fy in _EDGES:
            y0 = int(fy * h)
            if 0 <= y0 < h:
                bg[y0] = bg[y0] * 0.3 + paint * 0.7
        dash = ((X[0] % (30 * s)) < 12 * s)[None, :]
        for fy in _DASHES:
            y0 = int(fy * h)
            if 0 <= y0 < h:
                bg[y0] = np.where(dash[0][:, None], bg[y0] * 0.3 + paint * 0.7, bg[y0])
        # Crash barrier down the middle
        yb = int((_RES[0] + _RES[1]) * 0.5 * h)
        if 0 <= yb < h:
            bg[yb] = mix((90, 92, 98), hi * 0.5 + acc * 0.5)

        # Streetlights on the reservation: pools of sodium light on both sides
        lamp_col = mix((255, 150, 60), acc * 0.5 + pri * 0.5)
        spacing = max(8.0, 150.0 * s)
        lamps = np.arange(spacing * 0.5, w + spacing, spacing, dtype=np.float32)
        light = np.full((h, w), 0.22, dtype=np.float32)
        ry = (_RES[0] + _RES[1]) * 0.5 * h
        for lx in lamps:
            for side in (-1, 1):
                cy = ry + side * 13 * s
                light += 1.25 * np.exp(-(((X - lx) / (48 * s)) ** 2) - ((Y - cy) / (16 * s)) ** 2)
        self._light = np.clip(light, 0.0, 1.6).astype(np.float32)
        bg = bg * self._light[..., None] + (self._light[..., None] - 0.22) * lamp_col * 0.16
        for lx in lamps:  # lamp heads glint over each carriageway
            for side in (-1, 1):
                y0, x0 = int(ry + side * 5 * s), int(lx)
                if 0 <= y0 < h and 0 <= x0 < w:
                    bg[y0, x0] = lamp_col * 1.1
            if 0 <= yb < h and 0 <= int(lx) < w:
                bg[yb, int(lx)] = (70, 70, 75)
        self._bg = bg.astype(np.float32)

        self._beam_col = mix((78, 70, 50), hi) * 0.5
        self._tail_k = glow_kernel(
            self._tail_r, mix((170, 12, 10), pri * 0.3 + acc * 0.7), max(0.8, self._tail_r * 0.5)
        )
        self._amber_k = glow_kernel(self._amber_r, (230, 140, 20), max(0.7, self._amber_r * 0.6))
        self._blue_k = glow_kernel(self._blue_r, (40, 80, 255), max(1.5, self._blue_r * 0.35))
        self._red_tail = np.array((255, 40, 30), dtype=np.float32)
        self._head = np.array((255, 250, 225), dtype=np.float32)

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
        placed = []
        for c in self._veh:
            col, a = self._sprites[c.spr]
            Wd, L = a.shape[0], a.shape[1]
            y_mid = self._lane_y(c)
            y0 = int(round(y_mid - Wd / 2.0))
            x0 = int(round(c.s - L)) if c.dirn > 0 else int(round(w - c.s))
            placed.append((c, x0, y0, L, Wd, col, a))
        # Headlight beams first, then bodies, then lamps on top
        for c, x0, y0, L, Wd, _col, _a in placed:
            self._draw_beam(frame, c, x0, y0, L, Wd)
        for c, x0, y0, L, Wd, col, a in placed:
            self._blit(frame, col, a, x0, y0)
        tm = self._time
        for c, x0, y0, L, Wd, _col, _a in placed:
            self._draw_lamps(frame, c, x0, y0, L, Wd, tm)
        np.clip(frame, 0, 255, out=frame)
        return frame.astype(np.uint8)

    def _lane_y(self, c: _Vehicle) -> float:
        h = self._h
        y0 = _LANE_Y[(c.dirn, 0)] * h
        y1 = _LANE_Y[(c.dirn, 1)] * h
        return y0 + (y1 - y0) * c.lat

    def _blit(self, frame: np.ndarray, col: np.ndarray, a: np.ndarray, x0: int, y0: int) -> None:
        h, w = frame.shape[:2]
        Wd, L = a.shape[0], a.shape[1]
        fx0, fy0 = max(0, x0), max(0, y0)
        fx1, fy1 = min(w, x0 + L), min(h, y0 + Wd)
        if fx1 <= fx0 or fy1 <= fy0:
            return
        sub_a = a[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0]
        sub_c = col[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0]
        lit = self._light[fy0:fy1, fx0:fx1, None]
        region = frame[fy0:fy1, fx0:fx1]
        region += (sub_c * lit - region) * sub_a

    def _draw_beam(self, frame: np.ndarray, c: _Vehicle, x0: int, y0: int, L: int, Wd: int) -> None:
        h, w = frame.shape[:2]
        k = self._beam if c.dirn > 0 else self._beam[:, ::-1]
        kh, kl = k.shape
        yc = y0 + Wd // 2
        by0 = yc - self._beam_half
        bx0 = x0 + L if c.dirn > 0 else x0 - kl
        fx0, fy0 = max(0, bx0), max(0, by0)
        fx1, fy1 = min(w, bx0 + kl), min(h, by0 + kh)
        if fx1 <= fx0 or fy1 <= fy0:
            return
        sub = k[fy0 - by0 : fy1 - by0, fx0 - bx0 : fx1 - bx0]
        gain = 1.25 if c.kind == _EMERG else 1.0
        frame[fy0:fy1, fx0:fx1] += sub[..., None] * (self._beam_col * gain)

    def _draw_lamps(
        self, frame: np.ndarray, c: _Vehicle, x0: int, y0: int, L: int, Wd: int, tm: float
    ) -> None:
        h, w = frame.shape[:2]
        front = x0 + L - 1 if c.dirn > 0 else x0
        rear = x0 if c.dirn > 0 else x0 + L - 1
        rows = (y0, y0 + Wd - 1) if Wd >= 3 else (y0,)
        for yy in rows:
            if 0 <= yy < h:
                if 0 <= front < w:
                    frame[yy, front] = self._head
                if 0 <= rear < w:
                    frame[yy, rear] = self._red_tail * (1.0 if c.brake else 0.55)
        tail_gain = 1.6 if c.brake else 0.5
        rx = rear - c.dirn
        for yy in rows:
            add_kernel(frame, self._tail_k, rx, yy, tail_gain)
        if c.ind and int(tm * 3.0) % 2 == 0:
            target_lane = c.ind - 1
            # Which screen side the target lane is on
            ty = _LANE_Y[(c.dirn, target_lane)] - _LANE_Y[(c.dirn, 1 - target_lane)]
            yy = y0 if ty < 0 else y0 + Wd - 1
            for xx in (front, rear):
                add_kernel(frame, self._amber_k, xx, yy, 1.0)
        if c.kind == _EMERG:
            mid = x0 + L // 2
            phase = int(tm * 8.0) % 4
            if phase in (0, 2):
                yy = y0 + (1 if phase == 0 else Wd - 2)
                add_kernel(frame, self._blue_k, mid, yy, 1.0)
                if 0 <= yy < h:
                    for xx in (mid - 1, mid):
                        if 0 <= xx < w:
                            frame[yy, xx] = (170, 200, 255)


traffic = _TrafficEffect()
