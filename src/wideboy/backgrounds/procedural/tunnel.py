from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

_TEX = 256  # texture size (angle x depth); power of two for & masking
_MASK = _TEX - 1
_NS = 24  # fog / distance shade steps
_ASPECT = 6.0  # horizontal squash: an elliptical tunnel that fills the wide panel
_K = 5000.0  # depth = _K / r
_AROUND = 16  # panels round the tunnel
_DEEP = 16  # panels per texture repeat in depth

# Texture classes
_BASE_A, _BASE_B, _SEAM, _CROSS, _LIGHT, _STRIPE = range(6)
_NC = 6
_RING_DEPTHS = 1024  # rings are drawn by true depth, not texture row
_RING_SPAWN = 330  # depth a ring appears at (just inside the fog)
_MIP_GRAD = 5  # depth change per pixel above which depth seams alias: drop them


class _TunnelEffect(Effect):
    """Demoscene tunnel: flying down a panelled tube of light.

    The classic lookup-table tunnel, squashed into an ellipse so its walls
    fill the wide panel. Glowing seams and lit panels rush past, the tube
    slowly twists and the vanishing point wanders as if the tunnel bends.
    Bright light rings appear in the distance and sweep past the camera.
    Every so often the ship surges: the walls blur by at several times the
    speed, the twist reverses and (with flashes on) the fog lights up.
    """

    name = "tunnel"
    default_palette = "neon"
    tags = ("abstract", "energetic", "retro")

    _SPEED = 260.0  # depth units per second
    _SURGE_MIN = 8.0
    _SURGE_MAX = 12.0
    _SURGE_LEN = 2.4
    _RING_MIN = 0.8
    _RING_MAX = 2.2
    _MAX_RINGS = 6

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._lut_key: tuple | None = None

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        # Oversized tables: the vanishing point wanders by sliding a window
        self._mx, self._my = int(w * 0.28), int(h * 0.35)
        tw, th = w + 2 * self._mx, h + 2 * self._my
        dx = (np.arange(tw, dtype=np.float64) - tw / 2.0 + 0.5) / _ASPECT
        dy = np.arange(th, dtype=np.float64) - th / 2.0 + 0.5
        r = np.sqrt(dx[None, :] ** 2 + dy[:, None] ** 2)
        r = np.maximum(r, 0.5)
        ang = np.arctan2(dy[:, None], dx[None, :]) / math.tau * _TEX
        self._ang = (np.floor(ang).astype(np.int32)) & _MASK
        self._dep = np.minimum(_K / r, 1e6).astype(np.int32)
        self._dep_c = np.minimum(self._dep, _RING_DEPTHS - 1)  # for the ring lookup
        # Far walls change depth faster than the seams can be drawn: use the
        # texture without crosswise seams there (a two-level mipmap, baked)
        grad = np.zeros_like(self._dep)
        grad[:-1] += np.abs(np.diff(self._dep, axis=0))
        grad[:, :-1] += np.abs(np.diff(self._dep, axis=1))
        self._mip = np.where(grad > _MIP_GRAD, _TEX * _TEX, 0).astype(np.int32)
        fog = np.clip((r - 6.0) / 34.0, 0.0, 1.0)
        self._shade = np.minimum(fog * _NS, _NS - 1).astype(np.int32)
        self._tex = self._build_tex()

        self._rng = np.random.RandomState(1982)
        self._time = 0.0
        self._scroll = 0.0
        self._rot = 0.0
        self._twist = 0.0
        self._twist_dir = 1.0
        self._surge_t = -1.0
        self._next_surge = 6.0
        self._next_ring = 1.0
        self._rings: list[float] = []  # texture-space depth of each ring (absolute)
        self._flash = 0.0
        self._lut_key = None

    def _build_tex(self) -> np.ndarray:
        u = np.arange(_TEX)[None, :]  # angle
        v = np.arange(_TEX)[:, None]  # depth
        pu, pv = _TEX // _AROUND, _TEX // _DEEP
        cu, cv = u % pu, v % pv
        iu, iv = u // pu, v // pv
        tex = np.where((iu + iv) % 2 == 0, _BASE_A, _BASE_B).astype(np.uint8)
        # A thin lengthwise stripe down the middle of every other panel
        stripe = (cu == pu // 2) & (iu % 4 == 1)
        tex[np.broadcast_to(stripe, tex.shape)] = _STRIPE
        seam_u = np.broadcast_to(cu <= 1, tex.shape)
        seam_v = np.broadcast_to(cv <= 1, tex.shape)
        far = tex.copy()
        far[seam_u] = _SEAM
        tex[seam_u | seam_v] = _SEAM
        tex[seam_u & seam_v] = _CROSS
        # Running lights in a few panels
        light = (
            (np.abs(cu - pu // 2) <= 1) & (np.abs(cv - pv // 2) <= 2) & ((iu * 7 + iv * 3) % 5 == 0)
        )
        tex[light] = _LIGHT
        return np.concatenate([tex.reshape(-1), far.reshape(-1)])

    def _build_lut(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._lut_key:
            return
        self._lut_key = key
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)
        cls = np.stack(
            [
                dim * 0.7 + pri * 0.12,  # _BASE_A
                dim * 0.7 + sec * 0.12,  # _BASE_B
                pri * 0.9,  # _SEAM
                hi,  # _CROSS
                acc,  # _LIGHT
                sec * 0.6,  # _STRIPE
            ]
        )
        ring = cls * 0.2 + (hi * 0.5 + acc * 0.5) * 0.95  # inside a light ring
        both = np.stack([cls, ring])  # (2, NC, 3)
        s = np.linspace(0.0, 1.0, _NS)[:, None]
        fog = s**1.6
        haze = dim * 0.25 * (1.0 - s)  # faint glow down the throat
        lut = both[:, :, None, :] * fog[None, None] + haze[None, None]
        # Index layout (ring * _NC + class) * _NS + shade
        self._lut = np.clip(lut.reshape(-1, 3), 0, 255).astype(np.uint8)

    # ------------------------------------------------------------- simulation

    def _surge_env(self) -> float:
        if self._surge_t < 0:
            return 0.0
        return math.sin(math.pi * min(1.0, self._surge_t / self._SURGE_LEN)) ** 2

    def _step(self, dt: float) -> None:
        self._time += dt
        env = self._surge_env()
        speed = self._SPEED * (1.0 + 3.5 * env)
        self._scroll += speed * dt
        self._rot += (9.0 + 30.0 * env * self._twist_dir) * dt
        target = self._twist_dir * (0.6 + 0.4 * math.sin(self._time * 0.11))
        self._twist += (target - self._twist) * min(1.0, dt * 0.6)
        if self._scroll > 1e6:  # keep floats precise; rings are relative
            self._rings = [r - 1e6 for r in self._rings]
            self._scroll -= 1e6

        if self._surge_t >= 0:
            self._surge_t += dt
            if self._surge_t >= self._SURGE_LEN:
                self._surge_t = -1.0
        self._next_surge -= dt
        if self._next_surge <= 0:
            self._next_surge = self._rng.uniform(self._SURGE_MIN, self._SURGE_MAX)
            self._surge_t = 0.0
            self._twist_dir = -self._twist_dir
            self._flash = 1.0
        self._flash *= math.exp(-dt * 3.0)

        # Rings spawn far away (deep in the texture) and pass behind the camera
        self._next_ring -= dt
        if self._next_ring <= 0 and len(self._rings) < self._MAX_RINGS:
            self._next_ring = self._rng.uniform(self._RING_MIN, self._RING_MAX)
            self._rings.append(self._scroll + _RING_SPAWN)
        self._rings = [r for r in self._rings if r > self._scroll + 6]

    # ----------------------------------------------------------------- render

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        for dt in self._steps(t):
            self._step(dt)
        self._build_lut(palette)

        tm = self._time
        ox = self._mx + int(self._mx * 0.9 * math.sin(tm * 0.13))
        oy = self._my + int(self._my * 0.85 * math.sin(tm * 0.29 + 1.3))
        dep = self._dep[oy : oy + h, ox : ox + w]
        ang = self._ang[oy : oy + h, ox : ox + w]
        shade = self._shade[oy : oy + h, ox : ox + w]

        sc = int(self._scroll)
        d = (dep + sc) & _MASK
        tw = int(self._twist * 256)
        a = (ang + int(self._rot) + ((dep * tw) >> 8)) & _MASK
        cls = np.take(self._tex, self._mip[oy : oy + h, ox : ox + w] + d * _TEX + a)

        # Light rings, by true depth from the camera (so they don't repeat)
        rows = np.zeros(_RING_DEPTHS, dtype=np.int32)
        for r in self._rings:
            rd = int(r) - sc
            rows[max(0, rd - 6) : max(0, min(_RING_DEPTHS, rd + 6))] = _NC * _NS
        idx = np.take(rows, self._dep_c[oy : oy + h, ox : ox + w]) + cls * _NS
        if self.flash_enabled and self._flash > 0.05:
            idx += np.minimum(shade + int(self._flash * _NS * 0.5), _NS - 1)
        else:
            idx += shade
        return np.take(self._lut, idx, axis=0)


tunnel = _TunnelEffect()
