from __future__ import annotations

import abc
from typing import Any

import pygame


class Background(abc.ABC):
    """Base background.

    The control methods below are the runtime API used by the display
    controller (and so by MQTT). Backgrounds that don't support a control keep
    the defaults: ``None`` ("auto"/"all") is always accepted, anything else is
    rejected by returning ``False``.
    """

    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        self.settings = settings or {}

    def update(self, dt: float) -> None:
        pass

    @abc.abstractmethod
    def render(self, surface: pygame.Surface) -> None: ...

    # -- runtime controls --------------------------------------------------

    def effect_names(self) -> list[str]:
        """Effects that ``set_effect`` accepts."""
        return []

    def effect_tags(self) -> set[str]:
        """Tags that ``set_tag`` accepts."""
        return set()

    @property
    def current_effect(self) -> str | None:
        """The effect on screen right now, if this is an effect background."""
        return None

    @property
    def locked_effect(self) -> str | None:
        """The effect pinned by ``set_effect``, or ``None`` when rotating."""
        return None

    def set_effect(self, name: str | None) -> bool:
        return name is None

    def set_tag(self, tag: str | None) -> bool:
        return tag is None

    def set_occasions(self, gated: set[str], enabled: set[str]) -> bool:
        """Restrict rotation by occasion tags.

        An effect carrying any ``gated`` tag rotates only if one of its gated
        tags is in ``enabled``. Returns ``False`` (changing nothing) if that
        would leave nothing to show. Non-rotating backgrounds ignore it.
        """
        return True

    def set_palette(self, name: str | None) -> bool:
        return name is None

    def set_speed(self, speed: float) -> None:
        pass

    def set_interval(self, seconds: float) -> None:
        """Seconds between rotations; only rotating backgrounds use it."""

    def set_shake(self, on: bool) -> None:
        """Allow screen shake; only procedural effects use it."""

    def set_flash(self, on: bool) -> None:
        """Allow full-screen flashes; only procedural effects use them."""
