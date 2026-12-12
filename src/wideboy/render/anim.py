from __future__ import annotations

import math

SETTLE_EPS = 0.25


def ease_out_cubic(p: float) -> float:
    return 1.0 - (1.0 - p) ** 3


def approach(current: float, target: float, dt: float, duration: float) -> float:
    """Ease ``current`` towards ``target``, settling in roughly ``duration`` seconds."""
    if duration <= 0:
        return target
    v = current + (target - current) * (1.0 - math.exp(-dt * 5.0 / duration))
    return target if abs(target - v) < SETTLE_EPS else v
