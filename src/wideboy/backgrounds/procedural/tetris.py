from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import add_kernel, glow_kernel, palette_array, sample_palette

# The seven four-block shapes, as (row, col) cells
_SHAPES = (
    ((1, 0), (1, 1), (1, 2), (1, 3)),
    ((0, 0), (0, 1), (1, 0), (1, 1)),
    ((0, 1), (1, 0), (1, 1), (1, 2)),
    ((0, 1), (0, 2), (1, 0), (1, 1)),
    ((0, 0), (0, 1), (1, 1), (1, 2)),
    ((0, 2), (1, 0), (1, 1), (1, 2)),
    ((0, 0), (1, 0), (1, 1), (1, 2)),
)
_SIZE = (4, 2, 3, 3, 3, 3, 3)  # rotation box per shape

# Display codes: 0 empty, 1-7 pieces, then these
_GARBAGE, _GHOST, _FLASH, _DEAD = 8, 9, 10, 11
_N_CODES = 12

_COLS = 30
_LINES_PER_LEVEL = 4


def _rotations(k: int) -> list[np.ndarray]:
    n = _SIZE[k]
    cells = np.array(_SHAPES[k], dtype=np.int32)
    out = []
    for _ in range(4):
        out.append(cells.copy())
        cells = np.stack([cells[:, 1], n - 1 - cells[:, 0]], axis=1)
    return out


_ROTS = [_rotations(k) for k in range(7)]


