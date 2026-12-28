from __future__ import annotations

import pytest
from conftest import ROOT
from conftest import make_controller as _controller

from wideboy.config import Settings
from wideboy.core.controller import DisplayController


def test_startup_defaults_applied(scenes):
    ctrl = _controller(scenes, tag="retro", palette="ocean", speed=2.0, brightness=40)
    bg = ctrl.state.background
    assert bg.tag_filter == "retro"
    assert all(child.get_palette() == "ocean" for child in bg._backgrounds)
    assert ctrl.state.brightness.background_level == pytest.approx(0.4)
    assert ctrl.snapshot()["tag"] == "retro"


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
    assert ctrl.apply("tag", "retro") == {"tag", "effect"}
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
    ctrl.apply("tag", "retro")
    changed = ctrl.apply("scene", "single")
    # A single-effect scene can't filter by retro, so the tag falls back.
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


# -- occasions ---------------------------------------------------------------

FESTIVE = {"santa", "snowflakes", "crackers", "presents"}


def _rotation(ctrl) -> set[str]:
    bg = ctrl.state.background
    return {bg._backgrounds[i].current_effect for i in bg._active_indices()}


def _occasion_controller(scenes, occasion_tags, **defaults) -> DisplayController:
    settings = Settings(
        paths={"scenes": str(scenes), "palettes": str(ROOT / "palettes.yml")},
        defaults={"scene": "rotate", **defaults},
        occasion_tags=occasion_tags,
    )
    return DisplayController(settings)


@pytest.fixture
def winter_tags():
    from wideboy.backgrounds.procedural import set_extra_tags

    set_extra_tags({"snowflakes": ["winter"], "starfield": ["winter"]})
    yield
    set_extra_tags({})


def test_occasions_off_by_default(scenes):
    ctrl = _controller(scenes)
    assert ctrl.controls.occasions == []
    rotation = _rotation(ctrl)
    assert not rotation & FESTIVE
    assert "plasma" in rotation


def test_occasion_switch_adds_effects(scenes):
    ctrl = _controller(scenes)
    assert ctrl.apply("occasions", {"festive": "ON"}) == {"occasions"}
    assert ctrl.controls.occasions == ["festive"]
    assert FESTIVE <= _rotation(ctrl)
    assert ctrl.apply("occasions", {"festive": True}) == set()
    assert ctrl.apply("occasions", {"festive": "OFF"}) == {"occasions"}
    assert not _rotation(ctrl) & FESTIVE


def test_occasions_from_startup_defaults(scenes):
    ctrl = _controller(scenes, occasions=["festive", "nope"])
    assert ctrl.controls.occasions == ["festive"]  # unknown tag dropped
    assert FESTIVE <= _rotation(ctrl)


def test_tag_needs_its_occasion(scenes):
    ctrl = _controller(scenes)
    assert ctrl.apply("tag", "festive") == set()
    ctrl.apply("occasions", {"festive": True})
    assert ctrl.apply("tag", "festive") == {"tag"}
    assert ctrl.state.background.tag_filter == "festive"


def test_occasion_off_resets_its_tag(scenes):
    ctrl = _controller(scenes, occasions=["festive"], tag="festive")
    assert ctrl.apply("occasions", {"festive": False}) == {"occasions", "tag"}
    assert ctrl.controls.tag == "all"
    assert not _rotation(ctrl) & FESTIVE


def test_tag_combines_with_occasions(scenes):
    ctrl = _controller(scenes, tag="calm")
    rotation = _rotation(ctrl)
    assert rotation and not rotation & FESTIVE  # calm, minus santa & co
    ctrl.apply("occasions", {"festive": True})
    assert "santa" in _rotation(ctrl)


def test_pinned_effect_survives_occasion_off(scenes):
    ctrl = _controller(scenes, occasions=["festive"], tag="festive")
    ctrl.apply("effect", "santa")
    assert ctrl.apply("occasions", {"festive": False}) == {"occasions", "tag"}
    assert ctrl.controls.effect == "santa"
    assert ctrl.state.background.locked_effect == "santa"


def test_current_effect_skipped_when_occasion_off(scenes):
    ctrl = _controller(scenes, occasions=["festive"])
    bg = ctrl.state.background
    ctrl.apply("effect", "santa")
    ctrl.apply("effect", "auto")
    assert bg.current_effect == "santa"
    ctrl.apply("occasions", {"festive": False})
    assert bg.current_effect not in FESTIVE


def test_overlapping_occasions(scenes, winter_tags):
    ctrl = _occasion_controller(scenes, ["festive", "winter"], occasions=["festive", "winter"])
    assert {"santa", "snowflakes", "starfield"} <= _rotation(ctrl)
    ctrl.apply("occasions", {"festive": False})
    rotation = _rotation(ctrl)
    assert "santa" not in rotation
    assert {"snowflakes", "starfield"} <= rotation  # still winter
    ctrl.apply("occasions", [])
    assert not _rotation(ctrl) & {"santa", "snowflakes", "starfield"}
    assert "plasma" in _rotation(ctrl)


