from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect

# Glider gun (a public-domain Life pattern), run-length encoded
_GUN_RLE = (
    "24bo$22bobo$12b2o6b2o12b2o$11bo3bo4b2o12b2o$2o8bo5bo3b2o"
    "$2o8bo3bob2o4bobo$10bo5bo7bo$11bo3bo$12b2o!"
)
_N_SPECIES = 4


def _parse_rle(rle: str) -> np.ndarray:
    rows: list[list[int]] = [[]]
    num = ""
    for ch in rle:
        if ch.isdigit():
            num += ch
            continue
        n = int(num) if num else 1
        num = ""
        if ch == "b":
            rows[-1] += [0] * n
        elif ch == "o":
            rows[-1] += [1] * n
        elif ch == "$":
            rows += [[] for _ in range(n)]
        elif ch == "!":
            break
    wd = max(len(r) for r in rows)
    return np.array([r + [0] * (wd - len(r)) for r in rows], dtype=bool)


_GUN = _parse_rle(_GUN_RLE)


class _LifeEffect(Effect):
    """Four rival colonies living by the rules of Life, under glass.

    Cells glow as soft round dots, fading in as they're born and leaving
    embers as they die. Each colony has its own colour: a newborn cell
    takes the colour of most of its three parents, so colonies grow, clash
    and take ground from each other. Every so often a spore splashes a
    fresh patch of life into a quiet stretch with a ripple of light, and
    now and then a glider gun is planted at one end and fires a stream of
    gliders down the panel. When the dish settles into still life, a bright
    plough line sweeps across and sows it afresh.
    """

    name = "life"
    default_palette = "neon"
    tags = ("abstract", "calm", "geometric", "retro")
    capture_at = 45.0

    _CELL = 3
    _GEN = 0.2  # seconds per generation
    _SOW = 0.16  # soup density when sowing

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ init

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._s = h / 64.0
        self._c = c = max(1, int(round(self._CELL * self._s)))
        self._gw = gw = max(1, w // c)
        self._gh = gh = max(1, h // c)
        self._rng = np.random.RandomState(7)
        self._sp = np.full((gh, gw), -1, dtype=np.int8)  # species, -1 dead
        self._prev = self._sp.copy()
        self._ember = np.zeros((gh, gw), dtype=np.float32)
        self._ember_sp = np.zeros((gh, gw), dtype=np.int8)
        self._age = np.zeros((gh, gw), dtype=np.float32)
        self._sow(0, gw)
        self._phase = 0.0
        self._time = 0.0
        self._gens = 0
        self._next_spore = 8.0
        self._next_gun = 20.0
        self._plough: float | None = None
        self._plough_dir = 1
        self._next_plough = 150.0
        self._still = 0
        self._last_pop = -1
        self._ripples: list[list[float]] = []  # [x, y, age, species]
        # Round dot shape for one cell
        o = (np.arange(c) - (c - 1) / 2) / max(1.0, c / 2)
        d = np.sqrt(o[:, None] ** 2 + o[None, :] ** 2)
        dot = np.clip(1.25 - d * 0.75, 0.25, 1.0) if c > 1 else np.ones((1, 1))
        self._dot = np.tile(dot.astype(np.float32), (gh, gw))[..., None]
        self._last_t = None
        self._bg_key = None

    def _sow(
        self,
        c0: int,
        c1: int,
        rows: slice | None = None,
        species: int | None = None,
        p: float | None = None,
    ) -> None:
        rng = self._rng
        gh = self._gh
        rows = rows or slice(0, gh)
        n_r = len(range(*rows.indices(gh)))
        width = c1 - c0
        if width <= 0 or n_r <= 0:
            return
        on = rng.random_sample((n_r, width)) < (self._SOW if p is None else p)
        if species is None:
            # Patches of colour, so colonies start out as territories
            band = np.arange(c0, c1) // max(4, self._gw // 10)
            pal = (band + rng.randint(0, _N_SPECIES)) % _N_SPECIES
            sp = np.broadcast_to(pal, (n_r, width))
        else:
            sp = np.full((n_r, width), species)
        self._sp[rows, c0:c1] = np.where(on, sp, -1)

    # ------------------------------------------------------------ simulation

    def _generation(self) -> None:
        sp = self._sp
        alive = sp >= 0
        onehot = np.stack([sp == k for k in range(_N_SPECIES)]).astype(np.uint8)
        a = onehot + np.roll(onehot, 1, 2) + np.roll(onehot, -1, 2)
        a = a + np.roll(a, 1, 1) + np.roll(a, -1, 1)
        ns = a - onehot  # per-species neighbour counts
        n = ns.sum(axis=0)
        born = ~alive & (n == 3)
        survive = alive & ((n == 2) | (n == 3))
        # Newborns take the majority colour of their three parents, or the
        # missing fourth colour when all three differ
        mx = ns.max(axis=0)
        child = np.where(mx >= 2, ns.argmax(axis=0), ns.argmin(axis=0)).astype(np.int8)
        new = np.where(survive, sp, np.where(born, child, -1)).astype(np.int8)
        died = alive & (new < 0)
        self._ember = np.where(died, 1.0, self._ember * 0.8).astype(np.float32)
        self._ember_sp = np.where(died, sp, self._ember_sp)
        self._age = np.where(new >= 0, np.where(born, 0.0, self._age + 1), 0.0).astype(np.float32)
        self._prev = sp
        self._sp = new
        self._gens += 1
        pop = int((new >= 0).sum())
        changed = int((new != sp).sum())
        self._still = self._still + 1 if changed < max(6, pop // 40) else 0
        self._last_pop = pop

    def _step(self, dt: float) -> None:
        self._time += dt
        rng = self._rng
        gh, gw = self._gh, self._gw
        self._phase += dt / self._GEN
        while self._phase >= 1.0:
            self._phase -= 1.0
            self._generation()
            if self._plough is not None:
                self._plough_step()

        for r in self._ripples:
            r[2] += dt
        self._ripples = [r for r in self._ripples if r[2] < 1.0]

        # A spore splashes new life into the quietest stretch
        self._next_spore -= dt
        if self._next_spore <= 0 and self._plough is None:
            self._next_spore = rng.uniform(10.0, 20.0)
            win = max(4, min(gw, 30))
            occ = (self._sp >= 0).sum(axis=0).astype(np.float32)
            cs = np.convolve(occ, np.ones(win), mode="same") if gw >= win else occ
            cx = int(np.argmin(cs + rng.random_sample(gw) * 2))
            cy = int(rng.randint(0, gh))
            rad = max(2, int(round(min(gh, 24) * 0.3)))
            k = int(rng.randint(0, _N_SPECIES))
            yy, xx = np.ogrid[0:gh, 0:gw]
            disc = ((yy - cy) ** 2 + ((xx - cx) * 0.6) ** 2) <= rad * rad
            disc &= rng.random_sample((gh, gw)) < 0.42
            self._sp = np.where(disc, k, self._sp).astype(np.int8)
            self._age = np.where(disc, 0.0, self._age).astype(np.float32)
            self._ripples.append([(cx + 0.5) * self._c, (cy + 0.5) * self._c, 0.0, float(k)])

        # A glider gun is planted at one end, aimed down the panel
        self._next_gun -= dt
        gun_h, gun_w = _GUN.shape
        if self._next_gun <= 0 and self._plough is None:
            self._next_gun = rng.uniform(35.0, 60.0)
            if gh >= gun_h + 2 and gw >= gun_w + 10:
                pat = _GUN if rng.random_sample() < 0.5 else _GUN[:, ::-1]
                left = pat is _GUN
                if rng.random_sample() < 0.5:
                    pat = pat[::-1]
                y0 = int(rng.randint(0, gh - gun_h + 1))
                x0 = 2 if left else gw - gun_w - 2
                k = int(rng.randint(0, _N_SPECIES))
                region = self._sp[y0 : y0 + gun_h, x0 - 1 : x0 + gun_w + 1]
                region[:] = -1
                self._sp[y0 : y0 + gun_h, x0 : x0 + gun_w] = np.where(pat, k, -1)
                self._ripples.append(
                    [(x0 + gun_w / 2) * self._c, (y0 + gun_h / 2) * self._c, 0.0, float(k)]
                )

        # Settled into still life (or nearly empty): plough and re-sow
        self._next_plough -= dt
        if self._plough is None and (
            self._still > 40 or self._last_pop < gw * gh * 0.012 or self._next_plough <= 0
        ):
            self._next_plough = rng.uniform(150.0, 240.0)
            self._plough = 0.0
            self._still = 0
            self._plough_dir = 1 if rng.random_sample() < 0.5 else -1

    def _plough_step(self) -> None:
        if self._plough is None:
            return
        gw = self._gw
        step = max(2, gw // 90)
        a = int(self._plough)
        b = min(gw, a + step)
        if self._plough_dir > 0:
            c0, c1 = a, b
        else:
            c0, c1 = gw - b, gw - a
        dead = self._sp[:, c0:c1] >= 0
        self._ember[:, c0:c1] = np.where(dead, 1.0, self._ember[:, c0:c1])
        self._ember_sp[:, c0:c1] = np.where(dead, self._sp[:, c0:c1], self._ember_sp[:, c0:c1])
        self._sow(c0, c1)
        self._plough = float(b)
        if b >= gw:
            self._plough = None

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w, c = self._h, self._w, self._c
        dim = np.array(palette.dim, dtype=np.float32)
        roles = [
            np.array(x, dtype=np.float32)
            for x in (palette.primary, palette.secondary, palette.accent, palette.highlight)
        ]
        cols = []
        for i, col in enumerate(roles):
            m = max(float(col.max()), 1.0)
            cols.append(np.clip(col * (230.0 / m) * (1.0, 0.85, 0.95, 0.7)[i] + 15, 0, 255))
        self._cols = np.stack(cols + [np.zeros(3, np.float32)]).astype(
            np.float32
        )  # index -1 -> black
        # Glass dish: dark, with a faint lattice at cell corners and a soft sheen
        Y = np.arange(h, dtype=np.float32)[:, None]
        X = np.arange(w, dtype=np.float32)[None, :]
        base = dim * 0.22 + 4
        bg = np.broadcast_to(base, (h, w, 3)).astype(np.float32).copy()
        if c >= 3:
            lat = ((X % c == 0) & (Y % c == 0)).astype(np.float32)
            bg += lat[..., None] * (dim * 0.25 + 7)
        sheen = np.exp(-(((Y - h * 0.2) / (h * 0.35)) ** 2)) * (
            0.5 + 0.5 * np.sin(X / w * math.pi * 3) ** 2
        )
        bg += sheen[..., None] * (roles[1] * 0.04 + 3)
        self._bg = bg
        self._plough_col = roles[3] * 0.5 + 120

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

        c, gh, gw = self._c, self._gh, self._gw
        ph = min(1.0, self._phase * 2.5)
        sp, prev = self._sp, self._prev
        alive = sp >= 0
        # Fade newborns in, the freshly dead out, and the young a touch brighter
        inten = np.where(alive, np.where(prev >= 0, 1.0, 0.25 + 0.75 * ph), 0.0)
        inten = inten + alive * np.clip(1.0 - self._age / 3.0, 0, 1) * 0.35
        gone = (~alive) & (prev >= 0)
        inten = np.where(gone, (1.0 - ph) * 0.8, inten).astype(np.float32)
        show = np.where(alive, sp, np.where(gone, prev, -1))
        cell = np.take(self._cols, show, axis=0, mode="wrap") * inten[..., None]
        # Embers of the dead, in their colony's colour
        ember = self._ember * (1.0 - 0.2 * self._phase)
        cell += np.take(self._cols, self._ember_sp, axis=0) * (ember * 0.18 * (show < 0))[..., None]
        # A soft halo from neighbouring cells
        halo = (
            cell
            + np.roll(cell, 1, 0)
            + np.roll(cell, -1, 0)
            + np.roll(cell, 1, 1)
            + np.roll(cell, -1, 1)
        )

        big = np.repeat(np.repeat(cell, c, 0), c, 1) * self._dot
        big += np.repeat(np.repeat(halo, c, 0), c, 1) * 0.06
        frame = self._bg.copy()
        frame[: gh * c, : gw * c] += big
        self._draw_plough(frame)
        self._draw_ripples(frame)
        np.clip(frame, 0, 255, out=frame)
        return frame.astype(np.uint8)

    def _draw_plough(self, frame: np.ndarray) -> None:
        if self._plough is None:
            return
        w, c = self._w, self._c
        x = (self._plough + self._phase * max(2, self._gw // 90)) * c
        if self._plough_dir < 0:
            x = w - x
        for k, f in ((0, 1.0), (1, 0.5), (2, 0.25), (-1, 0.5), (-2, 0.25)):
            xi = int(x) + k
            if 0 <= xi < w:
                frame[:, xi] += self._plough_col * f

    def _draw_ripples(self, frame: np.ndarray) -> None:
        h, w, s = self._h, self._w, self._s
        for x, y, age, k in self._ripples:
            rad = 4 * s + age * 36 * s
            n = max(16, int(rad * 5))
            a = np.linspace(0, math.tau, n, endpoint=False)
            xi = (x + np.cos(a) * rad * 1.6).astype(np.int32)
            yi = (y + np.sin(a) * rad).astype(np.int32)
            m = (xi >= 0) & (xi < w) & (yi >= 0) & (yi < h)
            np.add.at(frame, (yi[m], xi[m]), self._cols[int(k)] * (1.0 - age) * 0.6)


life = _LifeEffect()
