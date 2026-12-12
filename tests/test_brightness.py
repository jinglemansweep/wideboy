from __future__ import annotations

from wideboy.render.brightness import BrightnessManager


def test_brightness_initial_values():
    mgr = BrightnessManager(background=0.5, foreground=0.7)
    assert mgr.background_level == 0.5
    assert mgr.foreground_level == 0.7


def test_brightness_defaults():
    mgr = BrightnessManager()
    assert mgr.background_level == 1.0
    assert mgr.foreground_level == 1.0


def test_set_levels():
    mgr = BrightnessManager()
    mgr.set_background(0.3)
    mgr.set_foreground(0.6)
    assert abs(mgr.background_level - 0.3) < 0.01
    assert abs(mgr.foreground_level - 0.6) < 0.01


def test_levels_clamp():
    mgr = BrightnessManager(background=2.0)
    assert mgr.background_level == 1.0
    mgr.set_background(-0.5)
    assert mgr.background_level == 0.0
    mgr.set_foreground(1.5)
    assert mgr.foreground_level == 1.0
