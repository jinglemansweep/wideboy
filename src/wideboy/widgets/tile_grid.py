from __future__ import annotations

import functools
import inspect
import logging
import math
import re
from datetime import date, datetime
from typing import Any

import pygame

from ..core.anchor import resolve_position
from ..core.layer import Layer
from ..render.anim import approach, ease_out_cubic
from ..render.icons import render_icon
from ..render.text import render_text

logger = logging.getLogger(__name__)

TILE_HEIGHT = 13
ICON_WIDTH = 15
ICON_Y_OFFSET = 1  # glyphs sit high in the font; nudge to look centred
LABEL_Y_OFFSET = -1  # text sits low in the font; nudge up to look centred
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

TILE_GRID_DEFAULTS: dict[str, Any] = {
    "max_rows": 3,
    "max_width": 512,
    "marker_width": 3,
    "page_seconds": 6.0,
    "gap": 1,
    "radius": 3,
    "animation_seconds": 0.4,
}

DEFAULT_GROUP_COLOR = (100, 100, 100, 255)

NOT_APPLICABLE = "N/A"
_DEFAULT_TEMPLATE = "{value}"
_UNDEFINED_STATES = {"unavailable", "unknown", "none", ""}
_TRUTHY_STATES = {"on", "true", "yes", "open", "home"}
_FALSY_STATES = {"off", "false", "no", "closed", "not_home"}
_VISIBLE_WHEN = ("always", "defined", "on", "off", "below", "above", "days_until")
_NEEDS_THRESHOLD = ("below", "above", "days_until")
_GROUP_KEYS = {"tiles", "color"}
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


