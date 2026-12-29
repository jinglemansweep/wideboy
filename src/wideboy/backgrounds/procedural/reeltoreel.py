from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import add_kernel, blit_sprite, compile_sprite, glow_kernel

_NA = 1024  # angle bins round a reel (power of two for & masking)
_AMASK = _NA - 1
_RQ = 2  # radius bins per pixel

# Reel lookup classes
(
    _OPEN,  # window / outside the flange: tape pack or backplate shows through
    _METAL,
    _BEVEL,
    _HUB,
    _HOLE,
    _HUB_RIM,
    _SPINDLE,
    _CAP,
    _RIM,
) = range(9)
_NCLS = 9

# Transport modes
_STOP, _PLAY, _FF, _REW = range(4)

_GLYPHS = {
    _REW: ["..X..X", ".XX.XX", "XXXXXX", ".XX.XX", "..X..X"],
    _STOP: ["XXXXX", "XXXXX", "XXXXX", "XXXXX", "XXXXX"],
    _PLAY: ["X....", "XXX..", "XXXXX", "XXX..", "X...."],
    _FF: ["X..X..", "XX.XX.", "XXXXXX", "XX.XX.", "X..X.."],
}
_GLYPH_ORDER = (_REW, _STOP, _PLAY, _FF)


def _mix(base: tuple[float, float, float], col, k: float = 0.2) -> np.ndarray:
    return np.array(base, dtype=np.float32) * (1 - k) + np.array(col, dtype=np.float32) * k


def _bright(col) -> np.ndarray:
    """Palette colour pushed to full lamp brightness (so muted palettes still glow)."""
    c = np.array(col, dtype=np.float32)
    return c / max(1.0, float(c.max())) * 255.0


def _wrap(a: np.ndarray) -> np.ndarray:
    return (a + math.pi) % math.tau - math.pi


