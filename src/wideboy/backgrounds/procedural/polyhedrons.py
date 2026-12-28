from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import box_blur

_PHI = (1.0 + math.sqrt(5.0)) / 2.0

# Slot states
_WAIT, _FORM, _HOLD = 0, 1, 2


def _normalize(verts: np.ndarray) -> np.ndarray:
    return verts / np.linalg.norm(verts, axis=1, keepdims=True)


def _edges_by_min_distance(verts: np.ndarray, tol: float = 0.02) -> np.ndarray:
    d = np.linalg.norm(verts[:, None, :] - verts[None, :, :], axis=2)
    edge_len = d[d > 1e-6].min()
    n = len(verts)
    pairs = [
        (i, j)
        for i in range(n)
        for j in range(i + 1, n)
        if abs(d[i, j] - edge_len) <= tol * edge_len
    ]
    return np.array(pairs, dtype=np.int32)


def _solid(points) -> tuple[np.ndarray, np.ndarray]:
    v = _normalize(np.array(points, dtype=np.float64))
    return v, _edges_by_min_distance(v)


_TETRA_PTS = [[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1]]


def _stella() -> tuple[np.ndarray, np.ndarray]:
    """Stella octangula: two interlocked tetrahedra."""
    v, e = _solid(_TETRA_PTS)
    return np.vstack([v, -v]), np.vstack([e, e + 4])


def _prism(n: int) -> tuple[np.ndarray, np.ndarray]:
    ang = np.linspace(0, math.tau, n, endpoint=False)
    top = np.stack([np.cos(ang), np.sin(ang), np.full(n, 0.9)], axis=1)
    v = _normalize(np.vstack([top, top * [1, 1, -1]]))
    edges = []
    for k in range(n):
        edges += [(k, (k + 1) % n), (k + n, (k + 1) % n + n), (k, k + n)]
    return v, np.array(edges, dtype=np.int32)


def _dodeca_pts() -> list[list[float]]:
    one: list[float] = [-1.0, 1.0]
    ip = 1.0 / _PHI
    return (
        [[a, b, c] for a in one for b in one for c in one]
        + [[0.0, s * ip, t * _PHI] for s in (-1, 1) for t in (-1, 1)]
        + [[s * ip, t * _PHI, 0] for s in (-1, 1) for t in (-1, 1)]
        + [[s * _PHI, 0, t * ip] for s in (-1, 1) for t in (-1, 1)]
    )


_SHAPES: tuple[tuple[np.ndarray, np.ndarray], ...] = (
    _solid(_TETRA_PTS),
    _solid([[a, b, c] for a in (-1, 1) for b in (-1, 1) for c in (-1, 1)]),
    _solid([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]]),
    _solid(
        [[0, s, t * _PHI] for s in (-1, 1) for t in (-1, 1)]
        + [[s, t * _PHI, 0] for s in (-1, 1) for t in (-1, 1)]
        + [[s * _PHI, 0, t] for s in (-1, 1) for t in (-1, 1)]
    ),
    _solid(_dodeca_pts()),
    _stella(),
    _prism(3),
    _prism(6),
)

_LAYERS = 2  # splat planes: 0 = shape colour (per column), 1 = highlight


def _rotation(rx: float, ry: float, rz: float) -> np.ndarray:
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    mx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    my = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    mz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return mz @ my @ mx


