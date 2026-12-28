from __future__ import annotations

import functools
import math
from collections.abc import Callable
from datetime import datetime
from typing import Any

import pygame

from ..render.text import render_text
from .base import Widget

_DEFAULTS: dict[str, Any] = {
    "time_format": "%H:%M",
    "date_format": "%a %d %b",
    "show_date": True,
    "font_time": "fonts/bebas-neue.ttf",
    "font_date": "fonts/montserrat-extrabold.ttf",
    "size_time": 58,
    "size_date": 15,
    "color_time": [240, 240, 240, 255],
    "color_card": [0, 0, 0, 255],
    "color_card_top": [10, 10, 10, 255],
    "color_split": [0, 0, 0, 255],
    "color_date": [255, 255, 255, 255],
    "color_outline": [0, 0, 0, 255],
    "card_height": 46,
    "margin": 2,
    "card_gap": 2,
    "separator_width": 10,
    "radius": 3,
    "animation_seconds": 0.6,
    "width": 128,
    "height": 64,
}

COLON_MIN = 0.35
DOT_SIZE = 4
WORD_GAP = 4
FLAP_SHADE_MIN = 110  # brightness (of 255) of a flap folded edge-on


def _rgba(value: Any) -> tuple[int, ...]:
    t = tuple(int(v) for v in value)
    return t if len(t) == 4 else (*t, 255)


@functools.cache
def _font(path: str, size: int) -> pygame.font.Font:
    return pygame.font.Font(path, size)


