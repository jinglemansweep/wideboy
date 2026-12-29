"""A real-time countdown to New Year that turns into a firework celebration."""

from __future__ import annotations

import math
from datetime import datetime

import numpy as np
import pygame

from ...render.palette import Palette
from ...render.text import get_font
from ._base import Effect
from ._utils import palette_array, sample_palette
from .fireworks import FireworkShow, add_bloom

FONT = "fonts/bebas-neue.ttf"
# Hours into 1 January that "Happy New Year" stays up
CELEBRATE_HOURS = 1

COUNT, MINUTE, FINAL, CELEBRATE = "count", "minute", "final", "celebrate"

_WHITE = np.array([255, 255, 255], dtype=np.float32)


def countdown_state(ts: float) -> tuple[str, float, int]:
    """(phase, seconds, year) for local wall-clock time ``ts`` (epoch seconds).

    Counting down, ``seconds`` is the time left until ``year`` starts; while
    celebrating it is the time since ``year`` started.
    """
    lt = datetime.fromtimestamp(ts)
    if lt.month == 1 and lt.day == 1 and lt.hour < CELEBRATE_HOURS:
        return CELEBRATE, (lt - datetime(lt.year, 1, 1)).total_seconds(), lt.year
    left = (datetime(lt.year + 1, 1, 1) - lt).total_seconds()
    phase = FINAL if left <= 10 else MINUTE if left <= 60 else COUNT
    return phase, left, lt.year + 1


def count_text(left: float) -> str:
    """``[N DAYS ]HH:MM:SS`` for the whole seconds left (rounded up)."""
    s = math.ceil(left)
    days, s = divmod(s, 86400)
    hms = f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"
    if days:
        return f"{days} DAY{'S' if days > 1 else ''} {hms}"
    return hms


