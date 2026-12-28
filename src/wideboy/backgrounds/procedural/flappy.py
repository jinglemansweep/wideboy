from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import blit_sprite, compile_sprite

# A small round bird with a lantern, three wing frames
_BIRD = (
    [
        "   kkk    ",
        "  kbbbk   ",
        " kbbwbek  ",
        "kwwbbbbkoo",
        "kwwbbrrk  ",
        " kbbrrrk  ",
        "  kkkkk   ",
        "     l    ",
        "     L    ",
    ],
    [
        "   kkk    ",
        "  kbbbk   ",
        " kbbbbek  ",
        "kbbbbbbkoo",
        "kwwbbrrk  ",
        "kwwbrrrk  ",
        " kkkkkk   ",
        "     l    ",
        "     L    ",
    ],
    [
        "   kkk    ",
        "  kbbbk   ",
        " kbbbbek  ",
        " kbbbbbkoo",
        " kbbbrrk  ",
        "kwwbrrrk  ",
        "kwwkkkk   ",
        "     l    ",
        "     L    ",
    ],
)
_BIRD_COLS = {
    "k": (40, 26, 18),
    "b": (150, 96, 52),
    "w": (110, 70, 40),
    "r": (230, 96, 40),
    "e": (10, 10, 10),
    "o": (240, 190, 60),
    "l": (90, 80, 60),
    "L": (255, 220, 120),
}
_BAT = (["k   k", "kk kk", " kkk "], ["     ", "kkkkk", " k k "])

# 3x5 digits for the score
_DIGITS = (
    "111101101101111",
    "010110010010111",
    "111001111100111",
    "111001111001111",
    "101101111001001",
    "111100111001111",
    "111100111101111",
    "111001001001001",
    "111101111101111",
    "111101111001111",
)

_PLAY, _FALL, _FADE = 0, 1, 2


