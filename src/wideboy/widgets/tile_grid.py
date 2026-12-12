from __future__ import annotations

import functools
import logging
import math
import re
from datetime import date, datetime
from typing import Any

import pygame

from ..core.anchor import resolve_position
from ..core.layer import Layer
from ..render.icons import render_icon
from ..render.text import render_text

logger = logging.getLogger(__name__)

TILE_HEIGHT = 13
ICON_WIDTH = 15
ICON_Y_OFFSET = 1  # glyphs sit high in the font; nudge to look centred
MIN_TILE_WIDTH = 24
TEXT_PAD = 2

LABEL_FONT = "fonts/bitstream-vera.ttf"
LABEL_FONT_SIZE = 11
UNIT_FONT_SIZE = 9

SLIDE_PX = 4
PULSE_PERIOD = 2.0
PULSE_MIN = 0.65
FLASH_SECONDS = 0.6
FLASH_PEAK = 110
VISIBILITY_RECHECK = 1.0
SETTLE_EPS = 0.25

TILE_GRID_DEFAULTS: dict[str, Any] = {
    "max_rows": 3,
    "page_seconds": 6.0,
    "gap": 1,
    "radius": 3,
    "animation_seconds": 0.4,
}

NOT_APPLICABLE = "N/A"
_DEFAULT_TEMPLATE = "{value}"
_UNDEFINED_STATES = {"unavailable", "unknown", "none", ""}
_TRUTHY_STATES = {"on", "true", "yes", "open", "home"}
_FALSY_STATES = {"off", "false", "no", "closed", "not_home"}
_NUMERIC_SPLIT = re.compile(r"^([-+]?\d[\d.,]*)(.*)$")


def _is_defined(raw: str | None) -> bool:
    return raw is not None and raw.lower() not in _UNDEFINED_STATES


def _is_truthy(raw: str | None) -> bool:
    return raw is not None and raw.lower() in _TRUTHY_STATES


def _is_falsy(raw: str | None) -> bool:
    return raw is not None and raw.lower() in _FALSY_STATES


def _parse_numeric(raw: str | None) -> float | None:
    if not _is_defined(raw):
        return None
    try:
        return float(raw)
    except (ValueError, TypeError):
        return None


def _parse_when(raw: str | None) -> float | None:
    """A timestamp from a numeric epoch or an ISO date/datetime string."""
    v = _parse_numeric(raw)
    if v is not None or not _is_defined(raw):
        return v
    try:
        return datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return None


def _days_until(timestamp: float, today: date | None = None) -> int:
    """Calendar days from today to ``timestamp``: 0 today, negative once passed."""
    return (date.fromtimestamp(timestamp) - (today or date.today())).days


@functools.cache
def _font(size: int) -> pygame.font.Font:
    return pygame.font.Font(LABEL_FONT, size)


def split_value_units(text: str) -> tuple[str, str]:
    """Split "420W" into ("420", "W"). Non-numeric labels come back whole."""
    m = _NUMERIC_SPLIT.match(text)
    if not m:
        return text, ""
    return m.group(1), m.group(2)


def _ease_out_cubic(p: float) -> float:
    return 1.0 - (1.0 - p) ** 3


def _approach(current: float, target: float, dt: float, duration: float) -> float:
    """Ease ``current`` towards ``target``, settling in roughly ``duration`` seconds."""
    if duration <= 0:
        return target
    v = current + (target - current) * (1.0 - math.exp(-dt * 5.0 / duration))
    return target if abs(target - v) < SETTLE_EPS else v


