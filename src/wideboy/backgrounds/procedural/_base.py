from __future__ import annotations

import numpy as np

from ...render.palette import Palette


class Effect:
    name: str = ""
    default_palette: str = "neon"
    tags: tuple[str, ...] = ()
    # Effect time (s) scripts/capture_effects.py screenshots at; None = its default
    capture_at: float | None = None
    # Whole-frame screen shake on impacts; set for every effect by set_shake()
    shake_enabled: bool = False
    # Whole-frame flashes (explosions, jumps, lightning); set by set_flash()
    flash_enabled: bool = False

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        raise NotImplementedError
