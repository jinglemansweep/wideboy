from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any

import pygame

from .base import Background

logger = logging.getLogger(__name__)


def _name(bg: Background) -> str:
    return bg.current_effect or type(bg).__name__


class CompositeBackground(Background):
    """Rotates through child backgrounds every ``interval`` seconds with a crossfade.

    Rotation is aligned to the clock: the default of 60 s switches on the minute.

    Children can be restricted by a time-of-day condition, a tag filter and
    occasion switches.
    Palette and speed overrides apply to every child, so they survive rotation.
    """

    def __init__(
        self,
        backgrounds: list[Background],
        conditions: list[Any],
        settings: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(settings)
        self._backgrounds = backgrounds
        self._conditions = conditions
        self._current_index = 0
        self._interval = 60.0
        self._last_slot: int | None = None
        self._transition_duration = 1.0
        self._prev_index: int | None = None
        self._transition_elapsed = 0.0
        self._last_dt = 0.0
        self._locked = False
        self._tag_filter = ""
        # Per-child tag match for the current filter (True when unfiltered).
        self._tag_ok = [True] * len(backgrounds)
        # Per-child occasion match (False when all its occasion tags are off).
        self._occasion_ok = [True] * len(backgrounds)
        self._fade_surfaces: tuple[pygame.Surface, pygame.Surface] | None = None

    # -- selection ---------------------------------------------------------

    def _active_indices(self, now: datetime | None = None) -> list[int]:
        t = (now or datetime.now()).time()
        indices = [
            i
            for i, cond in enumerate(self._conditions)
            if self._tag_ok[i] and self._occasion_ok[i] and (cond is None or cond.matches(t))
        ]
        return indices or list(range(len(self._backgrounds)))

    def _switch_to(self, index: int, reason: str = "") -> None:
        if index == self._current_index:
            return
        self._prev_index = self._current_index
        self._current_index = index
        self._last_slot = self._slot()
        self._transition_elapsed = 0.0
        suffix = f" ({reason})" if reason else ""
        logger.info("Background -> %s%s", _name(self._backgrounds[index]), suffix)

    # -- runtime controls --------------------------------------------------

    def effect_names(self) -> list[str]:
        names = {bg.current_effect for bg in self._backgrounds if bg.current_effect}
        return sorted(names)

    def effect_tags(self) -> set[str]:
        tags: set[str] = set()
        for bg in self._backgrounds:
            tags |= bg.effect_tags()
        return tags

    @property
    def current_effect(self) -> str | None:
        if not self._backgrounds:
            return None
        return self._backgrounds[self._current_index].current_effect

    @property
    def locked_effect(self) -> str | None:
        return self.current_effect if self._locked else None

    @property
    def locked(self) -> bool:
        return self._locked

    @property
    def tag_filter(self) -> str:
        return self._tag_filter

    def set_effect(self, name: str | None) -> bool:
        if name is None:
            if self._locked:
                self._locked = False
                self._last_slot = self._slot()
                logger.info("Effect unlocked")
            return True
        for i, bg in enumerate(self._backgrounds):
            if bg.current_effect == name:
                self._switch_to(i, "locked")
                self._locked = True
                return True
        return False

    def lock_effect(self, name: str) -> bool:
        return self.set_effect(name)

    def unlock(self) -> None:
        self.set_effect(None)

    def set_tag(self, tag: str | None) -> bool:
        if tag:
            tag_ok = [tag in bg.effect_tags() for bg in self._backgrounds]
            if not any(t and o for t, o in zip(tag_ok, self._occasion_ok, strict=True)):
                return False
        else:
            tag_ok = [True] * len(self._backgrounds)
        self._tag_filter = tag or ""
        self._tag_ok = tag_ok
        self._locked = False
        active = self._active_indices()
        if self._current_index not in active:
            self._switch_to(active[0], "tag")
        logger.info("Tag filter: %s", tag or "(all)")
        return True

    def set_occasions(self, gated: set[str], enabled: set[str]) -> bool:
        occasion_ok = []
        for bg in self._backgrounds:
            occasions = bg.effect_tags() & gated
            occasion_ok.append(not occasions or bool(occasions & enabled))
        if not any(t and o for t, o in zip(self._tag_ok, occasion_ok, strict=True)):
            return False
        self._occasion_ok = occasion_ok
        if not self._locked:
            active = self._active_indices()
            if self._current_index not in active:
                self._switch_to(active[0], "occasion")
        logger.info("Occasions on: %s", ", ".join(sorted(enabled & gated)) or "(none)")
        return True

    def set_palette(self, name: str | None) -> bool:
        ok = False
        for bg in self._backgrounds:
            ok = bg.set_palette(name) or ok
        return ok or name is None

    def set_speed(self, speed: float) -> None:
        for bg in self._backgrounds:
            bg.set_speed(speed)

    def set_shake(self, on: bool) -> None:
        for bg in self._backgrounds:
            bg.set_shake(on)

    def set_flash(self, on: bool) -> None:
        for bg in self._backgrounds:
            bg.set_flash(on)

    def set_interval(self, seconds: float) -> None:
        self._interval = max(1.0, float(seconds))
        self._last_slot = self._slot()

    def _slot(self, now: float | None = None) -> int:
        """Index of the current rotation period, counted from the epoch."""
        return int((time.time() if now is None else now) // self._interval)

    # -- frame -------------------------------------------------------------

    def update(self, dt: float) -> None:
        if not self._backgrounds:
            return

        self._last_dt = dt

        if self._prev_index is not None:
            self._backgrounds[self._prev_index].update(dt)

        if not self._locked:
            active = self._active_indices()
            slot = self._slot()
            if self._current_index not in active:
                self._switch_to(active[0])
            elif self._last_slot is None:
                self._last_slot = slot
            elif slot != self._last_slot:
                pos = active.index(self._current_index)
                self._switch_to(active[(pos + 1) % len(active)])
                self._last_slot = slot

        self._backgrounds[self._current_index].update(dt)

    def _get_fade_surfaces(self, size: tuple[int, int]) -> tuple[pygame.Surface, pygame.Surface]:
        if self._fade_surfaces is None or self._fade_surfaces[0].get_size() != size:
            self._fade_surfaces = (pygame.Surface(size), pygame.Surface(size))
        return self._fade_surfaces

    def render(self, surface: pygame.Surface) -> None:
        if not self._backgrounds:
            return

        if self._prev_index is not None and self._transition_elapsed < self._transition_duration:
            alpha = min(self._transition_elapsed / self._transition_duration, 1.0)
            prev_surface, curr_surface = self._get_fade_surfaces(surface.get_size())

            prev_surface.fill((0, 0, 0))
            self._backgrounds[self._prev_index].render(prev_surface)
            prev_surface.set_alpha(int(255 * (1.0 - alpha)))
            surface.blit(prev_surface, (0, 0))

            curr_surface.fill((0, 0, 0))
            self._backgrounds[self._current_index].render(curr_surface)
            curr_surface.set_alpha(int(255 * alpha))
            surface.blit(curr_surface, (0, 0))

            self._transition_elapsed += self._last_dt
        else:
            self._prev_index = None
            self._backgrounds[self._current_index].render(surface)
