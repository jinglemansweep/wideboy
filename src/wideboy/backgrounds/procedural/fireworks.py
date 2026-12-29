"""New Year fireworks over a city skyline, reflected in a river."""

from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import add_kernel, box_blur, glow_kernel

# Particle kinds and per-kind physics (index by kind)
_TRAIL, _STAR, _WILLOW, _CRACKLE, _SMOKE = range(5)
_GRAVITY = np.array([16.0, 13.0, 19.0, 13.0, -2.5], dtype=np.float32)
_DRAG = np.array([2.4, 1.5, 2.6, 1.5, 0.9], dtype=np.float32)

# Shell types
PEONY, CHRYSANTHEMUM, WILLOW, RING, PALM, CRACKLE = range(6)
_SHELL_P = np.array([0.24, 0.2, 0.14, 0.14, 0.14, 0.14])

_GOLD = np.array([255, 165, 55], dtype=np.float32)
_WHITE = np.array([255, 245, 225], dtype=np.float32)
# Classic firework hues, mixed in with the palette's colours
_HUES = np.array(
    [
        [255, 40, 40],
        [40, 255, 90],
        [70, 120, 255],
        [255, 60, 220],
        [255, 210, 40],
        [60, 230, 255],
    ],
    dtype=np.float32,
)

_ROCKET_G = 40.0  # px/s^2 on rising shells


def _bright(col) -> np.ndarray:
    """Scale a colour up so its strongest channel is 255 (greys become white)."""
    c = np.array(col, dtype=np.float32)
    return c * (255.0 / max(float(c.max()), 1.0))


def _half(a: np.ndarray) -> np.ndarray:
    """2x2 box downsample of the even-sized top-left part of ``a``."""
    hh, ww = a.shape[0] // 2, a.shape[1] // 2
    a = a[: hh * 2, : ww * 2]
    return (a[0::2, 0::2] + a[1::2, 0::2] + a[0::2, 1::2] + a[1::2, 1::2]) * 0.25


def _add_up(frame: np.ndarray, half: np.ndarray) -> None:
    """Add a half-res buffer to ``frame``, nearest-neighbour upscaled."""
    hh, ww = half.shape[:2]
    h, w = frame.shape[:2]
    if h == hh * 2 and w == ww * 2:
        frame.reshape(hh, 2, ww, 2, -1)[...] += half[:, None, :, None]
        return
    for dy in (0, 1):
        for dx in (0, 1):
            frame[dy : hh * 2 : 2, dx : ww * 2 : 2] += half


def add_bloom(frame: np.ndarray, light: np.ndarray, strength: float) -> None:
    """Add a soft half-res glow of an additive light buffer to ``frame``."""
    if light.shape[0] < 4 or light.shape[1] < 4:
        return
    # Clamp hot spots so a burst core blooms round rather than as a bright box
    half = np.minimum(_half(light), 320.0)
    half = box_blur(box_blur(half, 2), 1)
    half *= strength
    _add_up(frame, half)


