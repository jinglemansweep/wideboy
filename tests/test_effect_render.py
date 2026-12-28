"""Render every effect for a few frames: shape, dtype and robustness."""

from __future__ import annotations

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import numpy as np
import pytest

from wideboy.backgrounds.procedural import EFFECTS, Effect, set_flash, set_shake
from wideboy.render.palette import Palette

FRAMES = 10


@pytest.fixture
def toggles():
    yield
    set_flash(False)
    set_shake(False)


def _run(effect: Effect, w: int, h: int, speed: float = 1.0) -> None:
    palette = Palette()
    t = 0.0
    for _ in range(FRAMES):
        frame = effect(t, w, h, palette)
        assert frame.shape == (h, w, 3)
        assert frame.dtype == np.uint8
        t += speed / 30
    # Time going backwards (the effect was switched back to) must not break it.
    frame = effect(0.0, w, h, palette)
    assert frame.shape == (h, w, 3)


@pytest.mark.parametrize("name", sorted(EFFECTS))
@pytest.mark.parametrize("whole_frame", [False, True], ids=["plain", "flash+shake"])
def test_effect_renders(name, whole_frame, toggles):
    set_flash(whole_frame)
    set_shake(whole_frame)
    _run(EFFECTS[name], 768, 64, speed=5.0 if whole_frame else 1.0)


@pytest.mark.parametrize("name", sorted(EFFECTS))
def test_effect_renders_small_canvas(name):
    _run(EFFECTS[name], 384, 32)


class _Probe(Effect):
    pass


def test_steps_first_frame_and_restart():
    e = _Probe()
    assert e._steps(5.0) == [pytest.approx(1 / 30)]
    assert e._steps(5.0) == []
    assert e._steps(1.0) == [pytest.approx(1 / 30)]  # went backwards


def test_steps_split_long_frames():
    e = _Probe()
    e._steps(0.0)
    assert e._steps(0.05) == [pytest.approx(0.05)]
    steps = e._steps(0.05 + 5 / 30)  # speed 5 at 30 fps
    assert len(steps) == 2
    assert sum(steps) == pytest.approx(5 / 30)
    assert all(s <= Effect.MAX_STEP for s in steps)


def test_steps_cap_and_max_step():
    e = _Probe()
    e._steps(0.0)
    assert sum(e._steps(10.0)) == pytest.approx(Effect.MAX_FRAME)
    steps = e._steps(10.1, max_step=0.05)
    assert len(steps) == 2
    assert sum(steps) == pytest.approx(0.1)
