from __future__ import annotations

import logging
import random
from enum import Enum
from pathlib import Path
from typing import Any

import pygame

from ..render.image import load_image
from .base import Background

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}


class Transition(Enum):
    NONE = "none"
    FADE = "fade"
    WIPE = "wipe"


class SlideshowBackground(Background):
    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        super().__init__(settings)
        s = settings or {}
        self.path = s.get("path", "assets/backgrounds")
        self.interval = float(s.get("interval", 60))
        self.transition = Transition(s.get("transition", "fade"))
        self.transition_seconds = max(0.0, float(s.get("transition_seconds", 1.5)))

        self._images: list[pygame.Surface] = []
        # Images scaled to the target size, built lazily and kept for reuse.
        self._scaled: dict[int, pygame.Surface] = {}
        self._scaled_size: tuple[int, int] | None = None
        self._current: int | None = None
        self._next: int | None = None
        self._elapsed = 0.0
        self._progress = 0.0  # 0..1 through the current transition
        self._load_images()

    def _load_images(self) -> None:
        p = Path(self.path)
        if not p.is_dir():
            logger.warning("Background directory not found: %s", self.path)
            return
        for f in sorted(p.iterdir()):
            if f.suffix.lower() in IMAGE_EXTENSIONS:
                try:
                    self._images.append(load_image(str(f)))
                except Exception:
                    logger.warning("Failed to load %s", f)
        if self._images:
            self._current = 0
        logger.info("Loaded %d background images from %s", len(self._images), self.path)

    def _get_scaled(self, index: int, size: tuple[int, int]) -> pygame.Surface:
        if size != self._scaled_size:
            self._scaled.clear()
            self._scaled_size = size
        surf = self._scaled.get(index)
        if surf is None:
            surf = pygame.transform.smoothscale(self._images[index], size)
            self._scaled[index] = surf
        return surf

    def update(self, dt: float) -> None:
        if not self._images:
            return
        if self._next is not None:
            duration = self.transition_seconds
            self._progress = 1.0 if duration <= 0 else self._progress + dt / duration
            if self._progress >= 1.0:
                self._current = self._next
                self._next = None
                self._progress = 0.0
            return
        self._elapsed += dt
        if self._elapsed >= self.interval:
            self._elapsed = 0.0
            if len(self._images) > 1:
                choices = [i for i in range(len(self._images)) if i != self._current]
                if self.transition == Transition.NONE:
                    self._current = random.choice(choices)
                else:
                    self._next = random.choice(choices)
                    self._progress = 0.0

    def render(self, surface: pygame.Surface) -> None:
        if self._current is None:
            return
        size = surface.get_size()
        surface.blit(self._get_scaled(self._current, size), (0, 0))
        if self._next is None:
            return
        nxt = self._get_scaled(self._next, size)
        if self.transition == Transition.WIPE:
            width = int(size[0] * self._progress)
            surface.blit(nxt, (0, 0), (0, 0, width, size[1]))
        else:
            nxt.set_alpha(int(255 * self._progress))
            surface.blit(nxt, (0, 0))
            nxt.set_alpha(None)