class _Glyphs:
    """Per-character alpha masks for one font size, cropped to the ink rows."""

    def __init__(self, size: int) -> None:
        if not pygame.font.get_init():
            pygame.font.init()
        try:
            font = get_font(FONT, size)
        except (FileNotFoundError, OSError):
            font = pygame.font.Font(None, size)
        self._font = font
        self._raw: dict[str, np.ndarray] = {}
        ink = self._render("0123456789:HAPYNEWDS")
        rows = np.flatnonzero(ink.max(axis=1) > 0.1)
        self._r0, self._r1 = (int(rows[0]), int(rows[-1]) + 1) if len(rows) else (0, ink.shape[0])
        self.height = self._r1 - self._r0
        self.space = max(2, font.size(" ")[0])
        self.gap = max(1, size // 24)
        self._cache: dict[str, np.ndarray] = {}
        digits = [self.glyph(c) for c in "0123456789"]
        self.digit_w = max(d.shape[1] for d in digits)

    def _render(self, text: str) -> np.ndarray:
        surf = self._font.render(text, True, (255, 255, 255))
        return pygame.surfarray.array_alpha(surf).T.astype(np.float32) / 255.0

    def glyph(self, ch: str) -> np.ndarray:
        g = self._cache.get(ch)
        if g is None:
            a = self._render(ch)[self._r0 : self._r1]
            cols = np.flatnonzero(a.max(axis=0) > 0.05)
            g = a[:, cols[0] : cols[-1] + 1] if len(cols) else a[:, :0]
            self._cache[ch] = np.ascontiguousarray(g)
        return g

    def layout(self, text: str) -> tuple[list[tuple[np.ndarray, int]], int]:
        """Glyph masks with their x offsets, and the total width.

        Digits sit centred in equal-width cells so a ticking count doesn't jitter.
        """
        out, x = [], 0
        for ch in text:
            if ch == " ":
                x += self.space
                continue
            g = self.glyph(ch)
            cell = self.digit_w if ch.isdigit() else g.shape[1]
            out.append((g, x + (cell - g.shape[1]) // 2))
            x += cell + self.gap
        return out, max(0, x - self.gap)


def _scaled(mask: np.ndarray, s: float) -> np.ndarray:
    """Nearest-neighbour rescale of a 2D mask."""
    if abs(s - 1.0) < 1e-3:
        return mask
    h, w = mask.shape
    nh, nw = max(1, int(h * s)), max(1, int(w * s))
    yi = np.minimum((np.arange(nh) / s).astype(np.int32), h - 1)
    xi = np.minimum((np.arange(nw) / s).astype(np.int32), w - 1)
    return mask[yi][:, xi]


class _CountdownEffect(Effect):
    name = "countdown"
    default_palette = "neon"
    tags = ("newyear", "calm")
    # Screenshot 20 s into the new year, after the midnight volley
    capture_at = 30.0
    capture_wall_time = "2027-01-01T00:00:20"

    _MAX_CONFETTI = 260

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._bg_key: tuple | None = None
        self._fonts: dict[int, _Glyphs] = {}
        self._ramps: dict[int, np.ndarray] = {}

    # ------------------------------------------------------------------ setup

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        world = np.random.RandomState(1231)
        self._show = FireworkShow(w, h, seed=2027)
        self._rng = np.random.RandomState(99)
        self._time = 0.0
        self._timer = 1.0
        self._flash = 0.0
        self._shake = 0.0
        self._phase: str | None = None
        self._tick: int | None = None
        self._bg_key = None

        n_stars = max(8, w // 8)
        self._star_x = world.randint(0, w, n_stars)
        self._star_y = world.randint(0, h, n_stars)
        self._star_ph = world.uniform(0, math.tau, n_stars).astype(np.float32)

        n = self._MAX_CONFETTI
        self._c_x = np.zeros(n, dtype=np.float32)
        self._c_y = np.full(n, -1e3, dtype=np.float32)
        self._c_vy = np.zeros(n, dtype=np.float32)
        self._c_ph = np.zeros(n, dtype=np.float32)
        self._c_col = np.zeros(n, dtype=np.int32)
        self._c_cursor = 0

    def _font(self, ink_px: float) -> _Glyphs:
        """Glyphs whose ink height is about ``ink_px`` (sizes cached)."""
        size = max(6, int(round(ink_px / 0.72)))
        f = self._fonts.get(size)
        if f is None:
            if len(self._fonts) > 16:
                self._fonts.clear()
            f = self._fonts[size] = _Glyphs(size)
        return f

    def _ramp(self, n: int) -> np.ndarray:
        """(n, 1, 1) 0..1 top-to-bottom gradient weights (cached per height)."""
        r = self._ramps.get(n)
        if r is None:
            r = self._ramps[n] = np.linspace(0, 1, n, dtype=np.float32)[:, None, None]
        return r

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w

        def mix(base, col) -> np.ndarray:
            return np.array(base, dtype=np.float32) * 0.8 + np.array(col, dtype=np.float32) * 0.2

        top = mix((2, 3, 12), palette.dim)
        bottom = mix((14, 8, 30), palette.secondary)
        f = (np.arange(h, dtype=np.float32) / max(1, h - 1))[:, None, None] ** 1.5
        self._bg = np.repeat(top * (1 - f) + bottom * f, w, axis=1).astype(np.float32)
        self._show.set_palette(palette)
        cols = palette_array(palette)[:4]
        self._cols = np.array([c * (255.0 / max(float(c.max()), 1.0)) for c in cols])
        # Colour cycle for the celebration text, looping back to the start
        self._cycle = np.vstack([self._cols, self._cols[:1]])
        self._text_top = mix((255, 255, 255), palette.highlight)
        self._text_bot = self._cols[0]
        self._label_col = mix((150, 150, 170), palette.primary)
        self._confetti_cols = np.vstack([self._cols, [[255, 215, 80], [255, 255, 255]]])

    # ------------------------------------------------------------- simulation

    def _confetti(self, n: int) -> None:
        rng = self._rng
        idx = (self._c_cursor + np.arange(n)) % self._MAX_CONFETTI
        self._c_cursor = int((self._c_cursor + n) % self._MAX_CONFETTI)
        self._c_x[idx] = rng.uniform(0, self._w, n)
        self._c_y[idx] = rng.uniform(-8, 0, n)
        self._c_vy[idx] = rng.uniform(8, 18, n)
        self._c_ph[idx] = rng.uniform(0, math.tau, n)
        self._c_col[idx] = rng.randint(0, len(self._confetti_cols), n)

    def _step(self, dt: float, phase: str, seconds: float) -> None:
        self._time += dt
        show, rng = self._show, self._rng
        self._timer -= dt
        if phase == COUNT:
            if self._timer <= 0:
                self._timer = float(rng.uniform(5.0, 11.0))
                show.launch()
        elif phase == MINUTE:
            if self._timer <= 0:
                # From one every 3 s to nearly two a second as the minute runs out
                k = float(np.clip(1 - (seconds - 10) / 50, 0, 1))
                self._timer = (3.0 - 2.4 * k) * float(rng.uniform(0.7, 1.3))
                show.launch()
        elif phase == CELEBRATE:
            if self._timer <= 0:
                frantic = seconds < 25  # the midnight barrage
                self._timer = float(rng.uniform(0.12, 0.25) if frantic else rng.uniform(0.4, 1.2))
                show.launch(big=rng.random_sample() < (0.35 if frantic else 0.12))
            n = int(rng.poisson(dt * (40 if seconds < 60 else 14)))
            if n:
                self._confetti(n)
        show.step(dt)

        live = self._c_y > -100
        self._c_y[live] += self._c_vy[live] * dt
        self._c_x[live] += np.sin(self._c_ph[live] + self._time * 2.0) * 10 * dt
        self._c_ph[live] += dt * 5.0
        self._c_y[self._c_y > self._h + 2] = -1e3
        self._flash *= math.exp(-dt * 6.0)
        self._shake = max(0.0, self._shake - dt * 8.0)

    def _on_tick(self, phase: str, tick: int) -> None:
        """Beats on each displayed second change and on reaching midnight."""
        show, w = self._show, self._w
        if phase == FINAL:
            self._flash = min(1.0, self._flash + 0.35)
            self._shake = min(3.0, self._shake + 1.5)
            show.launch(w * (0.1 + 0.8 * (tick % 10) / 9))
        elif phase == CELEBRATE and self._phase in (FINAL, MINUTE):
            for i in range(7):
                show.launch(w * (0.06 + 0.88 * i / 6), big=True)
            self._flash = 1.0
            self._shake = 3.0
            self._confetti(120)

    # ----------------------------------------------------------------- render

    def _draw_text(
        self,
        frame: np.ndarray,
        light: np.ndarray,
        text: str,
        ink_px: float,
        cy: float,
        scale: float = 1.0,
        colors: np.ndarray | None = None,
        bounce: float = 0.0,
        glow: float = 0.6,
    ) -> None:
        """Draw centred text with a top-lit gradient; its glow goes into ``light``.

        ``colors`` gives one colour per glyph (else the palette gradient), and
        ``bounce`` waves the glyphs up and down by that many pixels.
        """
        h, w = self._h, self._w
        font = self._font(ink_px)
        glyphs, width = font.layout(text)
        cx = w / 2
        for i, (g, gx) in enumerate(glyphs):
            m = _scaled(g, scale)
            mh, mw = m.shape
            if mw == 0:
                continue
            x0 = int(round(cx + (gx - width / 2) * scale))
            dy = bounce * math.sin(self._time * 4.0 - i * 0.6)
            y0 = int(round(cy - mh / 2 + dy))
            fx0, fy0 = max(0, x0), max(0, y0)
            fx1, fy1 = min(w, x0 + mw), min(h, y0 + mh)
            if fx1 <= fx0 or fy1 <= fy0:
                continue
            a = m[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0, None]
            bot = self._text_bot if colors is None else colors[i]
            f = self._ramp(mh)[fy0 - y0 : fy1 - y0]
            grad = self._text_top * (1 - f) + bot * f
            region = frame[fy0:fy1, fx0:fx1]
            region += (grad - region) * a
            light[fy0:fy1, fx0:fx1] += grad * a * glow

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        phase, seconds, year = countdown_state(self.now())
        tick = math.floor(seconds) if phase == CELEBRATE else math.ceil(seconds)
        if tick != self._tick or phase != self._phase:
            if self._phase is not None:
                self._on_tick(phase, tick)
            self._tick = tick
            self._phase = phase
        self._build_bg(palette)
        for dt in self._steps(t):
            self._step(dt, phase, seconds)

        frame = self._bg.copy()
        tw = 0.5 + 0.5 * np.sin(self._time * 1.7 + self._star_ph)
        frame[self._star_y, self._star_x] += (20 + 60 * tw)[:, None]

        show = self._show
        # One light buffer and bloom pass for the fireworks and the text glow
        light = np.zeros_like(frame)
        show.render_light(light)
        frame += light
        light *= 1.2
        # Brightness kick on each second, fading through it
        since = (seconds - tick) if phase == CELEBRATE else (tick - seconds)
        pulse = math.exp(-max(0.0, since) * 5.0)
        # Count and greeting sit at the bottom of the panel, clear of widgets
        # Count and greeting are centred at half the panel height, leaving the
        # top quarter clear for a row of tile-grid widgets (14 px on a 64 px panel)
        ink = h * 0.5
        mid = h / 2
        if phase == COUNT:
            self._draw_text(frame, light, count_text(seconds), ink, mid, glow=0.5 + 0.4 * pulse)
        elif phase == MINUTE:
            self._draw_text(
                frame,
                light,
                str(tick),
                ink,
                mid,
                scale=1 + 0.12 * pulse,
                glow=0.5 + 0.6 * pulse,
            )
        elif phase == FINAL:
            self._draw_text(
                frame,
                light,
                str(tick),
                h * 0.78,
                h * 0.5,
                scale=1 + 0.5 * pulse,
                glow=0.6 + 1.2 * pulse,
            )
        else:
            text = f"HAPPY NEW YEAR {year}"
            n = len(text.replace(" ", ""))
            hue = (np.arange(n) / n * 1.5 + self._time * 0.25) % 1.0
            cols = sample_palette(self._cycle, hue)
            self._draw_text(frame, light, text, ink, mid, colors=cols, bounce=h * 0.03, glow=0.7)
        add_bloom(frame, light, 1.0)
        self._draw_confetti(frame)

        flash = max(self._flash, show.flash * 0.5)
        if self.flash_enabled and flash > 0.02:
            frame += show.flash_col * (flash * 0.15) + _WHITE * (self._flash * 0.12)
        shake = max(self._shake, show.shake)
        if self.shake_enabled and shake > 0.3:
            amp = int(round(shake))
            dx = int(self._rng.randint(-amp, amp + 1))
            if dx:
                frame = np.roll(frame, dx, axis=1)

        return np.clip(frame, 0, 255).astype(np.uint8)

    def _draw_confetti(self, frame: np.ndarray) -> None:
        h, w = self._h, self._w
        x = self._c_x.astype(np.int32)
        y = self._c_y.astype(np.int32)
        m = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        if not m.any():
            return
        # Tumbling pieces catch the light as they turn
        spin = 0.35 + 0.65 * np.abs(np.cos(self._c_ph[m]))
        frame[y[m], x[m]] = self._confetti_cols[self._c_col[m]] * spin[:, None]


countdown = _CountdownEffect()
