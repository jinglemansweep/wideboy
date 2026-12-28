from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette


def palette_array(p: Palette) -> np.ndarray:
    return np.array(
        [p.primary, p.secondary, p.accent, p.highlight, p.dim],
        dtype=np.float32,
    )


def sample_palette(colors: np.ndarray, t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0.0, 1.0)
    idx = t * (len(colors) - 1)
    lo = np.floor(idx).astype(np.int32)
    hi = np.minimum(lo + 1, len(colors) - 1)
    frac = (idx - lo)[..., np.newaxis]
    return colors[lo] * (1 - frac) + colors[hi] * frac


def draw_line(
    frame: np.ndarray, x0: int, y0: int, x1: int, y1: int, color: np.ndarray, w: int, h: int
) -> None:
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    if dx > w or dy > h:
        return
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    while True:
        if 0 <= x0 < w and 0 <= y0 < h:
            frame[y0, x0] = color
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x0 += sx
        if e2 < dx:
            err += dx
            y0 += sy


def compile_sprite(art: list[str], colors: dict[str, tuple[int, int, int]], shear: float = 0.0):
    """Return (ys, xs, rgb) arrays for a char-grid sprite, optionally sheared vertically."""
    width = max(len(r) for r in art)
    cx = width / 2.0
    ys, xs, cs = [], [], []
    for y, row in enumerate(art):
        for x, ch in enumerate(row):
            if ch in colors:
                dy = int(round((x - cx) * shear))
                ys.append(y + dy)
                xs.append(x)
                cs.append(colors[ch])
    return (
        np.array(ys, dtype=np.int32),
        np.array(xs, dtype=np.int32),
        np.array(cs, dtype=np.float32),
    )


def blit_sprite(frame: np.ndarray, spr, x: int, y: int, tint: np.ndarray | None = None) -> None:
    ys, xs, cs = spr
    h, w = frame.shape[:2]
    py = ys + y
    px = xs + x
    m = (py >= 0) & (py < h) & (px >= 0) & (px < w)
    if not m.any():
        return
    c = cs[m]
    if tint is not None:
        c = c * tint
    frame[py[m], px[m]] = c


def ramp_lut(lut: np.ndarray, a: np.ndarray) -> np.ndarray:
    idx = np.clip(a, 0.0, 1.0) * (len(lut) - 1)
    lo = np.floor(idx).astype(np.int32)
    hi = np.minimum(lo + 1, len(lut) - 1)
    f = (idx - lo)[:, None]
    return lut[lo] * (1 - f) + lut[hi] * f


def periodic_noise(rng: np.random.RandomState, n: int, terms: list[tuple[int, float]]):
    x = np.arange(n, dtype=np.float32)
    out = np.zeros(n, dtype=np.float32)
    for cycles, amp in terms:
        out += amp * np.sin(2 * math.pi * cycles * x / n + rng.uniform(0, math.tau))
    return out


def glow_kernel(radius: int, color, falloff: float) -> np.ndarray:
    """Pre-rendered (2r+1, 2r+1, 3) exponential glow stamp of the given colour."""
    r = np.arange(-radius, radius + 1, dtype=np.float32)
    d = np.sqrt(r[:, None] ** 2 + r[None, :] ** 2)
    k = np.exp(-d / falloff) * (d <= radius)
    return (k[..., None] * np.array(color, dtype=np.float32)).astype(np.float32)


def add_kernel(frame: np.ndarray, kernel: np.ndarray, cx: int, cy: int, scale: float) -> None:
    """Additively stamp a glow kernel centred on (cx, cy), clipped to the frame."""
    h, w = frame.shape[:2]
    r = kernel.shape[0] // 2
    x0, y0 = cx - r, cy - r
    x1, y1 = x0 + kernel.shape[1], y0 + kernel.shape[0]
    fx0, fy0 = max(0, x0), max(0, y0)
    fx1, fy1 = min(w, x1), min(h, y1)
    if fx1 <= fx0 or fy1 <= fy0:
        return
    frame[fy0:fy1, fx0:fx1] += kernel[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0] * scale


def box_blur(a: np.ndarray, r: int) -> np.ndarray:
    """Separable box blur over the first two axes (y, x) with edge clamping.

    Trailing axes (e.g. RGB) are carried through. Two passes approximate a gaussian.
    Sums shifted slices in place, which is several times faster than pad + cumsum
    for the small radii effects use.
    """
    for axis in (0, 1):
        n = a.shape[axis]

        def sl(lo: int | None, hi: int | None, axis: int = axis, ndim: int = a.ndim) -> tuple:
            s = [slice(None)] * ndim
            s[axis] = slice(lo, hi)
            return tuple(s)

        out = a.astype(np.float32, copy=True)
        for k in range(1, r + 1):
            m = max(0, n - k)
            out[sl(k, None)] += a[sl(0, m)]  # left neighbour
            out[sl(0, min(k, n))] += a[sl(0, 1)]  # clamped at the left edge
            out[sl(0, m)] += a[sl(k, None)]  # right neighbour
            out[sl(m, None)] += a[sl(n - 1, n)]  # clamped at the right edge
        out *= 1.0 / (2 * r + 1)
        a = out
    return a