class _PolyhedronsEffect(Effect):
    name = "polyhedrons"
    default_palette = "neon"
    tags = ("geometric", "particle", "dark")

    _SLOT_W = 150  # px of panel width per shape
    _FORM_TIME = 0.9
    _HOLD_RANGE = (8.0, 14.0)
    _WAIT_RANGE = (0.6, 2.0)
    _CHARGE = 0.7  # seconds of spin-up before a shape shatters
    _FOCAL = 3.0  # focal length in units of h
    _MAX_PARTICLES = 900
    _BURST_MAX = 220
    _DRAG = 1.6
    _GRAVITY = 14.0
    _N_STARS = 140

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
        self._time = 0.0

        n = max(1, w // self._SLOT_W)
        self._slots: list[dict] = []
        for i in range(n):
            slot = {"cx": (i + 0.5) * w / n, "shape": -1, "col": i % 3}
            self._spawn(slot, rng)
            # Start mid-hold, staggered, so the panel is full from the first frame.
            slot["state"] = _HOLD
            slot["timer"] = rng.uniform(0.0, slot["hold"] * 0.85)
            self._slots.append(slot)

        self._star_x = rng.randint(0, w, self._N_STARS).astype(np.int32)
        self._star_y = rng.randint(0, h, self._N_STARS).astype(np.int32)
        self._star_ph = rng.uniform(0, math.tau, self._N_STARS).astype(np.float32)
        self._star_sp = rng.uniform(0.6, 2.2, self._N_STARS).astype(np.float32)
        self._star_b = rng.uniform(0.15, 0.6, self._N_STARS).astype(np.float32)

        m = self._MAX_PARTICLES
        self._p_x = np.zeros(m, np.float32)
        self._p_y = np.zeros(m, np.float32)
        self._p_vx = np.zeros(m, np.float32)
        self._p_vy = np.zeros(m, np.float32)
        self._p_life = np.zeros(m, np.float32)
        self._p_max = np.ones(m, np.float32)
        self._p_cursor = 0

        self._xs = np.arange(w, dtype=np.float32)
        self._bg_key = None
        self._col_key: tuple | None = None
        self._col_row = np.zeros((w, 3), np.float32)

    def _spawn(self, slot: dict, rng: np.random.RandomState) -> None:
        h = self._h
        choices = [i for i in range(len(_SHAPES)) if i != slot["shape"]]
        slot["shape"] = int(choices[rng.randint(len(choices))])
        slot["col"] = (slot["col"] + 1) % 3
        slot["rot"] = rng.uniform(0, math.tau, 3)
        slot["vrot"] = rng.uniform(-0.9, 0.9, 3) * [1.0, 1.0, 0.4]
        slot["vrot"][1] += math.copysign(0.35, slot["vrot"][1])  # always visibly turning
        slot["scale"] = rng.uniform(h * 0.30, h * 0.37)
        slot["phase"] = rng.uniform(0, math.tau)
        slot["hold"] = rng.uniform(*self._HOLD_RANGE)
        slot["state"] = _FORM
        slot["timer"] = 0.0
        slot["ring"] = -1.0  # shockwave age, <0 = none

    # ------------------------------------------------------------ simulation

    def _step(self, dt: float) -> None:
        self._time += dt
        for slot in self._slots:
            slot["timer"] += dt
            if slot["ring"] >= 0:
                slot["ring"] += dt
                if slot["ring"] > 0.8:
                    slot["ring"] = -1.0
            state = slot["state"]
            if state == _WAIT:
                if slot["timer"] >= slot["wait"]:
                    self._spawn(slot, self._rng)
                continue
            spin = 1.0 + 3.0 * self._charge(slot)
            slot["rot"] = (slot["rot"] + slot["vrot"] * dt * spin) % math.tau
            if state == _FORM and slot["timer"] >= self._FORM_TIME:
                slot["state"], slot["timer"] = _HOLD, 0.0
            elif state == _HOLD and slot["timer"] >= slot["hold"]:
                self._shatter(slot)
        self._update_particles(dt)

    def _charge(self, slot: dict) -> float:
        if slot["state"] != _HOLD:
            return 0.0
        return min(1.0, max(0.0, (slot["timer"] - slot["hold"] + self._CHARGE) / self._CHARGE))

    def _shatter(self, slot: dict) -> None:
        sx, sy, _, edges = self._project(slot)
        pts_x, pts_y = [], []
        for a, b in edges:
            n = max(2, int(math.hypot(sx[b] - sx[a], sy[b] - sy[a]) / 2.0))
            f = np.linspace(0.0, 1.0, n)
            pts_x.append(sx[a] + (sx[b] - sx[a]) * f)
            pts_y.append(sy[a] + (sy[b] - sy[a]) * f)
        x = np.concatenate(pts_x)
        y = np.concatenate(pts_y)
        if len(x) > self._BURST_MAX:
            keep = self._rng.choice(len(x), self._BURST_MAX, replace=False)
            x, y = x[keep], y[keep]
        cx, cy = self._centre(slot)
        dx, dy = x - cx, y - cy
        d = np.maximum(np.hypot(dx, dy), 1e-3)
        n = len(x)
        sp = self._rng.uniform(18.0, 70.0, n)
        jitter = self._rng.normal(0.0, 10.0, (2, n))
        self._emit(
            x,
            y,
            dx / d * sp + jitter[0],
            dy / d * sp * 0.8 + jitter[1] - 8.0,
            self._rng.uniform(0.6, 1.5, n),
        )
        slot["state"], slot["timer"] = _WAIT, 0.0
        slot["wait"] = self._rng.uniform(*self._WAIT_RANGE)
        slot["ring"] = 0.0
        slot["ring_x"], slot["ring_y"] = cx, cy

    def _emit(self, x, y, vx, vy, life) -> None:
        n = len(life)
        idx = (self._p_cursor + np.arange(n)) % self._MAX_PARTICLES
        self._p_cursor = int((self._p_cursor + n) % self._MAX_PARTICLES)
        self._p_x[idx] = x
        self._p_y[idx] = y
        self._p_vx[idx] = vx
        self._p_vy[idx] = vy
        self._p_life[idx] = life
        self._p_max[idx] = life

    def _update_particles(self, dt: float) -> None:
        alive = self._p_life > 0
        if not alive.any():
            return
        drag = 1.0 - min(1.0, self._DRAG * dt)
        self._p_vx[alive] *= drag
        self._p_vy[alive] = self._p_vy[alive] * drag + self._GRAVITY * dt
        self._p_x[alive] += self._p_vx[alive] * dt
        self._p_y[alive] += self._p_vy[alive] * dt
        self._p_life[alive] -= dt

    # ------------------------------------------------------------- geometry

    def _centre(self, slot: dict) -> tuple[float, float]:
        t, ph = self._time, slot["phase"]
        amp = min(18.0, self._w / max(1, len(self._slots)) * 0.12)
        cx = slot["cx"] + amp * math.sin(t * 0.23 + ph)
        cy = self._h * 0.5 + self._h * 0.05 * math.sin(t * 0.7 + ph * 1.7)
        return cx, cy

    def _project(self, slot: dict):
        verts, edges = _SHAPES[slot["shape"]]
        rot = _rotation(*slot["rot"])
        breathe = 1.0 + 0.05 * math.sin(self._time * 1.3 + slot["phase"])
        p = verts @ rot.T
        scale = slot["scale"] * breathe
        focal = self._FOCAL * self._h
        persp = focal / (focal + p[:, 2] * scale)
        cx, cy = self._centre(slot)
        sx = cx + p[:, 0] * scale * persp
        sy = cy + p[:, 1] * scale * persp
        return sx, sy, p[:, 2], edges

    # -------------------------------------------------------------- drawing

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h = self._h
        dim = np.array(palette.dim, np.float32)
        y = np.linspace(0.0, 1.0, h, dtype=np.float32)
        # Dark vertical gradient (planar, one column per channel): darker at the
        # top, a faint dim haze near the bottom.
        self._bg_col = (dim[:, None] * (0.35 + 0.55 * y**1.5)[None, :])[:, :, None]
        self._cols = np.array([palette.primary, palette.secondary, palette.accent], np.float32)
        self._hl = np.array(palette.highlight, np.float32)
        self._star_col = self._hl * 0.5 + dim * 0.5

    def _column_colours(self) -> np.ndarray:
        """(3, w) shape colour per column, blending softly between slot bands."""
        key = (self._bg_key, tuple(slot["col"] for slot in self._slots))
        if key != self._col_key:
            self._col_key = key
            band = self._w / len(self._slots) * 0.35
            knots = np.array([[s["cx"] - band, s["cx"] + band] for s in self._slots]).ravel()
            vals = np.repeat(self._cols[[s["col"] for s in self._slots]], 2, axis=0)
            self._col_rows = np.stack(
                [np.interp(self._xs, knots, vals[:, c]) for c in range(3)]
            ).astype(np.float32)
        return self._col_rows

    def _splat(self) -> np.ndarray:
        """Splat every edge, glint, ring and spark point with one bincount.

        Returns (2, h, w) float32: plane 0 takes the per-column shape colour,
        plane 1 the highlight colour. Per slot only the projection runs; edge
        sampling is vectorised across all slots to keep numpy call counts low.
        """
        w, h = self._w, self._h
        xs, ys, ws, ls = [], [], [], []

        vsx, vsy, vfront, vfac = [], [], [], []
        eidx, egrow, ewt = [], [], []
        off = 0
        for slot in self._slots:
            if slot["state"] == _WAIT:
                continue
            sx, sy, z, edges = self._project(slot)
            charge = self._charge(slot)
            if slot["state"] == _FORM:
                u = min(1.0, slot["timer"] / self._FORM_TIME)
                grow = 1.0 - (1.0 - u) ** 3  # ease-out edge length
                alpha = min(1.0, u * 2.0)
                vflash = 1.0 - u
            else:
                grow, alpha, vflash = 1.0, 1.0, 0.0
            bright = alpha * (1.0 + 0.8 * charge)
            nv, ne = len(sx), len(edges)
            vsx.append(sx)
            vsy.append(sy)
            vfront.append(0.5 - 0.5 * z)  # 1 = nearest the viewer, 0 = furthest
            vfac.append(np.full(nv, 0.6 * bright + 1.6 * vflash + 0.8 * charge))
            eidx.append(edges + off)
            egrow.append(np.full(ne, grow))
            ewt.append(np.full(ne, 0.75 * bright))
            off += nv

        if vsx:
            sx = np.concatenate(vsx)
            sy = np.concatenate(vsy)
            front = np.concatenate(vfront)
            edges = np.concatenate(eidx)
            grow = np.concatenate(egrow)
            a, b = edges[:, 0], edges[:, 1]
            lens = np.hypot(sx[b] - sx[a], sy[b] - sy[a]) * grow
            n_e = np.clip(np.ceil(lens * 1.4), 2, 120).astype(np.int64)
            e_idx = np.repeat(np.arange(len(edges)), n_e)
            starts = np.cumsum(n_e) - n_e
            f = (np.arange(n_e.sum()) - starts[e_idx]) / (n_e[e_idx] - 1) * grow[e_idx]
            ea, eb = a[e_idx], b[e_idx]
            xs.append(sx[ea] + (sx[eb] - sx[ea]) * f)
            ys.append(sy[ea] + (sy[eb] - sy[ea]) * f)
            depth = front[ea] + (front[eb] - front[ea]) * f
            ws.append((0.3 + 0.7 * depth) * np.concatenate(ewt)[e_idx])
            ls.append(np.zeros(len(f), np.int64))
            # Vertex glints in the highlight colour, strongest on the near side.
            xs.append(sx)
            ys.append(sy)
            ws.append((0.15 + 0.85 * front**2) * np.concatenate(vfac))
            ls.append(np.ones(len(sx), np.int64))

        for slot in self._slots:
            if slot["ring"] < 0:
                continue
            u = slot["ring"] / 0.8
            r = 4.0 + 55.0 * (1.0 - (1.0 - u) ** 2)
            n = int(max(16, r * 4))
            ang = np.linspace(0, math.tau, n, endpoint=False)
            xs.append(slot["ring_x"] + np.cos(ang) * r)
            ys.append(slot["ring_y"] + np.sin(ang) * r * 0.75)
            ws.append(np.full(n, 0.7 * (1.0 - u) ** 1.5))
            ls.append(np.ones(n, np.int64))

        alive = np.flatnonzero(self._p_life > 0)
        if len(alive):
            life = self._p_life[alive] / self._p_max[alive]  # 1 = fresh
            px, py = self._p_x[alive], self._p_y[alive]
            # Coloured body fades out; a white-hot core only while fresh.
            xs += [px, px]
            ys += [py, py]
            ws += [0.9 * life, 0.8 * life**3]
            ls += [np.zeros(len(alive), np.int64), np.ones(len(alive), np.int64)]

        plane = (h + 2) * (w + 2)
        if not xs:
            return np.zeros((_LAYERS, h, w), np.float32)
        x = np.concatenate(xs)
        y = np.concatenate(ys)
        wt = np.concatenate(ws)
        layer = np.concatenate(ls) * plane
        # Bilinear splat into a buffer with a 1px border: off-screen points land
        # on the border (clipped) and are sliced away, so no masking is needed.
        x0 = np.clip(np.floor(x), -1, w).astype(np.int64) + 1
        y0 = np.clip(np.floor(y), -1, h).astype(np.int64) + 1
        fx = np.clip(x + 1 - x0, 0, 1)
        fy = np.clip(y + 1 - y0, 0, 1)
        x1 = np.minimum(x0 + 1, w + 1)
        y1 = np.minimum(y0 + 1, h + 1)
        row0 = layer + y0 * (w + 2)
        row1 = layer + y1 * (w + 2)
        idx = np.concatenate([row0 + x0, row0 + x1, row1 + x0, row1 + x1])
        wts = np.concatenate(
            [wt * (1 - fx) * (1 - fy), wt * fx * (1 - fy), wt * (1 - fx) * fy, wt * fx * fy]
        )
        acc = np.bincount(idx, wts, minlength=_LAYERS * plane)
        acc = acc.reshape(_LAYERS, h + 2, w + 2)[:, 1:-1, 1:-1]
        return acc.astype(np.float32)

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        if self._last_t is None or t < self._last_t:
            dt = 1.0 / 30.0  # first frame or effect restarted
        else:
            dt = min(0.1, t - self._last_t)
        self._last_t = t
        if dt > 0:
            self._step(dt)
        self._build_bg(palette)

        # Intensity planes plus a half-res glow. Composited planar (3, h, w):
        # interleaved RGB with a size-3 innermost axis is slow on the Pi.
        acc = self._splat()
        np.minimum(acc, 1.0, out=acc)  # cheap saturation for overlapping lines
        if h % 2 == 0 and w % 2 == 0:
            half = (
                acc[:, 0::2, 0::2] + acc[:, 1::2, 0::2] + acc[:, 0::2, 1::2] + acc[:, 1::2, 1::2]
            ) * (0.25 * 0.9)
            for i in range(_LAYERS):
                g = box_blur(box_blur(half[i], 1), 1)
                acc[i].reshape(h // 2, 2, w // 2, 2)[...] += g[:, None, :, None]
        else:
            for i in range(_LAYERS):
                acc[i] += box_blur(box_blur(acc[i], 2), 2) * 0.9

        # Local flash behind each shattering shape (a soft vertical band).
        flash = None
        for slot in self._slots:
            if 0 <= slot["ring"] < 0.35:
                k = (1.0 - slot["ring"] / 0.35) ** 2 * 0.22
                band = np.exp(-np.minimum(((self._xs - slot["ring_x"]) / 45.0) ** 2, 30.0)) * k
                flash = band if flash is None else flash + band

        cols = self._column_colours()
        out = np.empty((3, h, w), np.float32)
        tmp = np.empty((h, w), np.float32)
        for c in range(3):
            np.multiply(acc[0], cols[c], out=out[c])
            np.multiply(acc[1], self._hl[c], out=tmp)
            out[c] += tmp
            out[c] += self._bg_col[c]
            if flash is not None:
                out[c] += flash * self._hl[c]

        # Twinkling stars behind the shapes (additive, so order doesn't matter).
        tw = self._star_b * (0.5 + 0.5 * np.sin(self._time * self._star_sp + self._star_ph))
        out[:, self._star_y, self._star_x] += self._star_col[:, None] * tw[None, :]

        np.clip(out, 0, 255, out=out)
        return np.ascontiguousarray(out.astype(np.uint8).transpose(1, 2, 0))


polyhedrons = _PolyhedronsEffect()