class Tile:
    def __init__(
        self,
        entity_id: str,
        icon: int | None = None,
        label: str | None = None,
        label_template: str = _DEFAULT_TEMPLATE,
        label_attribute: str | None = None,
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
        self.label_attribute = label_attribute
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
        """Build a tile from scene settings. Raises ValueError on a bad key or value."""
        where = f"tile {d.get('entity_id', '?')!r}"
        valid = set(inspect.signature(cls).parameters)
        unknown = set(d) - valid
        if unknown:
            raise ValueError(
                f"{where}: unknown key(s) {', '.join(sorted(unknown))} "
                f"(valid: {', '.join(sorted(valid))})"
            )
        if "entity_id" not in d:
            raise ValueError(f"{where}: entity_id is required")
        mode = d.get("visible_when", "always")
        if mode not in _VISIBLE_WHEN:
            raise ValueError(
                f"{where}: visible_when {mode!r} is not one of {', '.join(_VISIBLE_WHEN)}"
            )
        if mode in _NEEDS_THRESHOLD and d.get("threshold") is None:
            raise ValueError(f"{where}: visible_when {mode!r} needs a threshold")
        return cls(**d)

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

    def _attribute_label(self, raw_state: str | None, label_raw: str | None) -> str:
        """Label from ``label_attribute``; ``days_until`` tiles also get ``{days}``."""
        if label_raw is None:
            return NOT_APPLICABLE
        fields: dict[str, Any] = {"value": label_raw}
        if self.visible_when == "days_until":
            when = _parse_when(raw_state)
            if when is not None:
                days = _days_until(when)
                fields["days"] = abs(days)
                fields["until"] = days
        try:
            return self.label_template.format(**fields)
        except Exception:
            return label_raw

    def _days_label(self, days: int) -> str:
        if self.label_template == _DEFAULT_TEMPLATE:
            if days == 0:
                return "Today"
            return f"{days}d" if days > 0 else f"{-days}d ago"
        try:
            return self.label_template.format(value=days, days=abs(days))
        except Exception:
            return str(days)

    def label_text(self, raw_state: str | None, label_raw: str | None = None) -> str:
        if self.label is not None:
            return self.label
        if self.label_attribute is not None:
            return self._attribute_label(raw_state, label_raw)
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


class TileGroup:
    """A run of tiles laid out side by side, led by a coloured marker block."""

    def __init__(self, tiles: list[Tile], color: tuple[int, ...] = DEFAULT_GROUP_COLOR) -> None:
        self.tiles = tiles
        self.color = tuple(color)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> TileGroup:
        unknown = set(d) - _GROUP_KEYS
        if unknown:
            raise ValueError(
                f"tile group: unknown key(s) {', '.join(sorted(unknown))} (valid: color, tiles)"
            )
        tiles = [Tile.from_dict(t) for t in d.get("tiles", [])]
        return cls(tiles=tiles, color=tuple(d.get("color", DEFAULT_GROUP_COLOR)))


class _TileAnim:
    """Animation state for one tile.

    ``span`` is the horizontal room the tile takes, including its trailing gap;
    it eases between 0 and full width as the tile comes and goes so neighbours
    glide open or closed.
    """

    __slots__ = ("visible", "alert", "text", "progress", "x", "y", "span", "placed", "flash")

    def __init__(self) -> None:
        self.visible = False
        self.alert = False
        self.text: str | None = None
        self.progress = 0.0  # 0 = hidden, 1 = fully shown (linear; eased on use)
        self.x = 0.0
        self.y = 0.0
        self.span = 0.0
        self.placed = False
        self.flash = 0.0

    @property
    def appear(self) -> float:
        return ease_out_cubic(self.progress)

    @property
    def present(self) -> bool:
        return self.visible or self.progress > 0.0


class _Marker:
    """Animated position of a group's marker block (one per row the group spans)."""

    __slots__ = ("x", "y", "span")

    def __init__(self, x: float, y: float) -> None:
        self.x = x
        self.y = y
        self.span = 0.0


class _GroupAnim:
    """Animation state for one group of tiles."""

    __slots__ = ("present", "markers", "alpha")

    def __init__(self) -> None:
        self.present: list[Tile] = []
        self.markers: list[_Marker] = []
        self.alpha = 0.0


# (x, y, span) layout targets, x relative to the anchor point.
_Target = tuple[float, float, float]


class TileGridWidget(Layer):
    """Home Assistant entity tiles, laid out as compact, animated groups.

    Each group is a horizontal run of tiles led by a coloured marker block.
    Groups fill rows left to right up to ``max_width``; a group that doesn't
    fit on the current row moves whole to the next one (a group wider than
    ``max_width`` on its own wraps onto continuation rows). Rows are aligned
    to the widget's anchor. Groups with nothing to show collapse away. When
    there are more rows than ``max_rows`` the rows page through on a vertical
    carousel.
    """

    def __init__(
        self,
        groups: list[TileGroup],
        position: tuple[int, int] = (0, 0),
        z_order: int = 10,
        max_rows: int = TILE_GRID_DEFAULTS["max_rows"],
        max_width: int = TILE_GRID_DEFAULTS["max_width"],
        marker_width: int = TILE_GRID_DEFAULTS["marker_width"],
        page_seconds: float = TILE_GRID_DEFAULTS["page_seconds"],
        gap: int = TILE_GRID_DEFAULTS["gap"],
        radius: int = TILE_GRID_DEFAULTS["radius"],
        animation_seconds: float = TILE_GRID_DEFAULTS["animation_seconds"],
    ) -> None:
        super().__init__(position=position, z_order=z_order)
        self.groups = groups
        self.max_rows = max(1, int(max_rows))
        self.max_width = max(1, int(max_width))
        self.marker_width = max(0, int(marker_width))
        self.page_seconds = max(0.5, float(page_seconds))
        self.gap = max(0, int(gap))
        self.radius = max(0, int(radius))
        self.animation_seconds = max(0.0, float(animation_seconds))

        self.ha_state: dict[str, dict[str, Any]] = {}
        self._anims: dict[Tile, _TileAnim] = {t: _TileAnim() for t in self.all_tiles}
        self._groups = [_GroupAnim() for _ in groups]
        self._label_cache: dict[Tile, pygame.Surface] = {}
        self._chip_cache: dict[tuple[Tile, int], pygame.Surface] = {}
        self._needs_check = True
        self._since_check = 0.0
        self._time = 0.0
        self._rows = 0
        self._scroll = 0.0
        self._scroll_target = 0.0
        self._page_timer = 0.0
        self._origin = 0  # anchor-relative x of the surface's left edge
        self._size = (0, 0)
        self._anchor: tuple[str, tuple[int, int], int, int] | None = None

    # -- geometry ----------------------------------------------------------

    @property
    def all_tiles(self) -> list[Tile]:
        return [t for g in self.groups for t in g.tiles]

    @property
    def row_height(self) -> int:
        return TILE_HEIGHT + self.gap

    @property
    def content_size(self) -> tuple[int, int]:
        return self._size

    @property
    def _align(self) -> str:
        if self._anchor is None:
            return "left"
        horizontal = self._anchor[0].partition("-")[2]
        return horizontal if horizontal in ("center", "right") else "left"

    @property
    def _visible_rows(self) -> int:
        return min(self._rows, self.max_rows)

    @property
    def _paging(self) -> bool:
        return self._rows > self.max_rows

    @property
    def _paged_height(self) -> int:
        return math.ceil(self._rows / self.max_rows) * self.max_rows * self.row_height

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
        # Layout x is relative to the anchor point (content width 0 resolves to it).
        ax, _ = resolve_position(offset, anchor, cw, ch, 0, 0)
        _, y = resolve_position(offset, anchor, cw, ch, *self._size)
        self.position = (ax + self._origin, y)

    def _pack(self) -> tuple[dict[Tile, _Target], list[list[_Target]], int]:
        """Target layout: tile targets, marker targets per group, and row count.

        Packs on target spans (not animated ones) so wrapping doesn't flicker
        mid-animation. Tiles on their way out have zero span.
        """
        gap, limit = self.gap, self.max_width
        rows: list[tuple[list[tuple[Any, float, float]], float]] = []
        items: list[tuple[Any, float, float]] = []  # (key, x within row, span)
        used = 0.0  # includes the trailing gap

        def break_row() -> None:
            nonlocal items, used
            rows.append((items, used))
            items, used = [], 0.0

        for gi, g in enumerate(self._groups):
            if not g.present:
                continue
            spans = [
                self._natural_width(t) + gap if self._anims[t].visible else 0.0 for t in g.present
            ]
            mspan = float(self.marker_width + gap) if any(spans) else 0.0
            if used > 0 and used + mspan + sum(spans) - gap > limit:
                break_row()
            items.append((("m", gi), used, mspan))
            used += mspan
            row_start = used
            for tile, span in zip(g.present, spans):
                if span and used > row_start and used + span - gap > limit:
                    break_row()  # group wider than a row: continue it below
                    items.append((("m", gi), used, mspan))
                    used += mspan
                    row_start = used
                items.append((tile, used, span))
                used += span
        if items:
            break_row()

        tiles: dict[Tile, _Target] = {}
        markers: list[list[_Target]] = [[] for _ in self._groups]
        align = self._align
        for r, (row, used) in enumerate(rows):
            width = max(0.0, used - gap)
            if align == "center":
                start = -float(math.ceil(width / 2))
            elif align == "right":
                start = -width
            else:
                start = 0.0
            y = float(r * self.row_height)
            for key, x, span in row:
                target = (start + x, y, span)
                if isinstance(key, Tile):
                    tiles[key] = target
                else:
                    markers[key[1]].append(target)
        return tiles, markers, len(rows)

    def _extents(self) -> tuple[int, int]:
        """Anchor-relative left and right edges of everything drawn."""
        gap = self.gap
        lo, hi = math.inf, -math.inf
        for g in self._groups:
            boxes = [(m.x, m.span) for m in g.markers]
            boxes += [(self._anims[t].x, self._anims[t].span) for t in g.present]
            for x, span in boxes:
                if span - gap <= 0:
                    continue
                lo = min(lo, x)
                hi = max(hi, x + span - gap)
        if lo > hi:
            return (0, 0)
        return (math.floor(lo), math.ceil(hi))

    def _layout_size(self) -> tuple[int, tuple[int, int]]:
        lo, hi = self._extents()
        rows = self._visible_rows
        h = rows * self.row_height - self.gap if rows else 0
        return lo, (hi - lo, h)

    # -- state -------------------------------------------------------------

    def set_state(self, state: dict[str, dict[str, Any]]) -> None:
        for eid in {t.entity_id for t in self.all_tiles}:
            new = state.get(eid, {})
            if new != self.ha_state.get(eid, {}):
                self.ha_state[eid] = new
                self._needs_check = True

    def _get_raw_state(self, tile: Tile) -> str | None:
        return self._get_attr(tile, tile.visible_attribute)

    def _get_label_raw(self, tile: Tile) -> str | None:
        if tile.label_attribute is None:
            return None
        return self._get_attr(tile, tile.label_attribute)

    def _get_attr(self, tile: Tile, attribute: str) -> str | None:
        """A state key or entity attribute as text; undefined states give None."""
        entity_data = self.ha_state.get(tile.entity_id, {})
        raw = None
        if isinstance(entity_data, dict):
            raw = entity_data.get(attribute)
            attrs = entity_data.get("attributes")
            if raw is None and isinstance(attrs, dict):
                raw = attrs.get(attribute)
        if raw is None:
            return None
        raw = str(raw)
        return None if raw.lower() in _UNDEFINED_STATES else raw

    def _refresh_states(self) -> None:
        for tile, anim in self._anims.items():
            raw = self._get_raw_state(tile)
            visible = tile.is_visible(raw)
            alert = tile.is_alert(raw)
            text = tile.label_text(raw, self._get_label_raw(tile))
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

        origin, size = self._layout_size()
        if size != self._size or origin != self._origin:
            self._size, self._origin = size, origin
            self._reposition()
            busy = True
        if busy:
            self.mark_dirty()

    def _step(self, dt: float) -> bool:
        busy = False
        dur = self.animation_seconds
        for group, g in zip(self.groups, self._groups):
            present: list[Tile] = []
            for tile in group.tiles:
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
                    a.span = 0.0
            g.present = present
            g.alpha = max((self._anims[t].appear for t in present), default=0.0)

        tile_targets, marker_targets, rows = self._pack()

        for tile, (tx, ty, tspan) in tile_targets.items():
            a = self._anims[tile]
            if not a.placed:
                a.x, a.y, a.placed = tx, ty, True
            busy |= self._glide(a, tx, ty, tspan, dt)

        for g, targets in zip(self._groups, marker_targets):
            del g.markers[len(targets) :]
            for i, (tx, ty, tspan) in enumerate(targets):
                if i == len(g.markers):
                    g.markers.append(_Marker(tx, ty))
                busy |= self._glide(g.markers[i], tx, ty, tspan, dt)

        busy |= self._page(rows, dt)
        return busy

    def _glide(self, obj: _TileAnim | _Marker, x: float, y: float, span: float, dt: float) -> bool:
        dur = self.animation_seconds
        moved = False
        if obj.x != x:
            obj.x = approach(obj.x, x, dt, dur)
            moved = True
        if obj.y != y:
            obj.y = approach(obj.y, y, dt, dur)
            moved = True
        if obj.span != span:
            obj.span = approach(obj.span, span, dt, dur)
            moved = True
        return moved

    def _page(self, rows: int, dt: float) -> bool:
        if rows != self._rows:
            self._rows = rows
            self._scroll = self._scroll_target = self._page_timer = 0.0
        if not self._paging:
            return False
        busy = False
        page_h = self.max_rows * self.row_height
        total = self._paged_height
        self._page_timer += dt
        if self._page_timer >= self.page_seconds:
            self._page_timer -= self.page_seconds
            self._scroll_target += page_h
        if self._scroll != self._scroll_target:
            self._scroll = approach(
                self._scroll, self._scroll_target, dt, self.animation_seconds * 1.5
            )
            busy = True
        if self._scroll >= total and self._scroll_target >= total:
            self._scroll -= total
            self._scroll_target -= total
        return busy

    # -- rendering ---------------------------------------------------------

    def _get_label(self, tile: Tile) -> pygame.Surface:
        surf = self._label_cache.get(tile)
        if surf is not None:
            return surf
        text = self._anims[tile].text
        if text is None:
            text = tile.label_text(self._get_raw_state(tile), self._get_label_raw(tile))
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
        surf.blit(label, (cx + 1, (TILE_HEIGHT - label.get_height()) // 2 + LABEL_Y_OFFSET))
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

    def _screen_ys(self, y: float) -> tuple[float, ...]:
        """Where a row at layout ``y`` lands on the carousel (twice near the wrap)."""
        if not self._paging:
            return (y,)
        total = self._paged_height
        base = (y - self._scroll) % total
        return (base, base - total)

    def _render(self, surface: pygame.Surface) -> None:
        gap = self.gap
        pulse = self._pulse()
        view = surface.get_rect()
        for group, g in zip(self.groups, self._groups):
            if not g.present:
                continue
            surface.set_clip(None)  # tiles below clip to their slot
            mdy = -(1.0 - g.alpha) * SLIDE_PX
            for m in g.markers:
                w = min(self.marker_width, int(round(m.span - gap)))
                if w < 1:
                    continue
                block = pygame.Surface((w, TILE_HEIGHT), pygame.SRCALPHA)
                pygame.draw.rect(
                    block,
                    pygame.Color(*group.color),
                    block.get_rect(),
                    border_radius=min(1, w // 2),
                )
                block.set_alpha(int(255 * g.alpha))
                px = int(round(m.x)) - self._origin
                for yy in self._screen_ys(m.y):
                    py = int(round(yy + mdy))
                    if py < view.height and py + TILE_HEIGHT > 0:
                        surface.blit(block, (px, py))

            for tile in g.present:
                a = self._anims[tile]
                slot = int(round(a.span - gap))
                if slot < 1:
                    continue
                appear = a.appear
                alpha = appear * (pulse if a.alert else 1.0)
                dy = -(1.0 - appear) * SLIDE_PX
                chip = self._get_chip(tile, self._natural_width(tile))
                chip.set_alpha(int(255 * alpha))
                px = int(round(a.x)) - self._origin
                for yy in self._screen_ys(a.y):
                    py = int(round(yy + dy))
                    if py >= view.height or py + TILE_HEIGHT <= 0:
                        continue
                    surface.set_clip(pygame.Rect(px, py, slot, TILE_HEIGHT).clip(view))
                    surface.blit(chip, (px, py))
                    if a.flash > 0.0:
                        self._draw_flash(surface, px, py, slot, a.flash * appear)
        surface.set_clip(None)
