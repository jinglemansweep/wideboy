from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import add_kernel, glow_kernel

_LIMIT = 1_000_000

_GLYPH_DATA: dict[str, list[str]] = {
    "0": ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
    "3": ["01110", "10001", "00001", "00110", "00001", "10001", "01110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
    "#": ["00000", "01010", "11111", "01010", "11111", "01010", "00000"],
    " ": ["00000"] * 7,
}
_GLYPHS = {
    ch: np.array([[c == "1" for c in row] for row in rows], dtype=bool)
    for ch, rows in _GLYPH_DATA.items()
}

_SPF: np.ndarray | None = None


def _spf() -> np.ndarray:
    """Smallest prime factor of every n up to _LIMIT (n itself for primes)."""
    global _SPF
    if _SPF is None:
        spf = np.zeros(_LIMIT + 1, dtype=np.int32)
        for p in range(2, int(_LIMIT**0.5) + 1):
            if spf[p] == 0:
                seg = spf[p * p :: p]
                seg[seg == 0] = p
        n = np.arange(_LIMIT + 1, dtype=np.int32)
        spf = np.where(spf == 0, n, spf)
        spf[:2] = 0
        _SPF = spf
    return _SPF


class _PrimesEffect(Effect):
    """A machine counting up through the primes.

    Every whole number scrolls past on a tape, six to a column, so the
    primes (after 2 and 3) can only land on two rows and the multiples of
    2 and 3 fall into stripes. Each composite lights up in the colour of
    its smallest prime factor as the sieve strikes it, then dims; each
    prime flares bright and keeps a glow, and twin primes are joined by a
    link. A strip under the tape plots the gap since the previous prime.
    On the left an odometer rolls to each new prime above its index and a
    running histogram of gaps. A new record gap flashes and is bracketed
    on the tape. The count speeds up as primes thin out, and starts over
    when it nears a million.
    """

    name = "primes"
    default_palette = "neon"
    tags = ("geometric", "dark", "calm")
    capture_at = 40.0

    _RATE = 10.0  # numbers per second at the start
    _N_GAPS = 18  # histogram bars: gaps 2, 4, ... 36

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ init

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._s = s = h / 64.0
        self._spf = _spf()
        self._cw = max(2, int(round(8 * s)))
        self._rh = max(1, int(round(8 * s)))
        self._top = max(0, int(round(2 * s)))
        self._tape_h = 6 * self._rh
        self._strip_y0 = min(h, self._top + self._tape_h + max(1, int(round(2 * s))))
        self._left = min(int(round(150 * s)), w // 3)
        self._tape_x0 = self._left + max(1, int(round(4 * s)))
        self._ncols = max(1, (w - self._tape_x0) // self._cw + 2)
        self._dig = max(1, int(round(3 * s)))
        # Cell dot: a rounded square with a 1px gutter
        cw, rh = self._cw, self._rh
        u = np.arange(cw)[None, :]
        v = np.arange(rh)[:, None]
        dot = (
            ((u < cw - 1) & (v < rh - 1)).astype(np.float32)
            if cw > 2 and rh > 2
            else np.ones((rh, cw), np.float32)
        )
        if cw > 3 and rh > 3:
            for cy, cx in ((0, 0), (0, cw - 2), (rh - 2, 0), (rh - 2, cw - 2)):
                dot[cy, cx] = 0.4
            dot[0, 1 : cw - 2] = 1.25
        self._dot = dot
        self._restart()
        self._last_t = None
        self._bg_key = None

    def _restart(self) -> None:
        self._head = 1.0  # numbers revealed so far
        self._last_prime = 2
        self._prev_prime = 2
        self._index = 0
        self._gaps = np.zeros(self._N_GAPS, dtype=np.int64)
        self._record = 0
        self._records: list[tuple[int, int, float]] = []  # (from, to, time)
        self._roll: list[tuple[str, str, float]] = []
        self._shown = "2"
        self._flash = 0.0
        self._rec_flash = 0.0
        self._time = 0.0
        self._flares: list[tuple[int, float]] = []
        # Start with the tape already full, as if the machine had been running
        start = min(_LIMIT // 2, self._ncols * 6 + 7)
        ps = np.nonzero(self._spf[: start + 1] == np.arange(start + 1))[0]
        ps = ps[ps >= 2]
        if len(ps) >= 2:
            gaps = np.diff(ps)
            gi = np.minimum(self._N_GAPS - 1, np.maximum(0, gaps // 2 - 1))
            np.add.at(self._gaps, gi, 1)
            self._record = int(gaps.max())
            self._last_prime, self._prev_prime = int(ps[-1]), int(ps[-2])
            self._index = len(ps) - 1
            self._shown = str(self._last_prime)
        self._head = float(start)

    # ------------------------------------------------------------ simulation

    def _rate(self) -> float:
        return self._RATE * max(1.0, math.log(max(self._head, 2.0)) / math.log(40.0))

    def _step(self, dt: float) -> None:
        self._time += dt
        self._flash = max(0.0, self._flash - dt * 3.0)
        self._rec_flash = max(0.0, self._rec_flash - dt * 0.8)
        old = int(self._head)
        self._head += self._rate() * dt
        new = int(self._head)
        if new >= _LIMIT - 10:
            self._restart()
            self._flash = 1.0
            return
        if new > old:
            seg = self._spf[old + 1 : new + 1]
            ns = np.arange(old + 1, new + 1)
            for p in ns[seg == ns]:
                self._on_prime(int(p))
        self._flares = [f for f in self._flares if self._time - f[1] < 1.2]
        self._records = [r for r in self._records if self._time - r[2] < 60.0]

    def _on_prime(self, p: int) -> None:
        gap = p - self._last_prime
        self._prev_prime, self._last_prime = self._last_prime, p
        self._index += 1
        if gap > 0:
            gi = min(self._N_GAPS - 1, gap // 2 - 1) if gap >= 2 else 0
            self._gaps[gi] += 1
            if gap > self._record and p > 20:
                self._records.append((self._prev_prime, p, self._time))
                self._rec_flash = 1.0
            self._record = max(self._record, gap)
        old, new = self._shown, str(p)
        self._shown = new
        width = max(len(old), len(new))
        old, new = old.rjust(width), new.rjust(width)
        self._roll = [(a, b, self._time) for a, b in zip(old, new)]
        self._flash = 1.0
        self._flares.append((p, self._time))

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)

        def boost(c: np.ndarray, to: float = 220.0) -> np.ndarray:
            return np.clip(c * (to / max(float(c.max()), 1.0)) + 10, 0, 255)

        # Cell colours: 0 prime, 1-5 by smallest factor (2, 3, 5, 7, larger), 6 for 0/1, 7 empty
        lut = np.zeros((8, 3), np.float32)
        lut[0] = boost(hi, 255) * 0.7 + 70
        lut[1] = boost(pri) * 0.13
        lut[2] = boost(sec) * 0.17
        lut[3] = boost(acc) * 0.24
        lut[4] = boost(pri * 0.5 + acc * 0.5) * 0.3
        lut[5] = boost(sec * 0.5 + hi * 0.5) * 0.38
        lut[6] = dim * 0.3 + 6
        self._lut = lut
        self._strike = np.stack(
            [
                boost(c)
                for c in (hi, pri, sec, acc, pri * 0.5 + acc * 0.5, sec * 0.5 + hi * 0.5, dim)
            ]
        )
        bg = np.broadcast_to(dim * 0.2 + 3, (h, w, 3)).astype(np.float32).copy()
        # Left console panel and the tape gutter
        if self._left > 0:
            bg[:, : self._left] += dim * 0.08 + 3
            bg[:, min(w - 1, self._left)] += boost(sec) * 0.2
        y0 = self._strip_y0
        if y0 < h:
            bg[y0:, self._tape_x0 :] += boost(sec) * 0.03
            bg[min(h - 1, y0), self._tape_x0 :] += boost(sec) * 0.1
        self._bg = bg
        self._digit_col = boost(pri)
        self._digit_flash = boost(hi, 255)
        self._index_col = boost(acc) * 0.6
        self._hist_col = boost(sec) * 0.75
        self._hist_hi = boost(hi)
        self._gap_col = boost(acc) * 0.8
        self._twin_col = boost(sec) * 0.9
        self._rec_col = boost(hi, 255)
        self._flare_k = glow_kernel(
            max(2, int(round(6 * self._s))), boost(hi) * 0.5 + 60, 2.0 * self._s
        )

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
        self._draw_tape(frame)
        self._draw_console(frame)
        if self._rec_flash > 0:
            frame[:, : self._left] += self._rec_col * (self._rec_flash**2) * 0.15
        np.clip(frame, 0, 255, out=frame)
        return frame.astype(np.uint8)

    def _col_x(self, col: float) -> float:
        """Screen x of a tape column (the newest column sits at the right edge)."""
        return self._w - self._cw - (self._head / 6.0 - col - 1) * self._cw

    def _draw_tape(self, frame: np.ndarray) -> None:
        h, w, cw, rh = self._h, self._w, self._cw, self._rh
        head = self._head
        hc = int(head) // 6
        c0 = hc - self._ncols + 1
        cols = np.arange(c0, hc + 1)
        n = cols[None, :] * 6 + np.arange(6)[:, None]  # (6, ncols)
        valid = (n >= 0) & (n <= int(head))
        nn = np.clip(n, 0, _LIMIT)
        spf = self._spf[nn]
        code = np.select(
            [~valid, nn < 2, spf == nn, spf == 2, spf == 3, spf == 5, spf == 7],
            [7, 6, 0, 1, 2, 3, 4],
            5,
        )
        lut = np.concatenate([self._lut[:7], np.zeros((1, 3), np.float32)])
        cell = lut[code]
        # Sieve strike: freshly revealed cells flash in their factor colour
        age = (head - n) / self._rate()
        fresh = np.clip(1.0 - age / 0.6, 0, 1) * valid
        cell = cell + self._strike[np.minimum(code, 6)] * (fresh**2 * 0.8)[..., None]
        # Primes glow into their neighbours
        prime = (code == 0).astype(np.float32)
        halo = np.zeros_like(prime)
        halo[:, 1:] += prime[:, :-1]
        halo[:, :-1] += prime[:, 1:]
        halo[1:] += prime[:-1]
        halo[:-1] += prime[1:]
        cell = cell + (halo * 0.08)[..., None] * self._lut[0]

        img = (
            np.repeat(np.repeat(cell, rh, 0), cw, 1) * np.tile(self._dot, (6, len(cols)))[..., None]
        )
        x0 = int(math.floor(self._col_x(c0)))
        y0 = self._top
        xa, xb = max(self._tape_x0, x0), min(w, x0 + img.shape[1])
        ya, yb = max(0, y0), min(h, y0 + img.shape[0])
        if xb > xa and yb > ya:
            frame[ya:yb, xa:xb] += img[ya - y0 : yb - y0, xa - x0 : xb - x0]

        # Twin links, gap strip, flares and record brackets
        strip_h = h - self._strip_y0 - 1
        ps = np.sort(n[code == 0])
        prevs = np.empty_like(ps)
        if len(ps):
            q = int(ps[0]) - 1
            while q > 1 and self._spf[q] != q:
                q -= 1
            prevs[0] = q
            prevs[1:] = ps[:-1]
        for p, prev in zip(ps.tolist(), prevs.tolist()):
            px = self._col_x(p // 6) + cw / 2
            row = p % 6
            if p + 2 <= head and self._spf[p + 2] == p + 2:
                qx = self._col_x((p + 2) // 6) + cw / 2
                ya_, yb_ = self._top + row * rh + rh / 2, self._top + ((p + 2) % 6) * rh + rh / 2
                k = max(2, int(abs(qx - px) + abs(yb_ - ya_)))
                tt = np.linspace(0.15, 0.85, k)
                lx = (px + (qx - px) * tt).astype(np.int32)
                ly = (ya_ + (yb_ - ya_) * tt).astype(np.int32)
                m = (lx >= self._tape_x0) & (lx < w) & (ly >= 0) & (ly < h)
                frame[ly[m], lx[m]] += self._twin_col * 0.45
            if strip_h > 1 and p > 2:
                gap = max(1, p - prev)
                bh = max(1, int(round(min(1.0, math.log2(gap) / math.log2(80)) * strip_h)))
                bx = int(px)
                if self._tape_x0 <= bx < w - 1:
                    frame[h - bh : h, bx : bx + 2] += self._gap_col * (
                        0.5 + 0.5 * min(1.0, gap / 30)
                    )
        for p, t0 in self._flares:
            fx = self._col_x(p // 6) + cw / 2
            fy = self._top + (p % 6) * rh + rh / 2
            f = 1.0 - (self._time - t0) / 1.2
            if fx >= self._tape_x0:
                add_kernel(frame, self._flare_k, int(fx), int(fy), f * f)
        for a, b, t0 in self._records:
            xa_ = int(self._col_x(a // 6) + cw / 2)
            xb_ = int(self._col_x(b // 6) + cw / 2)
            f = max(0.25, 1.0 - (self._time - t0) / 6.0)
            y = self._strip_y0
            if y < h:
                lo, hi_ = max(self._tape_x0, xa_), min(w, xb_ + 1)
                if hi_ > lo:
                    frame[y, lo:hi_] += self._rec_col * f
                for xe in (xa_, xb_):
                    if self._tape_x0 <= xe < w:
                        frame[max(0, y - 2) : y + 1, xe] += self._rec_col * f

    def _glyph(self, ch: str) -> np.ndarray:
        g = _GLYPHS.get(ch, _GLYPHS[" "])
        k = self._dig
        return np.repeat(np.repeat(g, k, 0), k, 1)

    def _draw_console(self, frame: np.ndarray) -> None:
        h, k = self._h, self._dig
        left = self._left
        gw, gh = 5 * k, 7 * k
        if left < 6 * (gw + k) or h < gh + 20 * self._s:
            return
        # Odometer: each changed digit rolls up into place
        width = len(self._roll) or len(self._shown)
        x = (left - width * (gw + k) + k) // 2
        y = max(0, int(round(4 * self._s)))
        col = self._digit_col * (1 - self._flash * 0.5) + self._digit_flash * self._flash * 0.5
        roll = self._roll or [(c, c, -1.0) for c in self._shown]
        for a, b, t0 in roll:
            p = min(1.0, (self._time - t0) / 0.18) if t0 >= 0 and a != b else 1.0
            off = int(round((1.0 - (1 - p) ** 2) * (gh + k)))
            stack = np.zeros((2 * gh + k, gw), dtype=bool)
            stack[:gh] = self._glyph(a)
            stack[gh + k :] = self._glyph(b)
            win = stack[off : off + gh]
            ys, xs = np.nonzero(win)
            frame[y + ys, x + xs] = col
            x += gw + k
        # Index of this prime
        idx = "#" + str(self._index + 1)
        iy = y + gh + max(2, int(round(3 * self._s)))
        ix = (left - len(idx) * 6 + 1) // 2
        for ch in idx:
            ys, xs = np.nonzero(_GLYPHS.get(ch, _GLYPHS[" "]))
            m = (iy + ys < h) & (ix + xs < left)
            frame[iy + ys[m], ix + xs[m]] = self._index_col
            ix += 6
        # Histogram of gaps 2..36
        hy1 = h - max(1, int(round(3 * self._s)))
        hy0 = iy + 7 + max(2, int(round(4 * self._s)))
        hh = hy1 - hy0
        if hh < 3:
            return
        bw = max(1, (left - 16) // self._N_GAPS)
        hx = (left - bw * self._N_GAPS) // 2
        lg = np.log1p(self._gaps.astype(np.float64))
        top = max(1e-6, float(lg.max()))
        last = self._last_prime - self._prev_prime
        for i in range(self._N_GAPS):
            bh = int(round(lg[i] / top * hh))
            bx = hx + i * bw
            if bh > 0:
                c = (
                    self._hist_hi
                    if (i == min(self._N_GAPS - 1, last // 2 - 1) and self._flash > 0)
                    else self._hist_col
                )
                frame[hy1 - bh : hy1, bx : bx + max(1, bw - 1)] = c
            frame[hy1, bx : bx + max(1, bw - 1)] += self._hist_col * 0.25


primes = _PrimesEffect()