@functools.cache
def _card_face(
    char: str,
    font: str,
    size: int,
    w: int,
    h: int,
    radius: int,
    color_fg: tuple[int, ...],
    color_card: tuple[int, ...],
    color_top: tuple[int, ...],
    color_split: tuple[int, ...],
) -> pygame.Surface:
    """A whole flip card showing ``char``: dark rounded card, lighter top half, split line."""
    surf = pygame.Surface((w, h), pygame.SRCALPHA)
    pygame.draw.rect(surf, color_card, surf.get_rect(), border_radius=radius)
    pygame.draw.rect(
        surf,
        color_top,
        pygame.Rect(0, 0, w, h // 2),
        border_top_left_radius=radius,
        border_top_right_radius=radius,
    )
    f = _font(font, size)
    glyph = f.render(char, True, color_fg[:3])
    bb = glyph.get_bounding_rect()
    # Centre vertically on the digit height so every card lines up.
    ref = f.render("0", True, (255, 255, 255)).get_bounding_rect()
    x = (w - bb.w) // 2 - bb.x
    y = (h - ref.h) // 2 - ref.y
    surf.blit(glyph, (x, y))
    surf.fill(color_split, pygame.Rect(0, h // 2, w, 1))
    return surf


class _Slot:
    """One character position; flips to its new character when it changes."""

    __slots__ = ("char", "prev", "progress")

    def __init__(self, char: str) -> None:
        self.char = char
        self.prev: str | None = None
        self.progress = 1.0

    @property
    def flipping(self) -> bool:
        return self.prev is not None

    @property
    def is_card(self) -> bool:
        return self.char.isalnum()


class ClockWidget(Widget):
    """A flip clock: white bold digits on dark split cards.

    When a digit changes, the old card's top half folds down over the new one,
    the colon breathes with the seconds, and the date sits underneath.
    """

    def __init__(
        self,
        position: tuple[int, int] = (0, 0),
        settings: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(position=position, settings=settings)
        unknown = set(settings or {}) - set(_DEFAULTS)
        if unknown:
            raise ValueError(
                f"clock: unknown setting(s) {', '.join(sorted(unknown))} "
                f"(valid: {', '.join(sorted(_DEFAULTS))})"
            )
        self._merged = {**_DEFAULTS, **(settings or {})}
        self._now: Callable[[], datetime] = datetime.now
        self._current: datetime | None = None
        self._slots: list[_Slot] = []
        self._date_text: str | None = None
        self._date_surf: pygame.Surface | None = None
        self._prev_date_surf: pygame.Surface | None = None
        self._date_fade = 1.0

    @property
    def content_size(self) -> tuple[int, int]:
        s = self._merged
        return (s["width"], s["height"])

    @property
    def time_text(self) -> str:
        return "".join(slot.char for slot in self._slots)

    @property
    def animating(self) -> bool:
        return any(slot.flipping for slot in self._slots) or self._date_fade < 1.0

    # -- update ------------------------------------------------------------

    def _set_time(self, text: str) -> None:
        if len(text) != len(self._slots) or any(
            c.isalnum() != slot.is_card for c, slot in zip(text, self._slots)
        ):
            self._slots = [_Slot(c) for c in text]  # layout changed: no animation
            return
        for slot, c in zip(self._slots, text):
            if c != slot.char:
                slot.prev, slot.char, slot.progress = slot.char, c, 0.0

    def update(self, dt: float) -> None:
        s = self._merged
        now = self._now()
        first = self._current is None
        self._current = now
        duration = float(s["animation_seconds"])

        self._set_time(now.strftime(s["time_format"]))
        if not first:
            for slot in self._slots:
                if slot.prev is None:
                    continue
                slot.progress = 1.0 if duration <= 0 else slot.progress + dt / duration
                if slot.progress >= 1.0:
                    slot.progress, slot.prev = 1.0, None

        if s["show_date"]:
            date_text = now.strftime(s["date_format"]).upper()
            if date_text != self._date_text:
                self._prev_date_surf = None if first else self._date_surf
                self._date_surf = self._render_date(date_text)
                self._date_text = date_text
                self._date_fade = 1.0 if first else 0.0
            elif self._date_fade < 1.0:
                step = 1.0 if duration <= 0 else dt / duration
                self._date_fade = min(1.0, self._date_fade + step)

        # The colon breathes every frame.
        self.mark_dirty()

    def _render_date(self, text: str) -> pygame.Surface:
        """The date line, with wider word gaps than the condensed font's own spaces."""
        s = self._merged
        words = [
            render_text(
                word,
                s["font_date"],
                s["size_date"],
                color_fg=pygame.Color(*_rgba(s["color_date"])),
                color_outline=pygame.Color(*_rgba(s["color_outline"])),
            )
            for word in text.split()
        ] or [pygame.Surface((1, 1), pygame.SRCALPHA)]
        w = sum(word.get_width() for word in words) + WORD_GAP * (len(words) - 1)
        surf = pygame.Surface((w, max(word.get_height() for word in words)), pygame.SRCALPHA)
        x = 0
        for word in words:
            surf.blit(word, (x, 0))
            x += word.get_width() + WORD_GAP
        return surf

    # -- layout ------------------------------------------------------------

    def _card_width(self) -> int:
        s = self._merged
        cards = sum(1 for slot in self._slots if slot.is_card)
        seps = len(self._slots) - cards
        gaps = max(0, cards - 1 - seps) * s["card_gap"]
        free = s["width"] - seps * s["separator_width"] - gaps
        return max(1, free // max(1, cards))

    def _face(self, char: str, w: int, h: int) -> pygame.Surface:
        s = self._merged
        return _card_face(
            char,
            s["font_time"],
            int(s["size_time"]),
            w,
            h,
            int(s["radius"]),
            _rgba(s["color_time"]),
            _rgba(s["color_card"]),
            _rgba(s["color_card_top"]),
            _rgba(s["color_split"]),
        )

    # -- rendering ---------------------------------------------------------

    def _draw_flip(self, surface: pygame.Surface, slot: _Slot, x: int, y: int, w: int, h: int):
        old = self._face(slot.prev, w, h)
        new = self._face(slot.char, w, h)
        half = h // 2
        # Static halves: the new top is revealed behind the falling flap; the
        # old bottom stays until the flap lands on it.
        surface.blit(new, (x, y), pygame.Rect(0, 0, w, half))
        surface.blit(old, (x, y + half), pygame.Rect(0, half, w, h - half))

        p = slot.progress
        if p < 0.5:
            # Old top half folding down towards the hinge (accelerating).
            q = (p / 0.5) ** 2
            flap_src = old.subsurface(pygame.Rect(0, 0, w, half))
            fh = max(1, round(half * math.cos(q * math.pi / 2)))
            fy = y + half - fh
        else:
            # New bottom half unfolding below the hinge (decelerating).
            q = 1.0 - ((1.0 - p) / 0.5) ** 2
            flap_src = new.subsurface(pygame.Rect(0, half, w, h - half))
            fh = max(1, round((h - half) * math.sin(q * math.pi / 2)))
            fy = y + half
        flap = pygame.transform.scale(flap_src, (w, fh))
        shade = FLAP_SHADE_MIN + int((255 - FLAP_SHADE_MIN) * fh / max(1, half))
        flap.fill((shade, shade, shade), special_flags=pygame.BLEND_RGB_MULT)
        surface.blit(flap, (x, fy))

    def _draw_colon(self, surface: pygame.Surface, x: int, y: int, w: int, h: int, alpha: float):
        s = self._merged
        # A dark border keeps the dots visible on bright backgrounds.
        dot = pygame.Surface((DOT_SIZE + 2, DOT_SIZE + 2), pygame.SRCALPHA)
        pygame.draw.rect(dot, _rgba(s["color_card"]), dot.get_rect(), border_radius=2)
        c = _rgba(s["color_time"])
        dot.fill(c, pygame.Rect(1, 1, DOT_SIZE, DOT_SIZE))
        dot.set_alpha(int(c[3] * alpha))
        dx = x + (w - DOT_SIZE) // 2 - 1
        for cy in (h // 3, h - h // 3):
            surface.blit(dot, (dx, y + cy - DOT_SIZE // 2 - 1))

    def _render(self, surface: pygame.Surface) -> None:
        s = self._merged
        if self._current is None:
            self.update(0.0)
        now = self._current
        w = s["width"]
        ch = int(s["card_height"])
        cw = self._card_width()
        gap = int(s["card_gap"])
        sep_w = int(s["separator_width"])

        date = self._date_surf if s["show_date"] else None
        margin = int(s["margin"])
        # Cards sit ``margin`` from the top and the date's ink ``margin`` from
        # the bottom; without a date the cards are centred.
        top = margin if date is not None else max(0, (s["height"] - ch) // 2)

        sub = now.second + now.microsecond / 1e6
        colon = COLON_MIN + (1.0 - COLON_MIN) * (0.5 + 0.5 * math.cos(2 * math.pi * (sub % 1.0)))

        cards = sum(1 for slot in self._slots if slot.is_card)
        seps = len(self._slots) - cards
        row_w = cards * cw + seps * sep_w + max(0, cards - 1 - seps) * gap
        x = (w - row_w) // 2
        prev_card = False
        for slot in self._slots:
            if slot.is_card:
                if prev_card:
                    x += gap
                if slot.flipping:
                    self._draw_flip(surface, slot, x, top, cw, ch)
                else:
                    surface.blit(self._face(slot.char, cw, ch), (x, top))
                x += cw
                prev_card = True
            else:
                if slot.char == ":":
                    self._draw_colon(surface, x, top, sep_w, ch, colon)
                x += sep_w
                prev_card = False

        if date is not None:
            ink = date.get_bounding_rect()
            dy = s["height"] - margin - (ink.y + ink.h)
            fade = self._date_fade
            if self._prev_date_surf is not None and fade < 1.0:
                prev = self._prev_date_surf
                prev.set_alpha(int(255 * (1.0 - fade)))
                surface.blit(prev, ((w - prev.get_width()) // 2, dy))
            date.set_alpha(int(255 * fade))
            surface.blit(date, ((w - date.get_width()) // 2, dy))
