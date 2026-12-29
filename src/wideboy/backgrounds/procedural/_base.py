from __future__ import annotations

import math
import time

import numpy as np

from ...render.palette import Palette


class Effect:
    name: str = ""
    default_palette: str = "neon"
    tags: tuple[str, ...] = ()
    # Effect time (s) scripts/capture_effects.py screenshots at; None = its default
    capture_at: float | None = None
    # Local wall-clock time (ISO, e.g. "2026-12-31T23:59:55") the screenshot shows,
    # for effects that read ``now``; None = the clock is not frozen
    capture_wall_time: str | None = None
    # Wall clock (epoch seconds) for effects that show real time. Screenshots and
    # tests replace it on the instance.
    now = staticmethod(time.time)
    # Whole-frame screen shake on impacts; set for every effect by set_shake()
    shake_enabled: bool = False
    # Whole-frame flashes (explosions, jumps, lightning); set by set_flash()
    flash_enabled: bool = False
    # Effect time of the previous frame, for _steps(); None = first frame
    _last_t: float | None = None

    # Longest single simulation step, and the most time one frame may advance
    # (so a stalled frame doesn't fast-forward a whole simulation).
    MAX_STEP = 0.1
    MAX_FRAME = 0.5

    def _steps(self, t: float, max_step: float | None = None) -> list[float]:
        """Simulation steps that bring a stateful effect from the last frame to ``t``.

        The first frame, or time running backwards (the effect was restarted),
        gives one 1/30 s step. Otherwise the elapsed time (capped at
        ``MAX_FRAME``) is split into equal steps of at most ``max_step``, so
        high speeds advance the simulation rather than being clamped.
        """
        last, self._last_t = self._last_t, t
        if last is None or t < last:
            return [1 / 30]
        elapsed = min(t - last, self.MAX_FRAME)
        if elapsed <= 0:
            return []
        n = math.ceil(elapsed / (max_step or self.MAX_STEP) - 1e-9)
        return [elapsed / n] * n

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        raise NotImplementedError
