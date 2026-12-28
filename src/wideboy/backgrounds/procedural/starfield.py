from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import box_blur, glow_kernel


class _StarfieldEffect(Effect):
    """Cruising through deep space past a faint nebula.

    Stars stream out from a slowly drifting vanishing point, growing brighter
    and leaving motion streaks as they pass. Every so often the ship jumps to
    hyperspace: the stars stretch into long lines, the view flashes, and it
    drops back to cruise. Now and then a comet sails across with a glowing tail.
    """

    name = "starfield"
    default_palette = "mono"
    tags = ("particle", "calm", "dark")

    _N_STARS = 560
    _Z_MIN = 0.04
    _CRUISE = 0.11  # depth units per second
    _WARP = 2.4
    _JUMP_MIN = 18.0
    _JUMP_MAX = 30.0
    _JUMP_LEN = 3.6  # ramp up, hold, drop back
    _MAX_TAIL = 48  # samples per streak at full warp

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ init

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        rng = np.random.RandomState(1984)
        self._rng = np.random.RandomState(7)
        n = self._N_STARS
        self._f = max(4.0, h * 0.9)  # focal length in px
        self._sx = np.zeros(n, dtype=np.float32)  # world x, y (screen-units at z=1)
        self._sy = np.zeros(n, dtype=np.float32)
        self._sz = np.zeros(n, dtype=np.float32)
        self._kind = rng.choice(4, n, p=[0.7, 0.12, 0.1, 0.08])  # colour role per star
        self._mag = rng.uniform(0.35, 1.0, n).astype(np.float32) ** 1.5
        self._tw = rng.uniform(0, math.tau, n).astype(np.float32)
        self._respawn(np.arange(n), rng, z=rng.uniform(self._Z_MIN, 1.0, n))

        # Nebula: two blurred noise fields baked at a quarter resolution
        qh, qw = max(1, h // 4), max(1, w // 4)
        neb = []
        for _ in range(2):
            a = box_blur(rng.random_sample((qh, qw)).astype(np.float32), 2)
            a = box_blur(a, 2)
            a = (a - a.min()) / max(1e-6, float(a.max() - a.min()))
            a = np.clip(a * 1.8 - 0.75, 0, 1) ** 1.6
            a = np.repeat(np.repeat(a, 4, axis=0), 4, axis=1)
            full = np.zeros((h, w), dtype=np.float32)
            full[: a.shape[0], : a.shape[1]] = a[:h, :w]
            neb.append(box_blur(full, 2))
        self._neb = neb

        self._speed = self._CRUISE
        self._jump_t = -1.0
        self._next_jump = rng.uniform(8.0, 12.0)
        self._flash = 0.0
        self._flashed = False
        self._comet: list[float] | None = None  # x, y, vx, vy
        self._next_comet = rng.uniform(6.0, 14.0)
        self._time = 0.0
        self._last_t = None
        self._bg_key = None

    def _respawn(self, idx: np.ndarray, rng: np.random.RandomState, z=None) -> None:
        """Place stars far away, anywhere that projects onto (or near) the screen."""
        k = len(idx)
        if k == 0:
            return
        zz = np.ones(k, dtype=np.float32) if z is None else np.asarray(z, dtype=np.float32)
        hw = self._w * 0.5 + 8
        hh = self._h * 0.5 + 4
        self._sx[idx] = rng.uniform(-hw, hw, k) * zz / self._f
        self._sy[idx] = rng.uniform(-hh, hh, k) * zz / self._f
        self._sz[idx] = zz

    # ------------------------------------------------------------ simulation

    def _jump_env(self) -> float:
        """0 at cruise, 1 at full warp: quick ramp up, short hold, fall back."""
        if self._jump_t < 0:
            return 0.0
        p = self._jump_t / self._JUMP_LEN
        if p < 0.35:
            return (p / 0.35) ** 2
        if p < 0.6:
            return 1.0
        return max(0.0, 1.0 - (p - 0.6) / 0.4) ** 0.7

    def _step(self, dt: float) -> None:
        self._time += dt
        if self._jump_t >= 0:
            self._jump_t += dt
            if self._jump_t >= self._JUMP_LEN:
                self._jump_t = -1.0
        env = self._jump_env()
        self._speed = self._CRUISE + (self._WARP - self._CRUISE) * env
        # Flash as the jump peaks, fading quickly
        if self._jump_t >= 0 and not self._flashed and self._jump_t / self._JUMP_LEN >= 0.35:
            self._flash = 1.0
            self._flashed = True
        self._flash = max(0.0, self._flash - dt * 6.0)

        self._sz -= self._speed * dt
        px, py = self._project(self._sz)
        gone = (
            (self._sz < self._Z_MIN)
            | (px < -40)
            | (px > self._w + 40)
            | (py < -20)
            | (py > self._h + 20)
        )
        self._respawn(np.nonzero(gone)[0], self._rng)

        self._next_jump -= dt
        if self._next_jump <= 0:
            self._next_jump = self._rng.uniform(self._JUMP_MIN, self._JUMP_MAX)
            self._jump_t = 0.0
            self._flashed = False

        if self._comet is not None:
            c = self._comet
            c[0] += c[2] * dt
            c[1] += c[3] * dt
            if c[0] < -80 or c[0] > self._w + 80:
                self._comet = None
        self._next_comet -= dt
        if self._next_comet <= 0 and self._comet is None:
            self._next_comet = self._rng.uniform(15.0, 30.0)
            d = 1.0 if self._rng.random_sample() < 0.5 else -1.0
            self._comet = [
                -60.0 if d > 0 else self._w + 60.0,
                float(self._rng.uniform(0.2, 0.8) * self._h),
                d * float(self._rng.uniform(90, 150)),
                float(self._rng.uniform(-4, 4)),
            ]

    def _vanish(self) -> tuple[float, float]:
        return (
            self._w * (0.5 + 0.18 * math.sin(self._time * 0.043)),
            self._h * (0.5 + 0.15 * math.sin(self._time * 0.071 + 1.0)),
        )

    def _project(self, z: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        cx, cy = self._vanish()
        inv = self._f / np.maximum(z, 1e-3)
        return cx + self._sx * inv, cy + self._sy * inv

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
        h, w = self._h, self._w
        bg = np.empty((3, h, w), dtype=np.float32)
        n1, n2 = self._neb
        c1 = sec * 0.16 + dim * 0.1
        c2 = pri * 0.12 + acc * 0.04
        for c in range(3):
            bg[c] = dim[c] * 0.35 + n1 * c1[c] + n2 * c2[c]
        self._bg = bg
        # Star colours: mostly white-ish, a few tinted
        self._cols = np.stack(
            [hi, hi * 0.6 + acc * 0.4, hi * 0.5 + pri * 0.5, hi * 0.5 + sec * 0.5]
        )
        self._flash_col = hi * 0.3
        self._comet_col = hi * 0.7 + acc * 0.3
        self._comet_head = glow_kernel(5, self._comet_col, 1.6)
        self._tail_col = acc * 0.5 + sec * 0.3 + hi * 0.2

    # ------------------------------------------------------------------ draw

    def _draw_stars(self, out: np.ndarray) -> None:
        h, w = self._h, self._w
        z = self._sz
        x1, y1 = self._project(z)
        # Streak back to where the star was a moment ago (longer at speed)
        env = self._jump_env()
        lag = 1.0 / 30.0 * (1.0 + 5.0 * env)
        x0, y0 = self._project(z + self._speed * lag)
        length = np.hypot(x1 - x0, y1 - y0)
        k = int(min(self._MAX_TAIL, max(2, math.ceil(float(length.max(initial=1.0))))))
        f = np.linspace(0.0, 1.0, k, dtype=np.float32)[:, None]  # 0 = head
        px = x1[None, :] + (x0 - x1)[None, :] * f
        py = y1[None, :] + (y0 - y1)[None, :] * f

        near = np.clip(1.15 - z, 0.0, 1.0) ** 1.6
        tw = 0.75 + 0.25 * np.sin(self._time * 3.1 + self._tw)
        b = self._mag * (0.12 + 0.88 * near) * tw * 255.0 * (1.0 + 2.5 * env)
        # Spread energy along the streak so fast stars don't turn into bars of white
        thin = np.maximum(1.0, length * (0.35 - 0.3 * env))
        wgt = (1.0 - f * 0.85) * (b / thin)[None, :]

        xi = px.astype(np.int32).ravel()
        yi = py.astype(np.int32).ravel()
        wv = wgt.ravel()
        kind = np.broadcast_to(self._kind[None, :], px.shape).ravel()

        # Close stars swell to a soft 2x2: extra points beside the head
        big = np.nonzero(z < 0.18)[0]
        if len(big):
            bx = x1[big].astype(np.int32)
            by = y1[big].astype(np.int32)
            bb = b[big] * 0.35
            xi = np.concatenate([xi, bx + 1, bx, bx + 1])
            yi = np.concatenate([yi, by, by + 1, by + 1])
            wv = np.concatenate([wv, bb, bb, bb])
            kind = np.concatenate([kind, self._kind[big], self._kind[big], self._kind[big]])

        m = (xi >= 0) & (xi < w) & (yi >= 0) & (yi < h)
        flat = (yi * w + xi)[m]
        wm = wv[m]
        cols = self._cols[kind[m]] / 255.0  # (n, 3)
        for c in range(3):  # one weighted splat per channel
            out[c] += np.bincount(flat, weights=wm * cols[:, c], minlength=h * w).reshape(h, w)

    def _draw_comet(self, out: np.ndarray) -> None:
        if self._comet is None:
            return
        h, w = self._h, self._w
        x, y, vx, vy = self._comet
        n = 72
        f = np.linspace(0.0, 1.0, n, dtype=np.float32)
        spread = np.sin(f * 17.0 + self._time * 6.0) * f * 2.0
        tx = (x - np.sign(vx) * f * 70.0).astype(np.int32)
        ty = (y - vy * f * 0.5 + spread).astype(np.int32)
        m = (tx >= 0) & (tx < w) & (ty >= 0) & (ty < h)
        a = (1.0 - f[m]) ** 1.5 * 0.55
        for c in range(3):
            np.add.at(out[c], (ty[m], tx[m]), a * self._tail_col[c])
        k = self._comet_head
        r = k.shape[0] // 2
        cx, cy = int(x), int(y)
        x0, y0 = cx - r, cy - r
        fx0, fy0 = max(0, x0), max(0, y0)
        fx1, fy1 = min(w, x0 + 2 * r + 1), min(h, y0 + 2 * r + 1)
        if fx1 > fx0 and fy1 > fy0:
            for c in range(3):
                out[c, fy0:fy1, fx0:fx1] += k[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0, c]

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

        out = self._bg.copy()
        self._draw_comet(out)
        self._draw_stars(out)
        if self._flash > 0:
            for c in range(3):
                out[c] += self._flash_col[c] * self._flash
        np.clip(out, 0, 255, out=out)
        return np.ascontiguousarray(out.astype(np.uint8).transpose(1, 2, 0))


starfield = _StarfieldEffect()