class _ReelToReelEffect(Effect):
    """Close-up of a sci-fi mainframe tape drive.

    Two metal NAB reels fill the panel, cut off top and bottom, their hubs
    almost the full height. Through the flange windows the brown tape pack
    grows on one reel as it empties from the other. The tape runs down
    round guide rollers and across the head block between them. The drive
    plays, stops, rewinds and fast-forwards at random, the near-empty reel
    spinning fastest, and slams to a stop after a wind. A panel of lamps
    blinks faster the harder the drive works, and the mode lamps show the
    transport state.
    """

    name = "reeltoreel"
    default_palette = "sunset"
    tags = ("calm", "nostalgic", "retro")

    _V_PLAY = 50.0  # tape speed, px/s at the pack edge
    _V_WIND = 450.0
    _ACCEL = 320.0  # px/s^2 spin-up
    _BRAKE = 520.0  # px/s^2 braking
    _LENGTH = 11250.0  # tape length in px: a full wind takes ~25 s
    _END = 0.03  # stop this close to either end

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._bg_key = None
        cy = (h - 1) / 2.0
        self._cy = cy
        self._rh = max(2.0, 0.34 * h)  # hub radius
        self._rf = max(self._rh + 6.0, 0.19 * w)  # flange radius
        self._rfull = max(self._rh + 2.0, self._rf - 0.055 * h - 4.0)  # full pack radius
        self._cx = (0.22 * w, 0.78 * w)

        world = np.random.RandomState(1956)
        self._build_luts(world)
        self._reels = [self._build_reel(cx) for cx in self._cx]

        # Centre section
        xc = w / 2.0
        self._xc = xc
        self._rg = max(1.5, 0.07 * h)
        gy = 0.8 * h
        self._rollers = ((xc - 0.075 * w, gy), (xc + 0.075 * w, gy))
        self._head = (
            int(round(xc - 0.035 * w)),
            int(round(xc + 0.035 * w)),
            int(round(0.6 * h)),
            int(round(0.9 * h)),
        )
        cols, rows = 8, 2
        pw = 0.13 * w
        self._lamp_pos = [
            (int(round(xc - pw / 2 + (i + 0.5) * pw / cols)), int(round(h * (0.1 + 0.12 * j))))
            for j in range(rows)
            for i in range(cols)
        ]
        self._lamp_col_idx = world.randint(0, 4, len(self._lamp_pos))
        self._lamp_on = world.rand(len(self._lamp_pos)) < 0.5
        self._ls = max(1, int(round(h * 0.045)))  # lamp size
        self._glyphs = {m: compile_sprite(_GLYPHS[m], {"X": (255, 255, 255)}) for m in _GLYPHS}
        gx = 0.026 * w
        self._glyph_pos = [
            (int(round(xc + (i - 1.5) * gx - 3)), int(round(h * 0.33))) for i in range(4)
        ]

        # Transport state
        self._rng = np.random.RandomState(7)
        self._s = 0.35  # fraction of tape on the right reel
        self._v = 0.0
        self._mode = _PLAY
        self._timer = 9.0
        self._phi = [0.0, 0.0]
        self._phi_g = 0.0
        self._shake = 0.0
        self._lamp_flash = 0.0
        self._time = 0.0

    def _build_luts(self, world: np.random.RandomState) -> None:
        rh, rf = self._rh, self._rf
        nr = int(math.ceil((rf + 2) * _RQ)) + 1
        self._nr = nr
        th = ((np.arange(_NA, dtype=np.float64) + 0.5) / _NA * math.tau)[:, None]
        rho = ((np.arange(nr, dtype=np.float64) + 0.5) / _RQ)[None, :]
        th, rho = np.broadcast_arrays(th, rho)
        cls = np.full(th.shape, _METAL, dtype=np.uint8)
        cls[rho >= rf - 1.2] = _RIM
        cls[rho >= rf] = _OPEN

        # Three rounded sector windows (signed distance, px)
        r0, r1 = rh + 4.0, rf - 5.0
        half, c = math.radians(44.0), max(1.0, 0.06 * self._h)
        for k in range(3):
            dth = np.abs(_wrap(th - k * math.tau / 3))
            qr = np.maximum(r0 + c - rho, rho - (r1 - c))
            qa = rho * np.sin(np.minimum(dth - half, math.pi / 2)) + c
            d = (
                np.hypot(np.maximum(qr, 0), np.maximum(qa, 0))
                + np.minimum(np.maximum(qr, qa), 0)
                - c
            )
            cls[(d < 0) & (rho < rf)] = _BEVEL
            cls[(d < -1.2) & (rho < rf)] = _OPEN

        # Hub: face, rim, three holes, keyed spindle and cap
        hub = rho < rh
        cls[hub] = _HUB
        cls[hub & (rho >= rh - 1.2)] = _HUB_RIM
        x, y = rho * np.cos(th), rho * np.sin(th)
        hr, hd = 0.22 * rh, 0.58 * rh
        for k in range(3):
            ang = (k + 0.5) * math.tau / 3
            dist = np.hypot(x - hd * math.cos(ang), y - hd * math.sin(ang))
            cls[dist < hr + 1.0] = _HUB_RIM
            cls[dist < hr] = _HOLE
        cls[rho < 0.2 * rh] = _SPINDLE
        for k in range(3):
            dth = np.abs(_wrap(th - k * math.tau / 3))
            cls[(rho < 0.3 * rh) & (rho >= 0.2 * rh) & (dth < math.radians(13))] = _SPINDLE
        cls[rho < max(1.0, 0.1 * rh)] = _CAP
        self._cls_lut = cls.ravel()

        # Tape pack brightness: fine concentric striations plus a few dark and
        # light streaks at fixed pack angles, so the pack visibly turns
        stri = 1.0 + 0.16 * (world.rand(nr) - 0.5)
        stri = np.convolve(stri, np.ones(2) / 2, mode="same")
        pm = np.repeat(stri[None, :], _NA, axis=0)
        for _ in range(7):
            a0 = world.uniform(0, math.tau)
            ra = world.uniform(rh, self._rfull)
            rb = ra + world.uniform(6, 40)
            width = math.radians(world.uniform(0.8, 2.5))
            gain = world.choice([0.55, 0.65, 1.25])
            sel = (np.abs(_wrap(th - a0)) < width) & (rho >= ra) & (rho < rb)
            pm[sel] *= gain
        self._pack_lut = pm.astype(np.float32).ravel()

    def _build_reel(self, cx: float) -> dict:
        h, w, rf = self._h, self._w, self._rf
        x0 = max(0, int(math.floor(cx - rf - 1)))
        x1 = min(w, int(math.ceil(cx + rf + 1)))
        x1 = max(x0, x1)
        dx = (np.arange(x0, x1, dtype=np.float64) - cx)[None, :]
        dy = (np.arange(h, dtype=np.float64) - self._cy)[:, None]
        dx, dy = np.broadcast_arrays(dx, dy)
        r = np.hypot(dx, dy)
        th = np.arctan2(dy, dx)
        tbin = (np.floor(th / math.tau * _NA).astype(np.int32)) & _AMASK
        rq = np.minimum((r * _RQ).astype(np.int32), self._nr - 1)
        # Fixed screen-space light from the upper left: brushed metal and the
        # glossy pack side catch it as a bow-tie highlight
        lobe = 0.5 + 0.5 * np.cos(2 * (th + 0.75 * math.pi))
        rnoise = 1.0 + 0.06 * (np.random.RandomState(3).rand(self._nr) - 0.5)
        shade = (0.72 + 0.5 * lobe**8) * rnoise[rq]
        sheen = 0.85 + 0.45 * lobe**6
        return {
            "x0": x0,
            "x1": x1,
            "t": tbin,
            "rq": rq,
            "r": r.astype(np.float32),
            "in": r < rf,
            "shade": shade.astype(np.float32),
            "sheen": sheen.astype(np.float32),
        }

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w

        plate = _mix((14, 14, 18), palette.dim)
        f = (np.arange(h, dtype=np.float32) / max(1, h - 1))[:, None, None]
        bg = np.repeat(plate * (1.15 - 0.35 * f), w, axis=1).astype(np.float32)
        # Faint panel seams and rivets on the backplate
        for sx in (int(w * 0.5 - 0.09 * w), int(w * 0.5 + 0.09 * w)):
            if 0 <= sx < w:
                bg[:, sx] *= 0.6
        self._plate = plate

        metal = _mix((118, 120, 126), palette.secondary, 0.08)
        hub = _mix((78, 80, 88), palette.secondary, 0.1)
        self._tape = _mix((84, 50, 28), palette.primary, 0.08)
        col = np.zeros((_NCLS, 3), dtype=np.float32)
        col[_METAL] = metal
        col[_BEVEL] = metal * 1.35
        col[_HUB] = hub
        col[_HOLE] = plate * 0.5
        col[_HUB_RIM] = metal * 1.15
        col[_SPINDLE] = _mix((34, 34, 38), palette.dim)
        col[_CAP] = metal * 1.4
        col[_RIM] = metal * 1.3
        self._cls_col = col

        # Lamp panel bezel
        xc = self._xc
        px0, px1 = int(round(xc - 0.075 * w)), int(round(xc + 0.075 * w))
        py0, py1 = int(round(0.02 * h)), int(round(0.47 * h))
        px0, px1 = max(0, px0), min(w, px1)
        py0, py1 = max(0, py0), min(h, py1)
        if px1 > px0 and py1 > py0:
            bg[py0:py1, px0:px1] = plate * 0.45
            bg[py0, px0:px1] = metal * 0.45
            bg[py1 - 1, px0:px1] = metal * 0.25
            bg[py0:py1, px0] = metal * 0.35
            bg[py0:py1, px1 - 1] = metal * 0.3

        # Head block: chrome, bright top edge, dark gap where the tape crosses
        hx0, hx1, hy0, hy1 = self._head
        hx0, hx1 = max(0, hx0), min(w, hx1)
        hy0, hy1 = max(0, hy0), min(h, hy1)
        if hx1 > hx0 and hy1 > hy0:
            g = np.linspace(1.25, 0.6, hy1 - hy0, dtype=np.float32)[:, None, None]
            bg[hy0:hy1, hx0:hx1] = metal * 0.8 * g
            bg[hy0, hx0:hx1] = metal * 1.3
            bg[hy0:hy1, hx0] = metal * 0.5
            bg[hy0:hy1, hx1 - 1] = metal * 0.4
            gx = (hx0 + hx1) // 2
            bg[hy0 + 1 : hy1, gx] = plate * 0.4
            for sx in (hx0 + 3, hx1 - 4):
                if hx0 <= sx < hx1 and hy0 + 3 < h:
                    bg[hy0 + 3, sx] = metal * 0.35

        # Guide rollers
        rg = self._rg
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        for gx, gy in self._rollers:
            d = np.hypot(xx - gx, yy - gy)
            m = d < rg
            bg[m] = metal * (1.25 - 0.5 * ((yy[m] - gy + rg) / (2 * rg)))[:, None]
            bg[d < rg * 0.35] = plate * 0.6

        self._bg = bg

        cols = [_bright(palette.accent), _bright(palette.primary), _bright(palette.secondary)]
        cols.append(_bright(palette.highlight))
        self._lamp_cols = cols
        self._lamp_kernels = [glow_kernel(5, c, 1.6) for c in cols]
        self._mode_col = _bright(palette.highlight) * 0.95
        self._mode_kernel = glow_kernel(7, _bright(palette.accent), 2.2)
        self._glyph_dim = metal * 0.22

    # ------------------------------------------------------------- simulation

    def _target(self) -> float:
        return {_STOP: 0.0, _PLAY: self._V_PLAY, _FF: self._V_WIND, _REW: -self._V_WIND}[self._mode]

    def _enter(self, mode: int) -> None:
        rng = self._rng
        if mode == _STOP and abs(self._v) > 0.4 * self._V_WIND:
            self._shake = 1.0
            self._lamp_flash = 1.0
        elif mode != _STOP:
            self._lamp_flash = max(self._lamp_flash, 0.4)
        self._mode = mode
        lo, hi = {_STOP: (0.8, 2.5), _PLAY: (6.0, 15.0), _FF: (2.0, 6.0), _REW: (2.0, 6.0)}[mode]
        self._timer = float(rng.uniform(lo, hi))

    def _next_mode(self) -> int:
        s = self._s
        w = {_PLAY: 0.45, _FF: 0.25, _REW: 0.3}
        if s > 0.85:
            w[_FF], w[_PLAY] = 0.0, 0.1 if s < 0.95 else 0.0
        if s < 0.15:
            w[_REW] = 0.0
        modes = list(w)
        p = np.array([w[m] for m in modes], dtype=np.float64)
        if p.sum() <= 0:
            return _REW if s > 0.5 else _FF
        return int(modes[int(self._rng.choice(len(modes), p=p / p.sum()))])

    def _radii(self) -> tuple[float, float]:
        rh, rfull = self._rh, self._rfull
        span = rfull * rfull - rh * rh
        s = min(1.0, max(0.0, self._s))
        return math.sqrt(rh * rh + (1 - s) * span), math.sqrt(rh * rh + s * span)

    def _step(self, dt: float) -> None:
        self._time += dt
        self._timer -= dt
        if self._timer <= 0:
            self._enter(self._next_mode() if self._mode == _STOP else _STOP)
        # Stop before running off either end
        if self._mode != _STOP and (
            (self._v > 0 and self._s > 1 - self._END) or (self._v < 0 and self._s < self._END)
        ):
            self._enter(_STOP)

        target = self._target()
        a = self._BRAKE if abs(target) < abs(self._v) or target * self._v < 0 else self._ACCEL
        if self._mode == _PLAY:
            a *= 2.0
        self._v += max(-a * dt, min(a * dt, target - self._v))

        self._s += self._v * dt / self._LENGTH
        if self._s <= 0.0 or self._s >= 1.0:
            self._s = min(1.0, max(0.0, self._s))
            self._v = 0.0

        rl, rr = self._radii()
        # Both reels turn anticlockwise on screen while the tape runs left to right
        self._phi[0] = (self._phi[0] - self._v / rl * dt) % math.tau
        self._phi[1] = (self._phi[1] - self._v / rr * dt) % math.tau
        self._phi_g = (self._phi_g + self._v / self._rg * dt) % math.tau

        # Lamp panel: blink rate follows how hard the drive is working
        rate = 0.5 + 7.0 * abs(self._v) / self._V_WIND
        flip = self._rng.rand(len(self._lamp_on)) < rate * dt
        self._lamp_on ^= flip
        self._shake *= math.exp(-dt * 7.0)
        self._lamp_flash *= math.exp(-dt * 3.0)

    # ----------------------------------------------------------------- render

    def _segment(self, frame: np.ndarray, p0, p1, col: np.ndarray) -> None:
        h, w = self._h, self._w
        n = int(min(4 * (w + h), max(abs(p1[0] - p0[0]), abs(p1[1] - p0[1])) + 2))
        xs = np.rint(np.linspace(p0[0], p1[0], n)).astype(np.int32)
        ys = np.rint(np.linspace(p0[1], p1[1], n)).astype(np.int32)
        m = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
        frame[ys[m], xs[m]] = col

    def _draw_tape(self, frame: np.ndarray, radii: tuple[float, float]) -> None:
        """Tape strands: under each pack, round its guide roller, across the head."""
        cy, rg = self._cy, self._rg + 0.5
        tape = self._tape * 1.15
        edge = self._tape * 0.7
        ends = []
        for i, (cx, rp) in enumerate(zip(self._cx, radii, strict=True)):
            gx, gy = self._rollers[i]
            ddx, ddy = gx - cx, gy - cy
            dist = math.hypot(ddx, ddy)
            if dist <= abs(rp - rg) + 1e-3:
                ends.append((gx, gy + rg))
                continue
            alpha = math.atan2(ddy, ddx)
            beta = math.acos(max(-1.0, min(1.0, (rp - rg) / dist)))
            # Lower outer tangent: the normal pointing down the screen
            cands = [alpha + beta, alpha - beta]
            ang = max(cands, key=lambda a: math.sin(a))
            nx, ny = math.cos(ang), math.sin(ang)
            t1 = (cx + rp * nx, cy + rp * ny)
            t2 = (gx + rg * nx, gy + rg * ny)
            self._segment(frame, t1, t2, tape)
            self._segment(frame, (t1[0] + nx, t1[1] + ny), (t2[0] + nx, t2[1] + ny), edge)
            # Wrap round the bottom of the roller to the horizontal run
            a0, a1 = ang, math.pi / 2
            for a in np.linspace(a0, a1, 6):
                px, py = gx + rg * math.cos(a), gy + rg * math.sin(a)
                ix, iy = int(round(px)), int(round(py))
                if 0 <= ix < self._w and 0 <= iy < self._h:
                    frame[iy, ix] = tape
            ends.append((gx, gy + rg))
        (x0, y0), (x1, y1) = ends
        self._segment(frame, (x0, y0), (x1, y1), tape)
        self._segment(frame, (x0, y0 + 1), (x1, y1 + 1), edge)

    def _draw_rollers(self, frame: np.ndarray) -> None:
        h, w, rg = self._h, self._w, self._rg
        for gx, gy in self._rollers:
            for k in range(2):
                a = self._phi_g + k * math.pi
                ix = int(round(gx + 0.65 * rg * math.cos(a)))
                iy = int(round(gy + 0.65 * rg * math.sin(a)))
                if 0 <= ix < w and 0 <= iy < h:
                    frame[iy, ix] = self._plate * 0.4

    def _draw_reel(self, frame: np.ndarray, reel: dict, phi: float, rp: float) -> None:
        x0, x1 = reel["x0"], reel["x1"]
        if x1 <= x0:
            return
        pb = int(round(phi / math.tau * _NA)) & _AMASK
        idx = ((reel["t"] - pb) & _AMASK) * self._nr + reel["rq"]
        cls = self._cls_lut[idx]
        sub = frame[:, x0:x1]
        inside = reel["in"]
        opaque = (cls != _OPEN) & inside
        col = self._cls_col[cls] * reel["shade"][..., None]
        np.copyto(sub, col, where=opaque[..., None])
        r = reel["r"]
        pack = (cls == _OPEN) & inside & (r < rp)
        if pack.any():
            g = self._pack_lut[idx[pack]] * reel["sheen"][pack]
            g = np.where(r[pack] > rp - 1.2, g * 1.3, g)
            sub[pack] = self._tape * g[:, None]

    def _draw_lamps(self, frame: np.ndarray) -> None:
        h, w, ls = self._h, self._w, self._ls
        flash = self._lamp_flash
        for (x, y), ci, on in zip(self._lamp_pos, self._lamp_col_idx, self._lamp_on, strict=True):
            c = self._lamp_cols[ci]
            lit = 1.0 if on else 0.14
            lit = max(lit, flash)
            y0, x0 = max(0, y - ls // 2), max(0, x - ls // 2)
            y1, x1 = min(h, y - ls // 2 + ls), min(w, x - ls // 2 + ls)
            if y1 > y0 and x1 > x0:
                frame[y0:y1, x0:x1] = c * lit
            if lit > 0.5:
                add_kernel(frame, self._lamp_kernels[ci], x, y, 0.35 * lit)
        for (x, y), m in zip(self._glyph_pos, _GLYPH_ORDER, strict=True):
            spr = self._glyphs[m]
            if m == self._mode:
                add_kernel(frame, self._mode_kernel, x + 3, y + 2, 0.3)
                blit_sprite(frame, spr, x, y, self._mode_col / 255.0)
            else:
                blit_sprite(frame, spr, x, y, self._glyph_dim / 255.0)

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        for dt in self._steps(t):
            self._step(dt)

        self._build_bg(palette)
        frame = self._bg.copy()
        radii = self._radii()
        self._draw_tape(frame, radii)
        self._draw_rollers(frame)
        for reel, phi, rp in zip(self._reels, self._phi, radii, strict=True):
            self._draw_reel(frame, reel, phi, rp)
        self._draw_lamps(frame)

        if self._shake > 0.05 and self.shake_enabled and h > 4:
            k = int(round(self._shake * 2 * math.sin(self._time * 70)))
            if k:
                frame = np.roll(frame, k, axis=0)
        np.clip(frame, 0, 255, out=frame)
        return frame.astype(np.uint8)


reeltoreel = _ReelToReelEffect()