class Tile:
    def __init__(
        self,
        entity_id: str,
        icon: int | None = None,
        label: str | None = None,
        label_template: str = _DEFAULT_TEMPLATE,
        visible_when: str = "always",
        visible_attribute: str = "state",
        threshold: float | None = None,
        alert_below: float | None = None,
        alert_above: float | None = None,
        color_bg: tuple[int, ...] = (0, 0, 0, 150),
        color_fg: tuple[int, ...] = (255, 255, 255, 255),
        color_outline: tuple[int, ...] = (0, 0, 0, 255),
        color_icon_bg: tuple[int, ...] = (32, 32, 32, 255),
        color_icon_fg: tuple[int, ...] = (255, 255, 255, 255),
        color_bg_alert: tuple[int, ...] | None = None,
        color_icon_bg_alert: tuple[int, ...] | None = None,
    ) -> None:
        self.entity_id = entity_id
        self.icon = icon
        self.label = label
        self.label_template = label_template
        self.visible_when = visible_when
        self.visible_attribute = visible_attribute
        self.threshold = threshold
        self.alert_below = alert_below
        self.alert_above = alert_above
        self.color_bg = color_bg
        self.color_fg = color_fg
        self.color_outline = color_outline
        self.color_icon_bg = color_icon_bg
        self.color_icon_fg = color_icon_fg
        self.color_bg_alert = color_bg_alert
        self.color_icon_bg_alert = color_icon_bg_alert

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Tile:
        valid = {k for k in cls.__init__.__code__.co_varnames if k != "self"}
        return cls(**{k: v for k, v in d.items() if k in valid})

    def is_visible(self, raw_state: str | None) -> bool:
        match self.visible_when:
            case "always":
                return True
            case "defined":
                return _is_defined(raw_state)
            case "on":
                return _is_truthy(raw_state)
            case "off":
                return _is_falsy(raw_state)
            case "below":
                v = _parse_numeric(raw_state)
                return v is not None and v < self.threshold
            case "above":
                v = _parse_numeric(raw_state)
                return v is not None and v > self.threshold
            case "days_until":
                # Due within `threshold` days, and stays up once overdue until
                # the entity is moved to its next date.
                v = _parse_when(raw_state)
                return (
                    v is not None
                    and self.threshold is not None
                    and _days_until(v) <= self.threshold
                )
            case _:
                return True

    def is_alert(self, raw_state: str | None) -> bool:
        if self.visible_when == "days_until":
            v = _parse_when(raw_state)
            has_alert = self.color_bg_alert or self.color_icon_bg_alert
            return bool(has_alert) and v is not None and _days_until(v) < 0
        if self.alert_below is None and self.alert_above is None:
            return False
        v = _parse_numeric(raw_state)
        if v is None:
            return False
        below = self.alert_below is not None and v < self.alert_below
        above = self.alert_above is not None and v > self.alert_above
        return below or above

    def _days_label(self, days: int) -> str:
        if self.label_template == _DEFAULT_TEMPLATE:
            if days == 0:
                return "Today"
            return f"{days}d" if days > 0 else f"{-days}d ago"
        try:
            return self.label_template.format(value=days, days=abs(days))
        except Exception:
            return str(days)

    def label_text(self, raw_state: str | None) -> str:
        if self.label is not None:
            return self.label
        if raw_state is None:
            return NOT_APPLICABLE
        if self.visible_when == "days_until":
            when = _parse_when(raw_state)
            if when is not None:
                return self._days_label(_days_until(when))
        try:
            numeric = float(raw_state)
            value: str | float = int(numeric) if numeric == int(numeric) else numeric
        except (ValueError, TypeError, OverflowError):
            value = raw_state
        try:
            return self.label_template.format(value=value)
        except Exception:
            return str(raw_state)


class _TileAnim:
    """Animation state for one tile."""

    __slots__ = ("visible", "alert", "text", "progress", "row_y", "placed", "flash")

    def __init__(self) -> None:
        self.visible = False
        self.alert = False
        self.text: str | None = None
        self.progress = 0.0  # 0 = hidden, 1 = fully shown (linear; eased on use)
        self.row_y = 0.0
        self.placed = False
        self.flash = 0.0

    @property
    def appear(self) -> float:
        return _ease_out_cubic(self.progress)

    @property
    def present(self) -> bool:
        return self.visible or self.progress > 0.0


class _GroupAnim:
    """Animation state for one group (column) of tiles."""

    __slots__ = ("present", "width", "target_width", "count", "scroll", "scroll_target", "timer")

    def __init__(self) -> None:
        self.present: list[Tile] = []
        self.width = 0.0
        self.target_width = 0
        self.count = 0
        self.scroll = 0.0
        self.scroll_target = 0.0
        self.timer = 0.0