class _FlappyEffect(Effect):
    """A little bird with a lantern flapping through a crystal cave.

    The bird flits between jagged stalactites and stalagmites, and its
    lantern lights the rock around it while crystals glow in the palette
    colours. The cave scrolls past in layers. An autopilot steers for each
    gap with a little wander and the odd lapse, so the bird racks up a score
    and now and then clips the rock: a burst of feathers, a jolt, a tumble
    to the floor and a fade back to the start. The best score is kept, and
    bats flutter past in the background from time to time.
    """

    name = "flappy"
    default_palette = "neon"
    tags = ("game", "retro")
    capture_at = 12.0  # threading a gap, for the README screenshot

    # Physics at h=64 (scaled with h)
    _GRAVITY = 1300.0
    _FLAP_VEL = -165.0
    _MAX_FALL = 400.0
    _SPEED = 80.0
    _SPACING = 150.0
    _GAP = 25.0
    _COL_W = 28.0
    _SIM_HZ = 120.0
    # Autopilot
    _WANDER_RANGE = 6.0
    _FLAP_MARGIN = 2.5
    _STRAY_FLAP_RATE = 0.8
    _LAPSE_MIN = 9.0
    _LAPSE_MAX = 22.0
    _N_VARIANTS = 6

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ init

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._s = h / 64.0
        self._rng = np.random.RandomState(42)
        self._world_rng = np.random.RandomState(1984)
        self._bird_x = w // 2 - max(len(r) for r in _BIRD[0]) // 2  # centred on the panel
        self._bird_spr = None
        self._best = 0
        self._L = max(64, w * 2)
        self._far_scroll = 0.0
        self._mid_scroll = 0.0
        self._shake = 0.0
        self._time = 0.0
        # Particle pool (feathers, sparks, dust)
        n = 160
        self._ppx = np.zeros(n, dtype=np.float32)
        self._ppy = np.zeros(n, dtype=np.float32)
        self._pvx = np.zeros(n, dtype=np.float32)
        self._pvy = np.zeros(n, dtype=np.float32)
        self._plife = np.zeros(n, dtype=np.float32)
        self._pkind = np.zeros(n, dtype=np.int32)
        self._pnext = 0
        self._bats = None
        self._next_bats = 8.0
        self._bake_world()
        self._reset()
        self._last_t = None
        self._bg_key = None

    def _reset(self) -> None:
        s = self._s
        self._bird_y = self._h * 0.45
        self._bird_vy = 0.0
        self._state = _PLAY
        self._state_t = 0.0
        self._score = 0
        self._wander = 0.0
        self._wander_t = 0.0
        self._lapse = 0.0
        self._lapse_t = self._rng.uniform(self._LAPSE_MIN, self._LAPSE_MAX)
        self._cols: list[list] = []  # [x, gap centre, top variant, bottom variant, passed]
        x = self._w * 0.6
        while x < self._w + self._SPACING * s:
            self._spawn_col(x)
            x += self._SPACING * s

    def _bake_world(self) -> None:
        """Rock textures as greyscale shading + masks; coloured per palette."""
        h, s, L, w = self._h, self._s, self._L, self._w
        rng = self._world_rng
        x = np.arange(L + w, dtype=np.float32)
        Y = np.arange(h, dtype=np.float32)[:, None]

        def profile(scale: float, amp: float) -> np.ndarray:
            k = np.arange(1, 6)
            out = np.zeros(L, dtype=np.float32)
            xs = np.arange(L, dtype=np.float32)
            for i in k:
                cyc = int(rng.randint(2, 9)) * i
                out += np.sin(xs * math.tau * cyc / L + rng.uniform(0, 6)) / i
            out = (out - out.min()) / max(1e-6, np.ptp(out))
            out = scale + amp * out
            return np.concatenate([out, out[:w]])

        noise = rng.random_sample((h, L + w)).astype(np.float32)
        # Far wall: dim rock all over, with crystal seams
        far_ceil = profile(4 * s, 6 * s)
        far_floor = profile(4 * s, 6 * s)
        # Far wall: flowstone streaks running down, lumpy texture
        streak = 0.5 + 0.5 * np.sin(x * 0.21 + np.sin(x * 0.033) * 3.0)[None, :]
        lump = np.sin(x * 0.06)[None, :] * np.sin(Y * 0.35 + np.sin(x * 0.017)[None, :] * 2.0)
        self._far_shade = (0.18 + 0.07 * noise + 0.09 * streak + 0.06 * lump).astype(np.float32)
        far_rock = (Y < far_ceil[None, :]) | (Y >= h - far_floor[None, :])
        self._far_shade = np.where(far_rock, self._far_shade * 1.9, self._far_shade * 1.15)
        # Mid layer: heavier ceiling/floor bands
        self._mid_ceil = profile(2 * s, 6 * s).astype(np.int32)
        self._mid_floor = (h - profile(2 * s, 6 * s)).astype(np.int32)
        edge_c = np.clip(1.0 - (self._mid_ceil[None, :] - Y) / (3 * s + 1), 0, 1)
        edge_f = np.clip(1.0 - (Y - self._mid_floor[None, :]) / (3 * s + 1), 0, 1)
        self._mid_shade = (
            0.45
            + 0.2 * noise
            + 0.5
            * np.maximum(
                edge_c * (Y < self._mid_ceil[None, :]), edge_f * (Y >= self._mid_floor[None, :])
            )
        ).astype(np.float32)
        self._mid_mask = (Y < self._mid_ceil[None, :]) | (Y >= self._mid_floor[None, :])
        # Crystals: little glowing clusters in the far wall and mid bands
        n = max(4, L // 40)
        cx = rng.randint(0, L, n)
        cy = np.where(
            rng.random_sample(n) < 0.5, rng.uniform(0, 8 * s, n), h - rng.uniform(0, 8 * s, n)
        ).astype(np.int32)
        crole = rng.randint(0, 4, n)
        self._crys = np.zeros((h, L + w), dtype=np.int8) - 1
        for i in range(n):
            for _ in range(int(rng.randint(2, 6))):
                yy = int(np.clip(cy[i] + rng.randint(-2, 3) * s, 0, h - 1))
                xx = int(cx[i] + rng.randint(-3, 4) * s)
                ln = int(rng.randint(1, max(2, int(4 * s))))
                d = -1 if cy[i] > h / 2 else 1
                for j in range(ln):
                    y2 = yy - d * j
                    if 0 <= y2 < h and 0 <= xx < L:
                        self._crys[y2, xx] = crole[i]
        # Glow-worm threads hanging from the ceiling (role 4 = glow)
        for gx in rng.randint(0, L, max(4, L // 9)):
            top = int(far_ceil[gx]) + int(rng.randint(0, 3))
            ln = int(rng.randint(2, max(3, int(14 * s))))
            for j in range(ln):
                y2 = top + j
                if 0 <= y2 < h and self._crys[y2, gx] < 0:
                    self._crys[y2, gx] = 4 if j == ln - 1 else 5
        self._crys[:, L:] = self._crys[:, :w]

        # Column variants: tall jagged cones, tip at the bottom
        cw = max(3, int(round(self._COL_W * s)))
        self._cw = cw
        self._variants = []
        for _ in range(self._N_VARIANTS):
            hh = h
            yy = np.arange(hh, dtype=np.float32)[:, None]
            xx = np.arange(cw, dtype=np.float32)[None, :] - (cw - 1) / 2
            t = 1.0 - yy / hh  # 1 at the root, 0 at the tip
            jag = 1.0 + 0.18 * np.sin(yy * rng.uniform(0.5, 1.1) + rng.uniform(0, 6))
            half = (cw / 2) * (0.38 + 0.62 * t**0.6) * jag
            m = np.abs(xx) <= half
            shade = 0.55 + 0.45 * np.clip(-xx / np.maximum(half, 1), -1, 1)  # lit from the left
            shade = shade * (0.85 + 0.3 * rng.random_sample((hh, cw)))
            # Tip pixels, crystal flecks
            fleck = (rng.random_sample((hh, cw)) < 0.025) & m
            self._variants.append((m, shade.astype(np.float32), fleck, int(rng.randint(0, 4))))

    def _spawn_col(self, x: float) -> None:
        s, h = self._s, self._h
        gap = self._GAP * s
        lo, hi = gap / 2 + 6 * s, h - gap / 2 - 6 * s
        if self._cols:
            prev = self._cols[-1][1]
            lo2, hi2 = max(lo, prev - 16 * s), min(hi, prev + 16 * s)
        else:
            lo2, hi2 = lo, hi
        c = self._rng.uniform(lo2, max(lo2, hi2)) if hi > lo else h / 2
        v = self._N_VARIANTS
        self._cols.append([x, c, int(self._rng.randint(v)), int(self._rng.randint(v)), False])

    # ------------------------------------------------------------ simulation

    def _emit(self, x: float, y: float, n: int, kind: int, spd: float, up: float) -> None:
        rng = self._rng
        slot = (self._pnext + np.arange(n)) % len(self._ppx)
        self._pnext = int((self._pnext + n) % len(self._ppx))
        a = rng.uniform(0, math.tau, n)
        v = rng.uniform(0.3, 1.0, n) * spd
        self._ppx[slot] = x
        self._ppy[slot] = y
        self._pvx[slot] = np.cos(a) * v
        self._pvy[slot] = np.sin(a) * v - up
        self._plife[slot] = rng.uniform(0.6, 1.4, n)
        self._pkind[slot] = kind

    def _gap_of(self, col: list) -> tuple[float, float]:
        g = self._GAP * self._s / 2
        return col[1] - g, col[1] + g

    def _collided(self) -> bool:
        s = self._s
        bx0, bx1 = self._bird_x + 1 * s, self._bird_x + 8 * s
        by0, by1 = self._bird_y - 3 * s, self._bird_y + 3 * s
        if by1 >= self._h:
            return True
        for c in self._cols:
            if c[0] + self._cw * 0.8 <= bx0 or c[0] + self._cw * 0.2 >= bx1:
                continue
            top, bot = self._gap_of(c)
            if by0 < top or by1 > bot:
                return True
        return False

    def _step(self, dt: float) -> None:
        self._time += dt
        rng = self._rng
        s, w, h = self._s, self._w, self._h
        speed = self._SPEED * s
        self._shake = max(0.0, self._shake - dt * 3.0)

        if self._state == _PLAY:
            self._far_scroll = (self._far_scroll + speed * 0.25 * dt) % self._L
            self._mid_scroll = (self._mid_scroll + speed * 0.55 * dt) % self._L
            for c in self._cols:
                c[0] -= speed * dt
                if not c[4] and c[0] + self._cw < self._bird_x:
                    c[4] = True
                    self._score += 1
                    self._best = max(self._best, self._score)
                    top, bot = self._gap_of(c)
                    self._emit(c[0] + self._cw / 2, top, 4, 1, 30 * s, 0)
                    self._emit(c[0] + self._cw / 2, bot, 4, 1, 30 * s, 0)
            self._cols = [c for c in self._cols if c[0] + self._cw > -2]
            if not self._cols or self._cols[-1][0] < w - self._SPACING * s:
                self._spawn_col(
                    max(w + 2.0, self._cols[-1][0] + self._SPACING * s if self._cols else w)
                )

            # Autopilot
            self._wander_t -= dt
            if self._wander_t <= 0:
                self._wander = float(
                    np.clip(
                        self._wander + rng.uniform(-3.5, 3.5) * s,
                        -self._WANDER_RANGE * s,
                        self._WANDER_RANGE * s,
                    )
                )
                self._wander_t = rng.uniform(0.25, 0.7)
            self._lapse_t -= dt
            if self._lapse_t <= 0 and self._lapse <= 0:
                self._lapse = rng.uniform(0.25, 0.55)
                self._lapse_t = rng.uniform(self._LAPSE_MIN, self._LAPSE_MAX)
            self._lapse -= dt
            sub = max(1, math.ceil(dt * self._SIM_HZ))
            sdt = dt / sub
            g = self._GRAVITY * s
            for _ in range(sub):
                nxt = next((c for c in self._cols if c[0] + self._cw > self._bird_x), None)
                target = (nxt[1] + self._wander) if nxt else h / 2
                flap = self._lapse <= 0 and self._bird_y >= target and self._bird_vy > -30 * s
                if flap or rng.random_sample() < self._STRAY_FLAP_RATE * sdt:
                    room = (
                        self._bird_y
                        - (self._gap_of(nxt)[0] if nxt else 0)
                        - 3 * s
                        - self._FLAP_MARGIN * s
                    )
                    vmax = math.sqrt(2.0 * g * max(0.0, room))
                    self._bird_vy = -min(-self._FLAP_VEL * s, vmax) * rng.uniform(0.65, 1.0)
                self._bird_vy = min(self._bird_vy + g * sdt, self._MAX_FALL * s)
                self._bird_y += self._bird_vy * sdt
                if self._bird_y < 3 * s:
                    self._bird_y = 3 * s
                    self._bird_vy = max(self._bird_vy, 0.0)
                if self._collided():
                    self._state, self._state_t = _FALL, 0.0
                    self._shake = 1.0
                    self._emit(self._bird_x + 4 * s, self._bird_y, 18, 0, 90 * s, 40 * s)
                    self._emit(self._bird_x + 5 * s, self._bird_y + 3 * s, 10, 1, 60 * s, 30 * s)
                    self._bird_vy = -60 * s
                    break
        elif self._state == _FALL:
            self._state_t += dt
            self._bird_vy = min(self._bird_vy + self._GRAVITY * s * dt, self._MAX_FALL * s)
            self._bird_y = min(self._bird_y + self._bird_vy * dt, h - 4 * s)
            if self._state_t > 1.4:
                self._state, self._state_t = _FADE, 0.0
        else:
            self._state_t += dt
            if self._state_t > 0.8:
                self._reset()

        # Particles: feathers drift, sparks fall
        a = self._plife > 0
        if a.any():
            k = self._pkind[a]
            grav = np.where(k == 0, 60.0, 140.0) * s
            drag = np.where(k == 0, 2.5, 0.8)
            self._pvx[a] -= self._pvx[a] * drag * dt
            self._pvy[a] += (grav - self._pvy[a] * drag * 0.5) * dt
            self._ppx[a] += self._pvx[a] * dt - (speed * 0.5 * dt if self._state == _PLAY else 0.0)
            self._ppy[a] += self._pvy[a] * dt
            self._plife[a] -= dt

        # Bats now and then
        self._next_bats -= dt
        if self._bats is None and self._next_bats <= 0:
            n = int(rng.randint(3, 7))
            y0 = rng.uniform(0.2, 0.6) * h
            self._bats = (
                w + rng.uniform(0, 40, n) * s,
                y0 + rng.uniform(-8, 8, n) * s,
                rng.uniform(0, 6, n),
            )
        if self._bats is not None:
            bx, by, bp = self._bats
            bx -= (speed * 0.4 + 30 * s) * dt
            by += np.sin(self._time * 3 + bp) * 6 * s * dt
            self._bats = (bx, by, bp)
            if (bx < -10).all():
                self._bats = None
                self._next_bats = rng.uniform(10.0, 20.0)

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)
        roles = np.stack([pri, sec, acc, hi])

        def mix(base, col, f=0.25) -> np.ndarray:
            return np.array(base, dtype=np.float32) * (1 - f) + col * f

        rock = mix((80, 72, 84), dim)
        far = self._far_shade[..., None] * rock * 0.85
        glow = sec * 0.5 + hi * 0.3 + 20
        ext = np.concatenate([roles * 0.55 + 25, (glow * 0.9)[None], (glow * 0.22)[None]])
        cr = self._crys >= 0
        far[cr] = ext[self._crys[cr]]
        self._far = far.astype(np.float32)
        mid = self._mid_shade[..., None] * rock * 0.9
        mc = cr & self._mid_mask & (self._crys < 4)
        mid[mc] = roles[self._crys[mc]] * 0.9 + 30
        self._mid = mid.astype(np.float32)
        self._col_rock = mix((96, 86, 94), dim)
        self._roles = roles
        cols = {k: tuple(int(c) for c in mix(v, hi, 0.1)) for k, v in _BIRD_COLS.items()}
        self._bird_spr = [compile_sprite(a, cols) for a in _BIRD]
        self._bat_spr = [compile_sprite(a, {"k": tuple(mix((20, 16, 24), dim, 0.3))}) for a in _BAT]
        self._lamp_col = mix((255, 200, 110), hi, 0.15)
        self._spark_col = acc * 0.6 + hi * 0.4
        self._feather_col = np.array(_BIRD_COLS["b"], dtype=np.float32) * 1.2
        self._score_col = mix((230, 230, 230), hi, 0.4)
        R = max(4, int(round(34 * self._s)))
        r = np.arange(-R, R + 1, dtype=np.float32)
        d2 = (r[:, None] ** 2 + r[None, :] ** 2) / (R * R)
        self._lamp_k = (1.4 * np.exp(-d2 * 2.5) * (d2 < 1)).astype(np.float32)
        self._lamp_r = R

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

        fo = int(self._far_scroll)
        mo = int(self._mid_scroll)
        frame = np.where(
            self._mid_mask[:, mo : mo + w, None],
            self._mid[:, mo : mo + w],
            self._far[:, fo : fo + w],
        ).astype(np.float32)
        self._draw_bats(frame)
        self._draw_cols(frame)
        self._draw_lamp(frame)
        self._draw_bird(frame)
        self._draw_particles(frame)
        self._draw_score(frame)
        if self._state == _FADE:
            frame *= max(0.0, 1.0 - self._state_t / 0.8)
        if self._shake > 0 and self.shake_enabled:
            d = int(round(self._shake * 2 * self._s * math.sin(self._time * 70)))
            if d:
                frame = np.roll(frame, d, axis=0)
        np.clip(frame, 0, 255, out=frame)
        return frame.astype(np.uint8)

    def _draw_cols(self, frame: np.ndarray) -> None:
        h, w, cw = self._h, self._w, self._cw
        for c in self._cols:
            x0 = int(round(c[0]))
            fx0, fx1 = max(0, x0), min(w, x0 + cw)
            if fx1 <= fx0:
                continue
            top, bot = self._gap_of(c)
            # Stalactite: the bottom `top` rows of a variant
            lt = int(round(top))
            if lt > 0:
                m, sh, fl, role = self._variants[c[2]]
                sl = (slice(h - lt, h), slice(fx0 - x0, fx1 - x0))
                self._paint(frame[0:lt, fx0:fx1], m[sl], sh[sl], fl[sl], role)
            lb = h - int(round(bot))
            if lb > 0:
                m, sh, fl, role = self._variants[c[3]]
                sl = (slice(h - lb, h), slice(fx0 - x0, fx1 - x0))
                self._paint(
                    frame[h - lb : h, fx0:fx1], m[sl][::-1], sh[sl][::-1], fl[sl][::-1], role
                )

    def _paint(
        self, region: np.ndarray, m: np.ndarray, sh: np.ndarray, fl: np.ndarray, role: int
    ) -> None:
        col = sh[..., None] * self._col_rock
        col = np.where(fl[..., None], self._roles[role] * 0.9 + 40, col)
        region[:] = np.where(m[..., None], col, region)

    def _draw_lamp(self, frame: np.ndarray) -> None:
        if self._state == _FADE:
            return
        h, w, R = self._h, self._w, self._lamp_r
        cx = self._bird_x + int(round(5 * self._s))
        cy = int(round(self._bird_y + 4 * self._s))
        flick = 0.9 + 0.1 * math.sin(self._time * 23) * math.sin(self._time * 7.7)
        x0, y0 = cx - R, cy - R
        fx0, fy0, fx1, fy1 = max(0, x0), max(0, y0), min(w, x0 + 2 * R + 1), min(h, y0 + 2 * R + 1)
        if fx1 <= fx0 or fy1 <= fy0:
            return
        k = self._lamp_k[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0] * flick
        reg = frame[fy0:fy1, fx0:fx1]
        reg *= (1.0 + k)[..., None]
        reg += k[..., None] * self._lamp_col * 0.16

    def _draw_bird(self, frame: np.ndarray) -> None:
        if self._bird_spr is None or self._state == _FADE:
            return
        s = self._s
        if self._state == _FALL:
            fr = 2
        else:
            fr = 0 if self._bird_vy < -40 * s else (1 if self._bird_vy < 60 * s else 2)
            fr = int(self._time * 12) % 3 if self._bird_vy < -40 * s else fr
        blit_sprite(frame, self._bird_spr[fr], self._bird_x, int(round(self._bird_y - 3)))

    def _draw_particles(self, frame: np.ndarray) -> None:
        a = self._plife > 0
        if not a.any():
            return
        h, w = self._h, self._w
        x = self._ppx[a].astype(np.int32)
        y = self._ppy[a].astype(np.int32)
        k = self._pkind[a]
        life = np.clip(self._plife[a], 0, 1)[:, None]
        col = np.where((k == 0)[:, None], self._feather_col, self._spark_col) * life
        m = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        frame[y[m], x[m]] = np.maximum(frame[y[m], x[m]], col[m])

    def _draw_bats(self, frame: np.ndarray) -> None:
        if self._bats is None:
            return
        bx, by, bp = self._bats
        for i in range(len(bx)):
            fr = int(self._time * 10 + bp[i]) % 2
            blit_sprite(frame, self._bat_spr[fr], int(bx[i]), int(by[i]))

    def _draw_score(self, frame: np.ndarray) -> None:
        h, w = self._h, self._w
        if h < 12 or w < 30:
            return
        self._draw_number(frame, self._score, 3, 2, self._score_col)
        best = self._best
        x = w - 3 - 4 * len(str(best))
        self._draw_number(frame, best, x, 2, self._score_col * 0.5)

    @staticmethod
    def _draw_number(frame: np.ndarray, n: int, x: int, y: int, col: np.ndarray) -> None:
        h, w = frame.shape[:2]
        for ch in str(n):
            g = _DIGITS[int(ch)]
            for i, bit in enumerate(g):
                if bit == "1":
                    yy, xx = y + i // 3, x + i % 3
                    if 0 <= yy < h and 0 <= xx < w:
                        frame[yy, xx] = col
            x += 4


flappy = _FlappyEffect()