class _Well:
    def __init__(self, rows: int, rng: np.random.RandomState, idx: int) -> None:
        self.rows = rows
        self.board = np.zeros((rows, _COLS), dtype=np.int8)
        self.idx = idx
        self.bag: list[int] = []
        self._nb_key = b""
        self._nb = np.zeros((rows, _COLS), dtype=np.int32)
        self._top = np.zeros(_COLS, dtype=np.int32)
        # A personality: weights for height, holes, bumpiness, plus a slip rate
        self.w_height = -0.51 * rng.uniform(0.8, 1.2)
        self.w_holes = -0.36 * rng.uniform(0.5, 1.3)
        self.w_bump = -0.18 * rng.uniform(0.6, 1.4)
        self.w_lines = 0.76 * rng.uniform(0.6, 1.4)
        self.slip = rng.uniform(0.04, 0.22)
        self.w_land = -0.9 * rng.uniform(0.8, 1.2)
        self.reset(rng)

    def reset(self, rng: np.random.RandomState) -> None:
        self.board[:] = 0
        self.lines = 0
        self.level = 0
        self.state = "play"  # play / clear / dead
        self.timer = 0.0
        self.flash_rows: np.ndarray = np.zeros(0, dtype=np.int32)
        self.dead_row = 0
        self.pending_garbage = 0
        self.glow = 0.0
        self.glow_code = 1
        self.next = self._draw(rng)
        self.piece: list | None = None  # [kind, rot, row, col]
        self.target = (0, 0)
        self.fall_t = 0.0
        self.move_t = 0.0
        self.hard = False
        self.spawn(rng)

    def _draw(self, rng: np.random.RandomState) -> int:
        if not self.bag:
            self.bag = list(rng.permutation(7))
        return int(self.bag.pop())

    def fits(self, kind: int, rot: int, row: int, col: int) -> bool:
        cells = _ROTS[kind][rot]
        r = cells[:, 0] + row
        c = cells[:, 1] + col
        if (c < 0).any() or (c >= _COLS).any() or (r >= self.rows).any():
            return False
        m = r >= 0
        return not self.board[r[m], c[m]].any()

    def _below(self) -> tuple[np.ndarray, np.ndarray]:
        """Per cell, the next occupied row below it; per column, the top."""
        key = self.board.tobytes()
        if key != self._nb_key:
            self._nb_key = key
            occ = self.board != 0
            nb = np.full((self.rows + 1, _COLS), self.rows, dtype=np.int32)
            for r in range(self.rows - 2, -1, -1):
                nb[r] = np.where(occ[r + 1], r + 1, nb[r + 1])
            self._nb = nb[: self.rows]
            self._top = np.where(occ.any(axis=0), occ.argmax(axis=0), self.rows).astype(np.int32)
        return self._nb, self._top

    def drop_row(self, kind: int, rot: int, row: int, col: int) -> int:
        """How far the piece falls straight down from where it is."""
        nb, top = self._below()
        cells = _ROTS[kind][rot]
        r = cells[:, 0] + row
        c = cells[:, 1] + col
        stop = np.where(r >= 0, nb[np.clip(r, 0, self.rows - 1), c], top[c])
        return row + int((stop - r - 1).min())

    def spawn(self, rng: np.random.RandomState) -> None:
        kind = self.next
        self.next = self._draw(rng)
        col = (_COLS - _SIZE[kind]) // 2
        if not self.fits(kind, 0, -1, col):
            self.die()
            return
        self.piece = [kind, 0, -1, col]
        self.target = self.plan(kind, rng)
        self.hard = rng.random_sample() < 0.35
        self.fall_t = 0.0

    def plan(self, kind: int, rng: np.random.RandomState) -> tuple[int, int]:
        """Score every rotation and column at once; usually take the best."""
        _, top = self._below()
        rows = self.rows
        opts_rot, opts_col, opts_row = [], [], []
        for rot in range(4 if kind != 1 else 1):
            cells = _ROTS[kind][rot]
            cmin, cmax = int(cells[:, 1].min()), int(cells[:, 1].max())
            cols = np.arange(-cmin, _COLS - cmax)
            # Straight drop from above: the cell that meets the stack first decides
            land = (top[cols[:, None] + cells[None, :, 1]] - 1 - cells[None, :, 0]).min(axis=1)
            opts_rot += [rot] * len(cols)
            opts_col += list(cols)
            opts_row += list(land)
        rot_a = np.array(opts_rot)
        col_a = np.array(opts_col)
        row_a = np.array(opts_row)
        k = len(rot_a)
        cells = np.stack([_ROTS[kind][r] for r in rot_a])  # (k, 4, 2)
        R = cells[:, :, 0] + row_a[:, None]
        C = cells[:, :, 1] + col_a[:, None]
        ok = (R >= 0).all(axis=1)
        B = np.broadcast_to(self.board != 0, (k, rows, _COLS)).copy()
        kk = np.repeat(np.arange(k), 4)
        Rc = np.clip(R.ravel(), 0, rows - 1)
        B[kk, Rc, C.ravel()] = True
        full = B.all(axis=2)
        lines = full.sum(axis=1)
        B &= ~full[:, :, None]
        # Cleared rows leave gaps here; count only filled cells, so heights
        # come out a little high for line-clearing moves (fine for a heuristic)
        has = B.any(axis=1)
        topk = np.where(has, B.argmax(axis=1), rows)
        heights = rows - topk - lines[:, None] * has
        holes = (rows - topk - B.sum(axis=1) - lines[:, None] * has).clip(0).sum(axis=1)
        bump = np.abs(np.diff(heights, axis=1)).sum(axis=1)
        score = (
            self.w_height * heights.sum(axis=1)
            + self.w_lines * lines
            + self.w_holes * holes * 2
            + self.w_bump * bump
            # Landing height: prefer dropping low over stacking a tower, which
            # the totals above can't tell apart on a wide floor
            + self.w_land * (rows - R.mean(axis=1))
            # and break the many ties on an open floor at random, not leftmost
            + rng.uniform(0.0, 0.05, k)
        )
        score = np.where(ok, score, -1e6)
        order = np.argsort(-score)
        pick = 0
        if k > 1 and rng.random_sample() < self.slip:
            pick = int(rng.randint(1, min(4, k)))
        j = order[pick]
        return int(rot_a[j]), int(col_a[j])

    def die(self) -> None:
        self.state = "dead"
        self.piece = None
        self.timer = 0.0
        self.dead_row = self.rows

    def gravity(self) -> float:
        return max(0.045, 0.42 * 0.82**self.level)