class TileGridWidget(Layer):
    """Home Assistant entity tiles, laid out as compact, animated groups.

    Groups with nothing to show collapse to zero width and the rest close up.
    Each group is as wide as its widest visible tile. A group with more visible
    tiles than ``max_rows`` pages through them on a vertical carousel.
    """

    def __init__(
        self,
        columns: list[list[Tile]],
        position: tuple[int, int] = (0, 0),
        z_order: int = 10,
        max_rows: int = TILE_GRID_DEFAULTS["max_rows"],
        page_seconds: float = TILE_GRID_DEFAULTS["page_seconds"],
        gap: int = TILE_GRID_DEFAULTS["gap"],
        radius: int = TILE_GRID_DEFAULTS["radius"],
        animation_seconds: float = TILE_GRID_DEFAULTS["animation_seconds"],
    ) -> None:
        super().__init__(position=position, z_order=z_order)
        self.columns = columns
        self.max_rows = max(1, int(max_rows))
        self.page_seconds = max(0.5, float(page_seconds))
        self.gap = max(0, int(gap))
        self.radius = max(0, int(radius))
        self.animation_seconds = max(0.0, float(animation_seconds))

        self.ha_state: dict[str, dict[str, Any]] = {}
        self._anims: dict[Tile, _TileAnim] = {t: _TileAnim() for t in self.all_tiles}
        self._groups = [_GroupAnim() for _ in columns]
        self._label_cache: dict[Tile, pygame.Surface] = {}
        self._chip_cache: dict[tuple[Tile, int], pygame.Surface] = {}
        self._needs_check = True
        self._since_check = 0.0
        self._time = 0.0
        self._size = (0, 0)
        self._anchor: tuple[str, tuple[int, int], int, int] | None = None

    # -- geometry ----------------------------------------------------------

    @property
    def all_tiles(self) -> list[Tile]:
        return [t for col in self.columns for t in col]

    @property
    def row_height(self) -> int:
        return TILE_HEIGHT + self.gap

    @property
    def content_size(self) -> tuple[int, int]:
        return self._size

    def _surface_size(self) -> tuple[int, int] | None:
        w, h = self._size
        return (max(1, w), max(1, h))

    def set_anchor(
        self, anchor: str, offset: tuple[int, int], canvas_width: int, canvas_height: int
    ) -> None:
        """Keep the grid anchored as its size changes."""
        self._anchor = (anchor, offset, canvas_width, canvas_height)
        self._reposition()

    def _reposition(self) -> None:
        if self._anchor is None:
            return
        anchor, offset, cw, ch = self._anchor
        self.position = resolve_position(offset, anchor, cw, ch, *self._size)

    def _group_height(self, group: _GroupAnim) -> int:
        rows = min(len(group.present), self.max_rows)
        return rows * self.row_height - self.gap if rows else 0

    def _layout_size(self) -> tuple[int, int]:
        x = 0.0
        h = 0
        first = True
        for g in self._groups:
            if g.width < 0.5:
                continue
            if not first:
                x += self.gap
            first = False
            x += g.width
            h = max(h, self._group_height(g))
        return (int(math.ceil(x)), h)

    # -- state -------------------------------------------------------------

    def set_state(self, state: dict[str, dict[str, Any]]) -> None:
        for eid in {t.entity_id for t in self.all_tiles}:
            new = state.get(eid, {})
            if new != self.ha_state.get(eid, {}):
                self.ha_state[eid] = new
                self._needs_check = True

    def _get_raw_state(self, tile: Tile) -> str | None:
        entity_data = self.ha_state.get(tile.entity_id, {})
        raw = None
        if isinstance(entity_data, dict):
            raw = entity_data.get(tile.visible_attribute)
            attrs = entity_data.get("attributes")
            if raw is None and isinstance(attrs, dict):
                raw = attrs.get(tile.visible_attribute)
        if raw is None:
            return None
        raw = str(raw)
        return None if raw.lower() in _UNDEFINED_STATES else raw

    def _refresh_states(self) -> None:
        for tile, anim in self._anims.items():
            raw = self._get_raw_state(tile)
            visible = tile.is_visible(raw)
            alert = tile.is_alert(raw)
            text = tile.label_text(raw)
            if text != anim.text or alert != anim.alert:
                if anim.text is not None and text != anim.text and anim.visible and visible:
                    anim.flash = 1.0
                anim.text = text
                anim.alert = alert
                self._label_cache.pop(tile, None)
                self._chip_cache = {k: v for k, v in self._chip_cache.items() if k[0] is not tile}
            anim.visible = visible

    # -- animation ---------------------------------------------------------

    def update(self, dt: float) -> None:
        self._time += dt
        self._since_check += dt
        if self._needs_check or self._since_check >= VISIBILITY_RECHECK:
            self._refresh_states()
            self._needs_check = False
            self._since_check = 0.0

        busy = self._step(dt)

        size = self._layout_size()
        if size != self._size:
            self._size = size
            self._reposition()
            busy = True
        if busy:
            self.mark_dirty()

    def _step(self, dt: float) -> bool:
        busy = False
        dur = self.animation_seconds
        row_h = self.row_height
        for column, g in zip(self.columns, self._groups):
            present: list[Tile] = []
            for tile in column:
                a = self._anims[tile]
                target = 1.0 if a.visible else 0.0
                if a.progress != target:
                    step = dt / dur if dur > 0 else 1.0
                    if target > a.progress:
                        a.progress = min(target, a.progress + step)
                    else:
                        a.progress = max(target, a.progress - step)
                    busy = True
                if a.flash > 0.0:
                    a.flash = max(0.0, a.flash - dt / FLASH_SECONDS)
                    busy = True
                if a.present:
                    present.append(tile)
                    if a.alert:
                        busy = True  # pulsing
                else:
                    a.placed = False

            for i, tile in enumerate(present):
                a = self._anims[tile]
                ty = float(i * row_h)
                if not a.placed:
                    a.row_y, a.placed = ty, True
                elif a.row_y != ty:
                    a.row_y = _approach(a.row_y, ty, dt, dur)
                    busy = True

            g.present = present
            n = len(present)
            if n != g.count:
                g.count = n
                g.scroll = g.scroll_target = g.timer = 0.0
            if n > self.max_rows:
                page_h = self.max_rows * row_h
                total = math.ceil(n / self.max_rows) * page_h
                g.timer += dt
                if g.timer >= self.page_seconds:
                    g.timer -= self.page_seconds
                    g.scroll_target += page_h
                if g.scroll != g.scroll_target:
                    g.scroll = _approach(g.scroll, g.scroll_target, dt, dur * 1.5)
                    busy = True
                if g.scroll >= total and g.scroll_target >= total:
                    g.scroll -= total
                    g.scroll_target -= total

            g.target_width = max((self._natural_width(t) for t in present), default=0)
            if g.width != g.target_width:
                g.width = _approach(g.width, g.target_width, dt, dur)
                busy = True
        return busy

    # -- rendering ---------------------------------------------------------

    def _get_label(self, tile: Tile) -> pygame.Surface:
        surf = self._label_cache.get(tile)
        if surf is not None:
            return surf
        text = self._anims[tile].text
        if text is None:
            text = tile.label_text(self._get_raw_state(tile))
        fg = pygame.Color(*tile.color_fg)
        outline = pygame.Color(*tile.color_outline)
        value, units = split_value_units(text)
        value_surf = render_text(value, LABEL_FONT, LABEL_FONT_SIZE, fg, color_outline=outline)
        if units:
            units_surf = render_text(units, LABEL_FONT, UNIT_FONT_SIZE, fg, color_outline=outline)
            # Sit the smaller unit text on the value's baseline.
            uy = _font(LABEL_FONT_SIZE).get_ascent() - _font(UNIT_FONT_SIZE).get_ascent()
            vw = value_surf.get_width()
            surf = pygame.Surface(
                (
                    vw - 1 + units_surf.get_width(),
                    max(value_surf.get_height(), uy + units_surf.get_height()),
                ),
                pygame.SRCALPHA,
            )
            surf.blit(units_surf, (vw - 1, uy))
            surf.blit(value_surf, (0, 0))
        else:
            surf = value_surf
        self._label_cache[tile] = surf
        return surf

    def _natural_width(self, tile: Tile) -> int:
        cx = ICON_WIDTH if tile.icon is not None else 0
        return max(MIN_TILE_WIDTH, cx + 1 + self._get_label(tile).get_width() + TEXT_PAD)

    def _get_chip(self, tile: Tile, width: int) -> pygame.Surface:
        key = (tile, width)
        chip = self._chip_cache.get(key)
        if chip is None:
            chip = self._render_chip(tile, width)
            self._chip_cache[key] = chip
        return chip

    def _render_chip(self, tile: Tile, width: int) -> pygame.Surface:
        alert = self._anims[tile].alert
        bg = tile.color_bg_alert if alert and tile.color_bg_alert else tile.color_bg
        icon_bg = (
            tile.color_icon_bg_alert if alert and tile.color_icon_bg_alert else tile.color_icon_bg
        )
        r = self.radius
        surf = pygame.Surface((width, TILE_HEIGHT), pygame.SRCALPHA)
        pygame.draw.rect(surf, pygame.Color(*bg), surf.get_rect(), border_radius=r)

        cx = 0
        if tile.icon is not None:
            pygame.draw.rect(
                surf,
                pygame.Color(*icon_bg),
                pygame.Rect(0, 0, ICON_WIDTH, TILE_HEIGHT),
                border_top_left_radius=r,
                border_bottom_left_radius=r,
            )
            glyph = render_icon(
                ICON_WIDTH,
                TILE_HEIGHT,
                tile.icon,
                pygame.Color(0, 0, 0, 0),
                pygame.Color(*tile.color_icon_fg),
                color_outline=pygame.Color(0, 0, 0, 255),
            )
            surf.blit(glyph, (0, ICON_Y_OFFSET))
            cx = ICON_WIDTH

        label = self._get_label(tile)
        surf.blit(label, (cx + 1, (TILE_HEIGHT - label.get_height()) // 2))
        return surf

    def _pulse(self) -> float:
        wave = 0.5 + 0.5 * math.cos(2 * math.pi * self._time / PULSE_PERIOD)
        return PULSE_MIN + (1.0 - PULSE_MIN) * wave

    def _draw_flash(self, surface: pygame.Surface, x: int, y: int, w: int, amount: float) -> None:
        v = int(FLASH_PEAK * amount)
        overlay = pygame.Surface((w, TILE_HEIGHT))
        overlay.fill((0, 0, 0))
        pygame.draw.rect(overlay, (v, v, v), overlay.get_rect(), border_radius=self.radius)
        surface.blit(overlay, (x, y), special_flags=pygame.BLEND_RGB_ADD)

    def _render(self, surface: pygame.Surface) -> None:
        row_h = self.row_height
        pulse = self._pulse()
        x = 0.0
        first = True
        for g in self._groups:
            if g.width < 0.5:
                continue
            if not first:
                x += self.gap
            first = False
            if not g.present:  # emptied group still shrinking out of the way
                x += g.width
                continue
            gx = int(round(x))
            gh = self._group_height(g)
            chip_w = g.target_width or int(round(g.width))
            surface.set_clip(pygame.Rect(gx, 0, int(round(g.width)), gh))

            paging = len(g.present) > self.max_rows
            total = math.ceil(len(g.present) / self.max_rows) * self.max_rows * row_h
            for tile in g.present:
                a = self._anims[tile]
                appear = a.appear
                alpha = appear * (pulse if a.alert else 1.0)
                dy = -(1.0 - appear) * SLIDE_PX
                if paging:
                    base = (a.row_y - g.scroll) % total
                    ys = (base, base - total)
                else:
                    ys = (a.row_y,)
                chip = self._get_chip(tile, chip_w)
                chip.set_alpha(int(255 * alpha))
                for yy in ys:
                    py = int(round(yy + dy))
                    if py >= gh or py + TILE_HEIGHT <= 0:
                        continue
                    surface.blit(chip, (gx, py))
                    if a.flash > 0.0:
                        self._draw_flash(surface, gx, py, chip_w, a.flash * appear)
            x += g.width
        surface.set_clip(None)