class FireworkShow:
    """Rockets, bursts, trails and smoke. Shared by fireworks and countdown.

    The owner decides when to ``launch``; ``step`` runs the physics and
    ``draw_smoke``/``draw_light`` render into a float32 frame. ``flash``,
    ``flash_col`` and ``shake`` are beats for the owner to apply, and
    ``bursts`` (x, y, colour, age, big) lets it light nearby scenery.
    """

    MAX_PARTICLES = 5000
    MAX_ROCKETS = 24

    def __init__(self, w: int, h: int, seed: int, floor_y: int | None = None) -> None:
        self.w, self.h = w, h
        self.floor_y = h if floor_y is None else floor_y
        self.rng = np.random.RandomState(seed)
        n = self.MAX_PARTICLES
        self.x = np.zeros(n, dtype=np.float32)
        self.y = np.zeros(n, dtype=np.float32)
        self.vx = np.zeros(n, dtype=np.float32)
        self.vy = np.zeros(n, dtype=np.float32)
        self.life = np.zeros(n, dtype=np.float32)
        self.max = np.ones(n, dtype=np.float32)
        self.kind = np.zeros(n, dtype=np.int32)
        self.col = np.zeros((n, 3), dtype=np.float32)
        self.trail = np.zeros(n, dtype=bool)
        self.cursor = 0
        self.rockets: list[dict] = []
        self.bursts: list[list] = []
        self.flash = 0.0
        self.flash_col = _WHITE.copy()
        self.shake = 0.0
        self.colors = _HUES.copy()
        self._core = glow_kernel(7, (1.0, 1.0, 1.0), 1.8)

    def set_palette(self, palette: Palette) -> None:
        pal = [_bright(c) for c in (palette.primary, palette.secondary, palette.accent)]
        pal.append(_bright(palette.highlight))
        # Palette colours twice as likely as the fixed hues
        self.colors = np.vstack([pal, pal, _HUES]).astype(np.float32)

    # -------------------------------------------------------------- particles

    def _emit(self, x, y, vx, vy, life, kind: int, col, trail: bool = False) -> None:
        life = np.atleast_1d(np.asarray(life, dtype=np.float32))
        n = len(life)
        if n == 0:
            return
        idx = (self.cursor + np.arange(n)) % self.MAX_PARTICLES
        self.cursor = int((self.cursor + n) % self.MAX_PARTICLES)
        self.x[idx] = x
        self.y[idx] = y
        self.vx[idx] = vx
        self.vy[idx] = vy
        self.life[idx] = life
        self.max[idx] = life
        self.kind[idx] = kind
        self.col[idx] = col
        self.trail[idx] = trail

    # ---------------------------------------------------------------- rockets

    def launch(self, x: float | None = None, shell: int | None = None, big: bool = False) -> None:
        if len(self.rockets) >= self.MAX_ROCKETS:
            return
        rng = self.rng
        w, h = self.w, self.h
        if x is None:
            x = float(rng.uniform(w * 0.04, w * 0.96))
        top = h * (0.12 if big else 0.16)
        apex = float(rng.uniform(top, h * (0.3 if big else 0.42)))
        rise = max(4.0, self.floor_y - apex)
        if shell is None:
            shell = int(rng.choice(len(_SHELL_P), p=_SHELL_P))
        i, j = rng.randint(len(self.colors), size=2)
        self.rockets.append(
            {
                "x": float(x),
                "y": float(self.floor_y),
                "vx": float(rng.uniform(-10, 10)),
                "vy": -math.sqrt(2 * _ROCKET_G * rise),
                "shell": shell,
                "col": self.colors[i],
                "col2": self.colors[j],
                "size": float(rng.uniform(0.85, 1.15)) * (1.35 if big else 1.0),
                "big": big,
            }
        )

    def _sphere(self, n: int, speed: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Velocities of a spherical shell seen side-on (dense at the rim)."""
        rng = self.rng
        ang = rng.uniform(0, math.tau, n)
        c = rng.uniform(-1, 1, n)
        sp = speed * np.sqrt(1 - c * c) * rng.uniform(0.92, 1.0, n)
        return np.cos(ang) * sp, np.sin(ang) * sp, sp / speed

    def _explode(self, r: dict) -> None:
        rng = self.rng
        x, y, size = r["x"], r["y"], r["size"]
        col, col2 = r["col"], r["col2"]
        shell = r["shell"]
        speed = 46.0 * size
        n = int(90 * size * size)
        bvx, bvy = r["vx"] * 0.3, r["vy"] * 0.3

        if shell in (PEONY, CHRYSANTHEMUM, CRACKLE):
            vx, vy, rel = self._sphere(n, speed)
            if shell == CRACKLE:
                cols = np.repeat((_GOLD * 0.5 + _WHITE * 0.5)[None], n, axis=0)
                kind = _CRACKLE
            else:
                cols = np.repeat(col[None], n, axis=0)
                if shell == PEONY and rng.random_sample() < 0.35:
                    cols[rel < 0.55] = col2  # two-colour peony
                kind = _STAR
            life = rng.uniform(1.1, 1.6, n)
            self._emit(x, y, vx + bvx, vy + bvy, life, kind, cols, trail=shell == CHRYSANTHEMUM)
        elif shell == WILLOW:
            n = int(n * 0.8)
            vx, vy, _ = self._sphere(n, speed * 0.9)
            life = rng.uniform(2.4, 3.2, n)
            self._emit(x, y, vx + bvx, vy + bvy, life, _WILLOW, _GOLD, trail=True)
        elif shell == RING:
            n = int(n * 0.6)
            ang = np.linspace(0, math.tau, n, endpoint=False) + rng.uniform(0, 0.1, n)
            tilt = rng.uniform(0.0, 1.2)
            rot = rng.uniform(0, math.tau)
            sp = speed * rng.uniform(0.95, 1.0, n)
            ux, uy = np.cos(ang) * sp, np.sin(ang) * sp * math.cos(tilt)
            vx = ux * math.cos(rot) - uy * math.sin(rot)
            vy = ux * math.sin(rot) + uy * math.cos(rot)
            self._emit(x, y, vx + bvx, vy + bvy, rng.uniform(1.2, 1.5, n), _STAR, col)
            cvx, cvy, _ = self._sphere(16, speed * 0.35)
            self._emit(x, y, cvx + bvx, cvy + bvy, rng.uniform(0.8, 1.1, 16), _STAR, col2)
        else:  # PALM: a few thick arms of gold-tinted stars with trails
            arms = int(rng.randint(6, 10))
            per = 10
            base = np.repeat(np.linspace(0, math.tau, arms, endpoint=False), per)
            ang = base + rng.uniform(0, math.tau) + rng.normal(0, 0.05, arms * per)
            sp = speed * np.tile(np.linspace(0.45, 1.1, per), arms)
            arm_col = col * 0.5 + _GOLD * 0.5
            life = rng.uniform(1.4, 1.9, arms * per)
            self._emit(
                x,
                y,
                np.cos(ang) * sp + bvx,
                np.sin(ang) * sp + bvy,
                life,
                _STAR,
                arm_col,
                trail=True,
            )

        k = 6
        self._emit(
            x + rng.normal(0, 3, k),
            y + rng.normal(0, 3, k),
            rng.normal(0, 5, k),
            rng.normal(0, 4, k),
            rng.uniform(3.0, 5.0, k),
            _SMOKE,
            0.0,
        )
        self.bursts.append([x, y, col.copy(), 0.0, r["big"]])
        if len(self.bursts) > 32:
            self.bursts.pop(0)
        self.flash = min(1.0, self.flash + (0.55 if r["big"] else 0.18))
        self.flash_col = col.copy()
        if r["big"]:
            self.shake = min(3.0, self.shake + 2.0)

    # ------------------------------------------------------------- simulation

    def step(self, dt: float) -> None:
        rng = self.rng
        kept = []
        for r in self.rockets:
            r["vy"] += _ROCKET_G * dt
            r["x"] += r["vx"] * dt
            r["y"] += r["vy"] * dt
            n = int(rng.poisson(70 * dt)) + 1
            self._emit(
                r["x"] + rng.normal(0, 0.4, n),
                r["y"] + rng.uniform(0, 2, n),
                rng.normal(0, 3, n),
                rng.uniform(4, 14, n),
                rng.uniform(0.25, 0.55, n),
                _TRAIL,
                _GOLD * 0.8,
            )
            if r["vy"] >= -6.0:
                self._explode(r)
            else:
                kept.append(r)
        self.rockets = kept

        alive = self.life > 0
        # Trailing stars shed short-lived gold sparks
        shed = alive & self.trail & (rng.random_sample(self.MAX_PARTICLES) < dt * 18)
        idx = np.flatnonzero(shed)
        if len(idx):
            cols = self.col[idx] * 0.35 + _GOLD * 0.65
            self._emit(
                self.x[idx],
                self.y[idx],
                self.vx[idx] * 0.1,
                self.vy[idx] * 0.1,
                rng.uniform(0.25, 0.5, len(idx)),
                _TRAIL,
                cols,
            )
            alive = self.life > 0

        if alive.any():
            k = self.kind[alive]
            drag = 1.0 - np.minimum(1.0, _DRAG[k] * dt)
            self.vx[alive] *= drag
            self.vy[alive] = self.vy[alive] * drag + _GRAVITY[k] * dt
            self.x[alive] += self.vx[alive] * dt
            self.y[alive] += self.vy[alive] * dt
            self.life[alive] -= dt

        for b in self.bursts:
            b[3] += dt
        self.bursts = [b for b in self.bursts if b[3] < 1.5]
        self.flash *= math.exp(-dt * 7.0)
        self.shake = max(0.0, self.shake - dt * 8.0)

    # ----------------------------------------------------------------- render

    def _visible(self, sel: np.ndarray):
        idx = np.flatnonzero(sel)
        x = self.x[idx].astype(np.int32)
        y = self.y[idx].astype(np.int32)
        m = (x >= 0) & (x < self.w) & (y >= 0) & (y < self.h)
        return idx[m], x[m], y[m]

    def draw_smoke(self, frame: np.ndarray, smoke_col: np.ndarray) -> None:
        h, w = self.h, self.w
        hh, ww = h // 2, w // 2
        if hh < 2 or ww < 2:
            return
        idx, x, y = self._visible((self.life > 0) & (self.kind == _SMOKE))
        if not len(idx):
            return
        a = self.life[idx] / self.max[idx]
        dens = np.bincount(
            (y // 2).clip(0, hh - 1) * ww + (x // 2).clip(0, ww - 1),
            weights=a * a * (1 - a) * 4,
            minlength=hh * ww,
        ).reshape(hh, ww)
        dens = box_blur(dens.astype(np.float32), 4)
        alpha = np.clip(dens * 1.4, 0.0, 0.4)
        # Blend only the rows the smoke reaches
        rows = np.flatnonzero(alpha.max(axis=1) > 0.004)
        if not len(rows):
            return
        r0, r1 = int(rows[0]), int(rows[-1]) + 1
        alpha = np.repeat(np.repeat(alpha[r0:r1], 2, axis=0), 2, axis=1)[..., None]
        sub = frame[r0 * 2 : r1 * 2, : ww * 2]
        sub += (smoke_col - sub) * alpha

    def draw_light(self, frame: np.ndarray, bloom: float = 1.2) -> None:
        light = np.zeros_like(frame)
        self.render_light(light)
        frame += light
        add_bloom(frame, light, bloom)

    def render_light(self, light: np.ndarray) -> None:
        """Add the additive light of sparks, rockets and burst cores to ``light``."""
        h, w = self.h, self.w
        idx, x, y = self._visible((self.life > 0) & (self.kind != _SMOKE))
        if len(idx):
            a = self.life[idx] / self.max[idx]
            k = self.kind[idx]
            col = self.col[idx]
            wh = np.clip((a - 0.78) * 4.5, 0.0, 1.0)[:, None]
            star = (col * (1 - wh) + _WHITE * wh) * (a**1.1)[:, None] * 1.2
            # Dying embers sputter
            sputter = (a > 0.25) | (self.rng.random_sample(len(a)) < 0.6)
            star *= sputter[:, None]
            willow = col * np.stack([np.ones_like(a), 0.7 + 0.3 * a, 0.4 + 0.6 * a], 1)
            willow *= (a**0.6 * 0.9)[:, None]
            crackle = np.where(
                (a > 0.45)[:, None],
                star,
                _WHITE * (1.6 * (self.rng.random_sample(len(a)) < 0.35))[:, None],
            )
            trail = col * (a**1.5 * 0.8)[:, None]
            c = np.select(
                [(k == _STAR)[:, None], (k == _WILLOW)[:, None], (k == _CRACKLE)[:, None]],
                [star, willow, crackle],
                trail,
            )
            flat = y * w + x
            for ch in range(3):
                light[..., ch] += np.bincount(flat, weights=c[:, ch], minlength=h * w).reshape(h, w)
        for r in self.rockets:
            rx, ry = int(r["x"]), int(r["y"])
            if 0 <= rx < w and 0 <= ry < h:
                light[ry, rx] += _WHITE
        for bx, by, bcol, age, big in self.bursts:
            if age < 0.4:
                s = math.exp(-age * 14.0) * (0.9 if big else 0.55)
                add_kernel(light, self._core, int(bx), int(by), (bcol * 0.5 + _WHITE * 0.5) * s)

    def illumination(self) -> np.ndarray:
        """(w, 3) light falling on the ground below recent bursts."""
        out = np.zeros((self.w, 3), dtype=np.float32)
        xs = np.arange(self.w, dtype=np.float32)
        for bx, _by, bcol, age, big in self.bursts:
            s = math.exp(-age * 2.5) * (0.45 if big else 0.25)
            out += np.exp(-(((xs - bx) / 140.0) ** 2))[:, None] * (bcol * s)
        return out


class _FireworksEffect(Effect):
    name = "fireworks"
    default_palette = "neon"
    tags = ("newyear", "energetic")

    _CYCLE = 45.0  # seconds between finales
    _FINALE = (24.0, 29.0)  # finale window within the cycle

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        world = np.random.RandomState(2027)
        self._river_h = max(3, h // 10)
        self._ground = h - self._river_h
        self._show = FireworkShow(w, h, seed=31, floor_y=self._ground)
        self._rng = np.random.RandomState(12)
        self._time = 0.0
        self._timer = 0.3
        self._finale_timer = 0.0
        self._bg_key = None

        n_stars = max(8, w // 10)
        self._star_x = world.randint(0, w, n_stars)
        self._star_y = world.randint(0, max(1, int(h * 0.5)), n_stars)
        self._star_ph = world.uniform(0, math.tau, n_stars).astype(np.float32)

        # Skyline: building tops per column, plus lit windows
        top = np.full(w, self._ground, dtype=np.int32)
        shade = np.zeros(w, dtype=np.float32)
        windows = np.zeros((h, w), dtype=np.float32)
        x = 0
        while x < w:
            bw = int(world.randint(7, 28))
            bh = int(world.uniform(h * 0.08, h * 0.34))
            if world.random_sample() < 0.12:
                bh = int(h * world.uniform(0.38, 0.5))  # tower
                sx = min(w - 1, x + bw // 2)
                top[sx] = min(top[sx], self._ground - bh - int(h * 0.1))  # spire
            y0 = max(0, self._ground - bh)
            span = slice(x, min(w, x + bw))
            top[span] = np.minimum(top[span], y0)
            shade[span] = world.uniform(0.6, 1.0)
            lit = world.random_sample() * 0.4
            for wy in range(y0 + 2, self._ground - 1, 3):
                for wx in range(x + 2, min(w, x + bw) - 1, 3):
                    if world.random_sample() < lit:
                        windows[wy, wx] = world.uniform(0.5, 1.0)
            x += bw + int(world.randint(0, 3))
        ys = np.arange(h)[:, None]
        # Only the band of rows the skyline occupies is stored and drawn
        self._band = int(top.min())
        band = slice(self._band, self._ground)
        bmask = (ys >= top[None, :]) & (ys < self._ground)
        self._edge = (bmask & ~np.roll(bmask, 1, axis=0))[band]  # roof line
        self._bmask = bmask[band]
        self._shade = shade
        self._windows = windows[band]

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w

        def mix(base, col) -> np.ndarray:
            return np.array(base, dtype=np.float32) * 0.8 + np.array(col, dtype=np.float32) * 0.2

        top = mix((2, 3, 12), palette.dim)
        bottom = mix((22, 14, 34), palette.secondary)
        g = max(1, self._ground - 1)
        f = np.clip(np.arange(h, dtype=np.float32) / g, 0, 1)[:, None, None] ** 1.6
        self._bg = np.repeat(top * (1 - f) + bottom * f, w, axis=1).astype(np.float32)
        self._show.set_palette(palette)
        self._smoke_col = mix((38, 34, 46), palette.dim)
        self._water = mix((4, 6, 16), palette.primary) * 0.7

        bcol = mix((9, 9, 16), palette.dim)
        rows = self._ground - self._band
        build = bcol * self._shade[None, :, None] * np.ones((rows, 1, 1), dtype=np.float32)
        build[self._edge] += mix((20, 20, 30), palette.primary)
        warm = mix((255, 190, 100), palette.highlight)
        build += self._windows[..., None] * warm * 0.55
        self._build = build

    # ------------------------------------------------------------- simulation

    def _step(self, dt: float) -> None:
        self._time += dt
        show, rng, w = self._show, self._rng, self._w
        phase = self._time % self._CYCLE
        if self._FINALE[0] <= phase < self._FINALE[1]:
            self._finale_timer -= dt
            if self._finale_timer <= 0:
                self._finale_timer = float(rng.uniform(0.12, 0.25))
                show.launch(big=rng.random_sample() < 0.25)
        else:
            self._timer -= dt
            if self._timer <= 0:
                self._timer = float(rng.uniform(0.5, 1.4))
                if rng.random_sample() < 0.25:  # matched pair
                    x = float(rng.uniform(w * 0.1, w * 0.4))
                    shell = int(rng.choice(len(_SHELL_P), p=_SHELL_P))
                    show.launch(x, shell)
                    show.launch(w - x, shell)
                else:
                    show.launch(big=rng.random_sample() < 0.1)
        show.step(dt)

    # ----------------------------------------------------------------- render

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        for dt in self._steps(t):
            self._step(dt)

        self._build_bg(palette)
        frame = self._bg.copy()
        show = self._show
        g = self._ground

        tw = 0.5 + 0.5 * np.sin(self._time * 2.1 + self._star_ph)
        frame[self._star_y, self._star_x] += (25 + 70 * tw)[:, None]

        show.draw_smoke(frame, self._smoke_col)
        show.draw_light(frame)
        if self.flash_enabled and show.flash > 0.02:
            frame[:g] += show.flash_col * (show.flash * 0.16)

        # Skyline, its roof lines catching the light of nearby bursts
        lit = self._build.copy()
        illum = show.illumination()
        ey, ex = np.nonzero(self._edge)
        lit[ey, ex] += illum[ex] * 0.6
        np.copyto(frame[self._band : g], lit, where=self._bmask[..., None])

        # River: a rippling, dimmed reflection of the sky above the skyline
        frame[g:] = self._water
        for k in range(h - g):
            src = g - 1 - k * 2
            if src < 0:
                break
            shift = int(round(1.5 * math.sin(self._time * 2.3 + k * 1.7)))
            frame[g + k] += np.roll(frame[src], shift, axis=0) * (0.42 - 0.05 * k)

        if self.shake_enabled and show.shake > 0.3:
            amp = int(round(show.shake))
            dx = int(self._rng.randint(-amp, amp + 1))
            if dx:
                frame = np.roll(frame, dx, axis=1)

        return np.clip(frame, 0, 255).astype(np.uint8)


fireworks = _FireworksEffect()
