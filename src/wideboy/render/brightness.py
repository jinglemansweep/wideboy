from __future__ import annotations


def _clamp(level: float) -> float:
    return max(0.0, min(1.0, float(level)))


class BrightnessManager:
    """Background and foreground (widget) brightness levels, 0.0-1.0."""

    def __init__(self, background: float = 1.0, foreground: float = 1.0) -> None:
        self._bg_level = _clamp(background)
        self._fg_level = _clamp(foreground)

    @property
    def background_level(self) -> float:
        return self._bg_level

    @property
    def foreground_level(self) -> float:
        return self._fg_level

    def set_background(self, level: float) -> None:
        self._bg_level = _clamp(level)

    def set_foreground(self, level: float) -> None:
        self._fg_level = _clamp(level)