class _TetrisEffect(Effect):
    """Four wide falling-block wells, side by side, each played by an autopilot.

    Bevelled glass blocks fall into wide wells, each with its own
    player: some tidy and patient, some greedy and careless. Pieces slide
    and turn into place as they fall, with a faint ghost showing where they
    will land, and some get slammed down. Completed rows flash white and
    burst into sparks. Clearing two or more rows at once fires a bolt to
    a neighbouring well, which then has rows of garbage pushed up from
    below. Each well speeds up as it levels up. When one tops out its
    blocks grey over from the bottom and crumble away, and it starts afresh.
    """

    name = "tetris"
    default_palette = "neon"
    tags = ("game", "retro")
    capture_at = 40.0

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ init

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._s = s = h / 64.0
        self._rng = rng = np.random.RandomState(7)
        b = self._b = max(1, int(round(4 * s)))
        self._rows = rows = max(4, h // b)
        stride = max(_COLS * b + 4 * b + 8, int(round(192 * s)))
        self._n = n = max(1, w // stride)
        well_w = _COLS * b
        panel = 4 * b + 4
        group = well_w + 2 + panel
        self._wx = [int(i * w / n + (w / n - group) / 2) + 1 for i in range(n)]
        self._wy = h - rows * b
        self._wells = [_Well(rows, rng, i) for i in range(n)]
        # Stagger the wells so they aren't in lockstep
        for wl in self._wells:
            for _ in range(int(rng.randint(0, 6))):
                self._lock_now(wl, quiet=True)
        self._bake_cells()
        n_p = 300
        self._px = np.zeros(n_p, dtype=np.float32)
        self._py = np.zeros(n_p, dtype=np.float32)
        self._pvx = np.zeros(n_p, dtype=np.float32)
        self._pvy = np.zeros(n_p, dtype=np.float32)
        self._pl = np.zeros(n_p, dtype=np.float32)
        self._pc = np.zeros(n_p, dtype=np.int32)
        self._pn = 0
        self._bolts: list[list[float]] = []  # [from, to, t, lines]
        self._time = 0.0
        self._last_t = None
        self._bg_key = None

    def _bake_cells(self) -> None:
        """Map each pixel to a (well, row, col) cell and a bevel shade."""
        h, w, b = self._h, self._w, self._b
        rows, n = self._rows, self._n
        none = n * rows * _COLS
        cell = np.full((h, w), none, dtype=np.int32)
        shade = np.ones((h, w), dtype=np.float32)
        bev = np.ones((b, b), dtype=np.float32)
        if b >= 2:
            bev[0, :] = 1.35
            bev[:, 0] = np.maximum(bev[:, 0], 1.15)
            bev[-1, :] = 0.6
            bev[1:, -1] = 0.72
        if b >= 4:
            bev[1, 1] = 1.6  # glint
        X = np.arange(w)[None, :]
        Y = np.arange(h)[:, None]
        rr = (Y - self._wy) // b
        v = (Y - self._wy) % b
        for i, x0 in enumerate(self._wx):
            cc = (X - x0) // b
            uu = (X - x0) % b
            inside = (cc >= 0) & (cc < _COLS) & (rr >= 0) & (rr < rows)
            cell = np.where(inside, (i * rows + rr) * _COLS + cc, cell)
            shade = np.where(inside, bev[v % b, uu % b], shade)
        self._cell = cell
        self._shade = shade
        self._none = none

    # ------------------------------------------------------------ simulation

    def _emit(self, x: float, y: float, n: int, code: int, spd: float) -> None:
        rng = self._rng
        slot = (self._pn + np.arange(n)) % len(self._px)
        self._pn = int((self._pn + n) % len(self._px))
        a = rng.uniform(0, math.tau, n)
        v = rng.uniform(0.2, 1.0, n) * spd
        self._px[slot] = x + rng.uniform(-1, 1, n)
        self._py[slot] = y
        self._pvx[slot] = np.cos(a) * v
        self._pvy[slot] = np.sin(a) * v - spd * 0.4
        self._pl[slot] = rng.uniform(0.4, 1.0, n)
        self._pc[slot] = code

    def _cell_xy(self, wl: _Well, r: float, c: float) -> tuple[float, float]:
        b = self._b
        return self._wx[wl.idx] + c * b + b / 2, self._wy + r * b + b / 2

    def _lock_now(self, wl: _Well, quiet: bool = False) -> None:
        """Drop the current piece straight down and lock it (used to stagger the start)."""
        if wl.piece is None:
            return
        kind, rot, row, col = wl.piece
        rot, col = wl.target
        if not wl.fits(kind, rot, row, col):
            rot, col = wl.piece[1], wl.piece[3]
        wl.piece[1], wl.piece[3] = rot, col
        wl.piece[2] = wl.drop_row(kind, rot, row, col)
        self._lock(wl, quiet)

    def _lock(self, wl: _Well, quiet: bool = False) -> None:
        kind, rot, row, col = wl.piece
        cells = _ROTS[kind][rot]
        r = cells[:, 0] + row
        c = cells[:, 1] + col
        if (r < 0).any():
            wl.die()
            return
        wl.board[r, c] = kind + 1
        wl.piece = None
        if not quiet:
            for rr, cc in zip(r, c):
                x, y = self._cell_xy(wl, rr + 0.5, cc)
                self._emit(x, y, 1, kind + 1, 12 * self._s)
        full = np.nonzero((wl.board != 0).all(axis=1))[0]
        if len(full) and not quiet:
            wl.state = "clear"
            wl.timer = 0.3
            wl.flash_rows = full
            wl.glow = 1.0
            wl.glow_code = kind + 1
            for rr in full:
                for cc in range(0, _COLS, 2):
                    x, y = self._cell_xy(wl, rr, cc)
                    self._emit(x, y, 2, _FLASH, 40 * self._s)
            if len(full) >= 2 and self._n > 1:
                nb = [j for j in (wl.idx - 1, wl.idx + 1) if 0 <= j < self._n]
                to = nb[int(self._rng.randint(0, len(nb)))]
                self._bolts.append([float(wl.idx), float(to), 0.0, float(len(full) - 1)])
            return
        if len(full):
            self._collapse(wl, full)
        self._garbage(wl)
        if wl.state == "play":
            wl.spawn(self._rng)

    def _collapse(self, wl: _Well, full: np.ndarray) -> None:
        keep = np.ones(wl.rows, dtype=bool)
        keep[full] = False
        rest = wl.board[keep]
        wl.board[:] = 0
        wl.board[wl.rows - len(rest) :] = rest
        wl.lines += len(full)
        wl.level = wl.lines // _LINES_PER_LEVEL

    def _garbage(self, wl: _Well) -> None:
        g = wl.pending_garbage
        if g <= 0:
            return
        wl.pending_garbage = 0
        if wl.board[:g].any():
            wl.die()
            return
        wl.board[:-g] = wl.board[g:].copy()
        hole = int(self._rng.randint(0, _COLS))
        wl.board[-g:] = _GARBAGE
        wl.board[-g:, hole] = 0

    def _step(self, dt: float) -> None:
        self._time += dt
        rng = self._rng
        s = self._s
        for wl in self._wells:
            wl.glow = max(0.0, wl.glow - dt * 1.2)
            if wl.state == "clear":
                wl.timer -= dt
                if wl.timer <= 0:
                    self._collapse(wl, wl.flash_rows)
                    wl.flash_rows = np.zeros(0, dtype=np.int32)
                    wl.state = "play"
                    self._garbage(wl)
                    if wl.state == "play":
                        wl.spawn(rng)
                continue
            if wl.state == "dead":
                wl.timer += dt
                # Grey over from the bottom, then crumble from the top
                if wl.dead_row > 0:
                    if wl.timer > 0.04:
                        wl.timer = 0.0
                        wl.dead_row -= 1
                        wl.board[wl.dead_row] = np.where(wl.board[wl.dead_row] != 0, _DEAD, 0)
                elif wl.timer > 0.6:
                    occ = np.nonzero(wl.board.any(axis=1))[0]
                    if len(occ):
                        r = occ[0]
                        for c in np.nonzero(wl.board[r])[0]:
                            x, y = self._cell_xy(wl, r, c)
                            self._emit(x, y, 1, _DEAD, 25 * s)
                        wl.board[r] = 0
                        wl.timer = 0.55
                    else:
                        wl.reset(rng)
                continue
            if wl.piece is None:
                wl.spawn(rng)
                continue
            kind, rot, row, col = wl.piece
            trot, tcol = wl.target
            # Slide and turn towards the plan
            wl.move_t -= dt
            if wl.move_t <= 0 and (rot != trot or col != tcol):
                wl.move_t = 0.04
                if rot != trot:
                    nrot = (rot + 1) % 4
                    for kick in (0, -1, 1):
                        if wl.fits(kind, nrot, row, col + kick):
                            wl.piece[1], wl.piece[3] = nrot, col + kick
                            break
                    else:
                        wl.target = (rot, tcol)
                else:
                    step = 1 if tcol > col else -1
                    if wl.fits(kind, rot, row, col + step):
                        wl.piece[3] = col + step
                    else:
                        wl.target = (trot, col)
            aligned = wl.piece[1] == wl.target[0] and wl.piece[3] == wl.target[1]
            interval = 0.016 if (wl.hard and aligned) else wl.gravity()
            wl.fall_t += dt
            while wl.fall_t >= interval and wl.piece is not None:
                wl.fall_t -= interval
                k, rt, rw, cl = wl.piece
                if wl.fits(k, rt, rw + 1, cl):
                    wl.piece[2] = rw + 1
                else:
                    if wl.hard and aligned:
                        x, y = self._cell_xy(wl, rw + 2, cl + 1)
                        self._emit(x, y, 6, _GHOST, 30 * s)
                    self._lock(wl)
                    break

        # Bolts carrying garbage between wells
        keep = []
        for bl in self._bolts:
            bl[2] += dt / 0.6
            if bl[2] >= 1.0:
                tw = self._wells[int(bl[1])]
                if tw.state != "dead":
                    tw.pending_garbage = min(4, tw.pending_garbage + int(bl[3]))
                    x, y = self._cell_xy(tw, tw.rows - 1, _COLS / 2)
                    self._emit(x, y, 14, _FLASH, 50 * s)
            else:
                keep.append(bl)
        self._bolts = keep

        a = self._pl > 0
        if a.any():
            self._pvy[a] += 80 * s * dt
            self._px[a] += self._pvx[a] * dt
            self._py[a] += self._pvy[a] * dt
            self._pl[a] -= dt * 1.1

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w, b = self._h, self._w, self._b
        dim = np.array(palette.dim, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)
        pal = palette_array(palette)
        codes = np.zeros((_N_CODES, 3), dtype=np.float32)
        lum = (0.8, 1.0, 0.62, 0.92, 0.7, 0.86, 0.55)
        for k in range(7):
            c = np.array(sample_palette(pal, np.array([k / 6.0]))[0], dtype=np.float32)
            m = max(float(c.max()), 1.0)
            codes[k + 1] = np.clip(c * (215.0 / m) * lum[k] + 18, 0, 255)
        grey = np.array((95, 98, 110), np.float32)
        codes[_GARBAGE] = grey * 0.8 + dim * 0.2
        codes[_GHOST] = hi * 0.25 + 20
        codes[_FLASH] = (255, 255, 255)
        codes[_DEAD] = grey * 0.55
        self._codes = codes
        self._alpha = np.ones(_N_CODES, dtype=np.float32)
        self._alpha[0] = 0.0
        self._alpha[_GHOST] = 0.35

        # Backdrop: dark, with a faint diagonal weave
        Y = np.arange(h, dtype=np.float32)[:, None]
        X = np.arange(w, dtype=np.float32)[None, :]
        base = dim * 0.3 + 5
        weave = (((X + Y) % 6 == 0) | ((X - Y) % 6 == 0)).astype(np.float32) * 0.6
        bg = base + weave[..., None] * (sec * 0.05 + 3)
        bg = bg + 0 * Y[..., None]
        # Wells: darker glass, lit frame walls, faint column guides
        well_bg = dim * 0.15 + 2
        frame_c = sec * 0.35 + hi * 0.1 + 18
        self._glow_prof = np.zeros((self._n, w), dtype=np.float32)
        for i, x0 in enumerate(self._wx):
            x1 = x0 + _COLS * b
            xa, xb = max(0, x0), min(w, x1)
            if xb > xa:
                bg[:, xa:xb] = well_bg
                for c in range(1, _COLS):
                    xc = x0 + c * b
                    if 0 <= xc < w and b >= 3:
                        bg[:, xc] += 4
            for xe in (x0 - 1, x1):
                if 0 <= xe < w:
                    bg[:, xe] = frame_c * (0.6 + 0.4 * (Y[:, 0] / max(1, h - 1)))[:, None]
            cx = (x0 + x1) / 2
            self._glow_prof[i] = np.exp(-(((X[0] - cx) / (_COLS * b * 0.9)) ** 2))
        self._bg = bg.astype(np.float32)
        self._spark_k = glow_kernel(max(2, int(round(3 * self._s))), hi * 0.4 + 120, 1.2 * self._s)
        self._panel_c = sec * 0.4 + 25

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
        # Clears light up the wall behind their well
        for wl in self._wells:
            if wl.glow > 0:
                frame += (self._glow_prof[wl.idx] * wl.glow * 0.35)[None, :, None] * self._codes[
                    wl.glow_code
                ]
        self._draw_blocks(frame)
        self._draw_panels(frame)
        self._draw_particles(frame)
        self._draw_bolts(frame)
        np.clip(frame, 0, 255, out=frame)
        return frame.astype(np.uint8)

    def _draw_blocks(self, frame: np.ndarray) -> None:
        disp = np.stack([wl.board for wl in self._wells]).astype(np.int32)
        flash_on = int(self._time * 16) % 2 == 0
        for wl in self._wells:
            d = disp[wl.idx]
            if wl.state == "clear" and flash_on:
                d[wl.flash_rows] = _FLASH
            if wl.piece is not None:
                kind, rot, row, col = wl.piece
                cells = _ROTS[kind][rot]
                g = wl.drop_row(kind, rot, row, col)
                for rr, cc in cells + (g, col):
                    if 0 <= rr < wl.rows and d[rr, cc] == 0:
                        d[rr, cc] = _GHOST
                for rr, cc in cells + (row, col):
                    if 0 <= rr < wl.rows:
                        d[rr, cc] = kind + 1
        codes = np.concatenate([disp.ravel(), [0]])
        cid = np.take(codes, self._cell)
        al = np.take(self._alpha, cid)
        m = al > 0
        if not m.any():
            return
        col = self._codes[cid[m]] * self._shade[m][:, None]
        frame[m] += (col - frame[m]) * al[m][:, None]

    def _draw_panels(self, frame: np.ndarray) -> None:
        """Next piece and a level meter beside each well."""
        h, w, b = self._h, self._w, self._b
        if h < 24 or b < 2:
            return
        pb = max(1, b // 2 + 1)
        for wl in self._wells:
            x0 = self._wx[wl.idx] + _COLS * b + 3
            y0 = max(0, int(round(2 * self._s)))
            for rr, cc in _ROTS[wl.next][0]:
                xa, ya = x0 + cc * pb, y0 + rr * pb
                if xa + pb <= w and ya + pb <= h:
                    frame[ya : ya + pb - (pb > 1), xa : xa + pb - (pb > 1)] = self._codes[
                        wl.next + 1
                    ]
            # Level meter: fills as lines are cleared, pips for the level
            mx = x0 + 1
            if mx + 1 >= w:
                continue
            top, bot = int(h * 0.35), h - 2
            frac = (wl.lines % _LINES_PER_LEVEL) / _LINES_PER_LEVEL
            fy = int(bot - (bot - top) * frac)
            frame[top:bot, mx] += self._panel_c * 0.3
            frame[fy:bot, mx] = self._panel_c * 1.6
            for lv in range(min(wl.level, 6)):
                ly = top - 3 - lv * 2
                if 0 <= ly < h:
                    frame[ly, mx : mx + 2] = self._codes[1 + lv % 7]

    def _draw_particles(self, frame: np.ndarray) -> None:
        a = self._pl > 0
        if not a.any():
            return
        xi = self._px[a].astype(np.int32)
        yi = self._py[a].astype(np.int32)
        m = (xi >= 0) & (xi < self._w) & (yi >= 0) & (yi < self._h)
        if not m.any():
            return
        col = self._codes[self._pc[a][m]] * np.clip(self._pl[a][m], 0, 1)[:, None]
        np.add.at(frame, (yi[m], xi[m]), col)

    def _draw_bolts(self, frame: np.ndarray) -> None:
        h, w, b = self._h, self._w, self._b
        for fr, to, p, _ in self._bolts:
            x0 = self._wx[int(fr)] + _COLS * b / 2
            x1 = self._wx[int(to)] + _COLS * b / 2
            x = x0 + (x1 - x0) * p
            y = h * 0.6 - math.sin(p * math.pi) * h * 0.45
            add_kernel(frame, self._spark_k, int(x), int(y), 1.4)
            for k in range(1, 6):  # tail
                q = max(0.0, p - k * 0.03)
                tx = x0 + (x1 - x0) * q
                ty = h * 0.6 - math.sin(q * math.pi) * h * 0.45
                xi, yi = int(tx), int(ty)
                if 0 <= xi < w and 0 <= yi < h:
                    frame[yi, xi] += self._codes[_FLASH] * (0.5 - k * 0.08)


tetris = _TetrisEffect()
