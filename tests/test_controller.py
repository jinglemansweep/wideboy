from __future__ import annotations

import pytest
from conftest import ROOT
from conftest import make_controller as _controller

from wideboy.config import Settings
from wideboy.core.controller import DisplayController


def test_startup_defaults_applied(scenes):
    ctrl = _controller(scenes, tag="festive", palette="ocean", speed=2.0, brightness=40)
    bg = ctrl.state.background
    assert bg.tag_filter == "festive"
    assert all(child.get_palette() == "ocean" for child in bg._backgrounds)
    assert ctrl.state.brightness.background_level == pytest.approx(0.4)
    assert ctrl.snapshot()["tag"] == "festive"


def test_invalid_startup_scene_fails(scenes):
    with pytest.raises(ValueError, match="nope"):
        _controller(scenes, scene="nope")


def test_invalid_startup_tag_falls_back(scenes):
    ctrl = _controller(scenes, tag="no-such-tag")
    assert ctrl.controls.tag == "all"


def test_tag_resets_effect(scenes):
    ctrl = _controller(scenes)
    assert ctrl.apply("effect", "tetris") == {"effect"}
    assert ctrl.state.background.locked_effect == "tetris"
    assert ctrl.apply("tag", "festive") == {"tag", "effect"}
    assert ctrl.controls.effect == "auto"
    assert ctrl.state.background.locked_effect is None


def test_invalid_values_rejected(scenes):
    ctrl = _controller(scenes)
    before = ctrl.snapshot()
    assert ctrl.apply("effect", "no-such-effect") == set()
    assert ctrl.apply("tag", "no-such-tag") == set()
    assert ctrl.apply("palette", "no-such-palette") == set()
    assert ctrl.apply("scene", "../secrets") == set()
    assert ctrl.apply("speed", "fast") == set()
    assert ctrl.apply("bogus", 1) == set()
    assert ctrl.snapshot() == before


def test_unchanged_value_reports_nothing(scenes):
    ctrl = _controller(scenes)
    assert ctrl.apply("tag", "all") == set()
    assert ctrl.apply("brightness", ctrl.controls.brightness) == set()


def test_palette_and_speed_survive_rotation(scenes):
    ctrl = _controller(scenes)
    ctrl.apply("palette", "mono")
    ctrl.apply("speed", 3.0)
    bg = ctrl.state.background
    for child in bg._backgrounds:
        assert child.get_palette() == "mono"
        assert child._speed == 3.0
    ctrl.apply("palette", "auto")
    plasma = next(c for c in bg._backgrounds if c.current_effect == "plasma")
    assert plasma.get_palette() == "neon"


def test_speed_and_brightness_clamped(scenes):
    ctrl = _controller(scenes)
    ctrl.apply("speed", 99)
    assert ctrl.controls.speed == 5.0
    ctrl.apply("fg_brightness", 150)
    assert ctrl.controls.fg_brightness == 100


def test_power(scenes):
    ctrl = _controller(scenes)
    assert ctrl.apply("power", False) == {"power"}
    assert ctrl.state.power is False


def test_scene_switch_reapplies_controls_and_layout(scenes):
    settings = Settings(
        paths={"scenes": str(scenes), "palettes": str(ROOT / "palettes.yml")},
        defaults={"scene": "rotate"},
        layout={"clock_side": "left"},
    )
    ctrl = DisplayController(settings)
    ctrl.apply("palette", "ocean")
    ctrl.apply("tag", "festive")
    changed = ctrl.apply("scene", "single")
    # A single-effect scene can't filter by festive, so the tag falls back.
    assert changed == {"scene", "tag"}
    assert ctrl.controls.tag == "all"
    assert ctrl.state.background.get_palette() == "ocean"
    clock = ctrl.state.widgets[0]
    assert clock.position == (2, 0)  # still mirrored to the left


def test_broken_scene_keeps_current(scenes):
    ctrl = _controller(scenes)
    bg = ctrl.state.background
    assert ctrl.apply("scene", "broken") == set()
    assert ctrl.state.background is bg
    assert ctrl.controls.scene == "rotate"


def test_apply_many_orders_scene_first(scenes):
    ctrl = _controller(scenes)
    changed = ctrl.apply_many({"effect": "plasma", "scene": "single", "tag": "all"})
    assert ctrl.controls.scene == "single"
    assert ctrl.controls.effect == "plasma"
    assert {"scene", "effect"} <= changed


def test_notify(scenes):
    ctrl = _controller(scenes)
    ctrl.notify("hello", duration=5)
    n = ctrl.state.notification
    assert n["text"] == "hello"
    assert n["expire_time"] - n["received_at"] == pytest.approx(5)
    ctrl.state.notification = None
    ctrl.notify("   ")
    assert ctrl.state.notification is None