def test_occasions_reject_empty_rotation(scenes):
    (scenes / "xmas.yml").write_text(
        "backgrounds:\n  - type: procedural\n    tags: [festive]\nwidgets: []\n"
    )
    ctrl = _controller(scenes, scene="xmas", occasions=["festive"])
    assert ctrl.apply("occasions", []) == set()
    assert ctrl.controls.occasions == ["festive"]
    assert _rotation(ctrl) <= FESTIVE | {"fairylights", "fireplace", "snowballs", "candles"}


def test_scene_with_only_hidden_effects_ignores_occasions(scenes):
    (scenes / "xmas.yml").write_text(
        "backgrounds:\n  - type: procedural\n    tags: [festive]\nwidgets: []\n"
    )
    ctrl = _controller(scenes)
    assert ctrl.apply("scene", "xmas") == {"scene"}
    assert "santa" in _rotation(ctrl)


def test_occasions_ignored_by_single_effect_scene(scenes):
    ctrl = _controller(scenes, scene="single", occasions=["festive"])
    assert ctrl.apply("occasions", []) == {"occasions"}
    assert ctrl.active_effect == "plasma"


def test_interval_clamped_and_applied(scenes):
    ctrl = _controller(scenes)
    assert ctrl.controls.interval == 60
    assert ctrl.apply("interval", 2) == {"interval"}
    assert ctrl.controls.interval == 5
    assert ctrl.state.background._interval == 5
    ctrl.apply("interval", 99999)
    assert ctrl.controls.interval == 3600
    assert ctrl.apply("interval", "soon") == set()


def test_shake_switch_reaches_effects(scenes):
    from wideboy.backgrounds.procedural import Effect

    ctrl = _controller(scenes)
    assert ctrl.controls.shake is False
    assert Effect.shake_enabled is False
    assert ctrl.apply("shake", "ON") == {"shake"}
    assert Effect.shake_enabled is True
    assert ctrl.apply("shake", False) == {"shake"}
    assert Effect.shake_enabled is False


def test_flash_switch_reaches_effects(scenes):
    from wideboy.backgrounds.procedural import Effect

    ctrl = _controller(scenes)
    assert ctrl.controls.flash is False
    assert Effect.flash_enabled is False
    assert ctrl.apply("flash", "ON") == {"flash"}
    assert Effect.flash_enabled is True
    assert ctrl.apply("flash", "ON") == set()
    assert ctrl.apply("flash", False) == {"flash"}
    assert Effect.flash_enabled is False


@pytest.mark.parametrize("value", ["inf", "nan", float("inf")])
def test_non_finite_numbers_rejected(scenes, value):
    ctrl = _controller(scenes)
    for name in ("speed", "interval", "brightness", "fg_brightness"):
        assert ctrl.apply(name, value) == set()
    assert ctrl.controls.speed == 1.0
    assert ctrl.controls.interval == 60


def test_notification_expired_by_controller(scenes):
    ctrl = _controller(scenes)
    ctrl.notify("hello", duration=5)
    expires = ctrl.state.notification["expire_time"]
    ctrl.expire_notification(now=expires - 1)
    assert ctrl.state.notification is not None
    ctrl.expire_notification(now=expires)
    assert ctrl.state.notification is None


def test_failing_widget_does_not_stop_the_frame(scenes, caplog):
    import pygame

    from wideboy.__main__ import _render_frame

    class Boom:
        def update(self, dt):
            raise RuntimeError("boom")

    class Recorder:
        rendered = 0

        def update(self, dt):
            pass

        def render(self, surface, brightness=1.0):
            Recorder.rendered += 1

    ctrl = _controller(scenes)
    ctrl.state.widgets = [Boom(), Recorder()]
    screen = pygame.Surface((768, 64))
    _render_frame(screen, ctrl, None, 1 / 30)
    _render_frame(screen, ctrl, None, 1 / 30)
    assert Recorder.rendered == 2
    assert sum("Boom failed" in r.message for r in caplog.records) == 1  # throttled


def test_palette_clock_ticked_once_per_frame(scenes):
    from unittest.mock import patch

    import pygame

    from wideboy.__main__ import _render_frame

    ctrl = _controller(scenes)
    bg = ctrl.state.background
    bg._switch_to(1)  # mid-crossfade: two children update this frame
    assert bg._prev_index is not None
    clock = ctrl.state.palette_clock
    with patch.object(clock, "update", wraps=clock.update) as update:
        _render_frame(pygame.Surface((768, 64)), ctrl, None, 1 / 30)
    assert update.call_count == 1
