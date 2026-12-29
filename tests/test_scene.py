import pytest

from wideboy.backgrounds.base import Background
from wideboy.core.scene import SceneDef, list_scenes, load_scene


class DummyBg(Background):
    def __init__(self, name):
        super().__init__()
        self.name = name
        self.rendered = False
        self.palette = None
        self.speed = 1.0

    @property
    def current_effect(self):
        return self.name

    def effect_tags(self):
        from wideboy.backgrounds.procedural import get_effect_tags

        return get_effect_tags(self.name)

    def set_palette(self, name):
        self.palette = name
        return True

    def set_speed(self, speed):
        self.speed = speed

    def render(self, surface):
        self.rendered = True


def test_load_default_scene():
    scene = load_scene("scenes/default.yml")
    assert isinstance(scene, SceneDef)
    assert scene.metadata.get("name") == "default"


def test_load_missing_scene_raises():
    with pytest.raises(FileNotFoundError):
        load_scene("/nonexistent/scene.yml")


def test_unknown_scene_keys_rejected(tmp_path):
    from pydantic import ValidationError

    (tmp_path / "bad.yml").write_text("widgets:\n  - type: clock\n    anchr: top-left\n")
    with pytest.raises(ValidationError, match="anchr"):
        load_scene(tmp_path / "bad.yml")
    (tmp_path / "bad.yml").write_text("background:\n  type: image\n")
    with pytest.raises(ValidationError, match="background"):
        load_scene(tmp_path / "bad.yml")
    (tmp_path / "bad.yml").write_text("widgets:\n  - type: clock\n    anchor: middle\n")
    with pytest.raises(ValidationError):
        load_scene(tmp_path / "bad.yml")


def test_scene_without_backgrounds_rotates_all_effects(tmp_path):
    (tmp_path / "s.yml").write_text("metadata:\n  name: s\n")
    scene = load_scene(tmp_path / "s.yml")
    assert len(scene.backgrounds) == 1
    assert scene.backgrounds[0].type == "procedural"
    assert scene.backgrounds[0].tags == []


def test_list_scenes(tmp_path):
    (tmp_path / "b.yml").write_text("")
    (tmp_path / "a.yml").write_text("")
    (tmp_path / "notes.txt").write_text("")
    assert list_scenes(tmp_path) == ["a", "b"]
    assert list_scenes(tmp_path / "missing") == []


def test_load_scene_from_yaml(tmp_path):
    (tmp_path / "test.yml").write_text(
        "metadata:\n  name: test\n"
        "backgrounds:\n  - type: slideshow\n    settings:\n      interval: 30\n"
        "widgets:\n  - type: clock\n    position: [0, 0]\n"
        "homeassistant:\n  entities:\n    - sensor.temp\n"
    )
    scene = load_scene(str(tmp_path / "test.yml"))
    assert scene.metadata["name"] == "test"
    assert len(scene.backgrounds) == 1
    assert scene.backgrounds[0].type == "slideshow"
    assert scene.backgrounds[0].settings["interval"] == 30
    assert len(scene.widgets) == 1
    assert scene.widgets[0].type == "clock"
    assert scene.homeassistant_entities == ["sensor.temp"]


def test_load_scene_with_multiple_backgrounds(tmp_path):
    (tmp_path / "test.yml").write_text(
        "backgrounds:\n"
        "  - type: image\n"
        "    settings:\n      path: bg1.png\n"
        "  - type: slideshow\n"
        "    settings:\n      directory: slides\n"
    )
    scene = load_scene(str(tmp_path / "test.yml"))
    assert len(scene.backgrounds) == 2
    assert scene.backgrounds[0].type == "image"
    assert scene.backgrounds[0].settings["path"] == "bg1.png"
    assert scene.backgrounds[1].type == "slideshow"
    assert scene.backgrounds[1].settings["directory"] == "slides"


def test_scene_palette_config():
    scene = load_scene("scenes/default.yml")
    assert scene.palette_config.default == "neon"
    assert len(scene.palette_config.rules) == 0


def test_per_effect_palette_in_settings(tmp_path):
    (tmp_path / "test.yml").write_text(
        "palette:\n  default: neon\n"
        "backgrounds:\n"
        "  - type: procedural\n"
        "    settings:\n      effect: plasma\n      palette: ocean\n"
        "  - type: procedural\n"
        "    settings:\n      effect: starfield\n      palette: mono\n"
        "  - type: procedural\n"
        "    settings:\n      effect: waves\n"
    )
    scene = load_scene(str(tmp_path / "test.yml"))
    assert len(scene.backgrounds) == 3
    assert scene.backgrounds[0].settings.get("palette") == "ocean"
    assert scene.backgrounds[1].settings.get("palette") == "mono"
    assert scene.backgrounds[2].settings.get("palette") is None


def test_background_conditions(tmp_path):
    (tmp_path / "test.yml").write_text(
        "backgrounds:\n"
        "  - type: procedural\n"
        "    settings:\n      effect: plasma\n"
        '    after: "07:00"\n'
        '    before: "21:00"\n'
        "  - type: procedural\n"
        "    settings:\n      effect: starfield\n"
    )
    scene = load_scene(str(tmp_path / "test.yml"))
    assert scene.backgrounds[0].condition is not None
    assert scene.backgrounds[1].condition is None


def test_composite_background_filters_by_condition():
    from datetime import datetime, time

    from wideboy.backgrounds.composite import CompositeBackground
    from wideboy.render.palette import PaletteRule

    day_rule = PaletteRule(after=time(7, 0), before=time(21, 0))
    bgs = [DummyBg("day_only"), DummyBg("always")]
    conditions = [day_rule, None]
    composite = CompositeBackground(backgrounds=bgs, conditions=conditions)

    active_day = composite._active_indices(datetime(2026, 1, 1, 12, 0))
    assert 0 in active_day
    assert 1 in active_day

    active_night = composite._active_indices(datetime(2026, 1, 1, 22, 0))
    assert 0 not in active_night
    assert 1 in active_night


def test_tags_parsed_from_yaml(tmp_path):
    (tmp_path / "test.yml").write_text(
        "backgrounds:\n"
        "  - type: procedural\n"
        "    tags: [retro, game]\n"
        "  - type: procedural\n"
        "    tags: []\n"
        "  - type: procedural\n"
        "    settings:\n      effect: plasma\n"
    )
    scene = load_scene(str(tmp_path / "test.yml"))
    assert scene.backgrounds[0].tags == ["retro", "game"]
    assert scene.backgrounds[1].tags == []
    assert scene.backgrounds[2].tags is None


def test_default_scene_uses_tags():
    scene = load_scene("scenes/default.yml")
    assert len(scene.backgrounds) == 1
    assert scene.backgrounds[0].tags == []


def test_composite_lock_effect():
    from wideboy.backgrounds.composite import CompositeBackground

    bgs = [DummyBg("plasma"), DummyBg("aurora"), DummyBg("waves")]
    composite = CompositeBackground(backgrounds=bgs, conditions=[None, None, None])
    assert composite._current_index == 0

    composite.set_effect("aurora")
    assert composite._current_index == 1
    assert composite.locked is True


def test_composite_unlock():
    from wideboy.backgrounds.composite import CompositeBackground

    bgs = [DummyBg("plasma"), DummyBg("aurora")]
    composite = CompositeBackground(backgrounds=bgs, conditions=[None, None])
    composite.set_effect("aurora")
    assert composite.locked is True
    composite.set_effect(None)
    assert composite.locked is False


def test_composite_set_tag():
    from wideboy.backgrounds.composite import CompositeBackground

    bgs = [DummyBg("plasma"), DummyBg("matrix"), DummyBg("tetris")]
    composite = CompositeBackground(backgrounds=bgs, conditions=[None, None, None])
    composite.set_tag("retro")
    assert composite.tag_filter == "retro"
    active = composite._active_indices()
    assert 0 not in active
    assert 1 in active
    assert 2 in active


def test_tag_expansion_in_factory(tmp_path):
    from wideboy.core.factory import build_background
    from wideboy.core.scene import load_scene
    from wideboy.render.palette import load_palettes

    (tmp_path / "test.yml").write_text(
        "palette:\n  default: neon\nbackgrounds:\n  - type: procedural\n    tags: [liquid]\n"
    )
    scene = load_scene(str(tmp_path / "test.yml"))
    palettes = load_palettes("palettes.yml")
    bg = build_background(scene, palette_definitions=palettes)
    assert set(bg.effect_names()) == {"lavalamp", "rings", "slosh"}
    assert bg.current_effect in bg.effect_names()


def test_tag_expansion_all_effects(tmp_path):
    from wideboy.backgrounds.composite import CompositeBackground
    from wideboy.backgrounds.procedural import EFFECTS
    from wideboy.core.factory import build_background
    from wideboy.core.scene import load_scene
    from wideboy.render.palette import load_palettes

    (tmp_path / "test.yml").write_text(
        "palette:\n  default: neon\nbackgrounds:\n  - type: procedural\n    tags: []\n"
    )
    scene = load_scene(str(tmp_path / "test.yml"))
    palettes = load_palettes("palettes.yml")
    bg = build_background(scene, palette_definitions=palettes)
    assert isinstance(bg, CompositeBackground)
    assert len(bg._backgrounds) == len(EFFECTS)


def _layout_scene():
    from wideboy.core.scene import WidgetDef

    return SceneDef(
        widgets=[
            WidgetDef(type="clock", position=(2, 0), anchor="top-right"),
            WidgetDef(
                type="tile_grid",
                position=(128, 0),
                anchor="top-right",
                settings={
                    "groups": [
                        {"tiles": [{"entity_id": "sensor.a"}]},
                        {"tiles": [{"entity_id": "sensor.b"}]},
                    ]
                },
            ),
        ]
    )


def test_mirror_anchor():
    from wideboy.core.factory import _mirror_anchor

    pairs = [("top-left", "top-right"), ("bottom-left", "bottom-right")]
    for a, b in pairs:
        assert _mirror_anchor(a) == b
        assert _mirror_anchor(b) == a


def test_build_widgets_clock_side_right_unchanged():
    from wideboy.core.factory import build_widgets

    clock, grid = build_widgets(_layout_scene(), clock_side="right")
    assert clock.position == (768 - 2 - 128, 0)
    assert grid.position == (768 - 128 - grid.content_size[0], 0)
    assert build_widgets(_layout_scene())[0].position == clock.position


def test_build_widgets_clock_side_left_mirrors():
    from wideboy.core.factory import build_widgets

    clock, grid = build_widgets(_layout_scene(), clock_side="left")
    assert clock.position == (2, 0)
    assert grid.position == (128, 0)


def test_resolve_position_center():
    from wideboy.core.anchor import resolve_position as _resolve_position

    assert _resolve_position((0, 0), "top-center", 768, 64, 128, 64) == (320, 0)
    assert _resolve_position((10, 0), "top-center", 768, 64, 128, 64) == (330, 0)
    assert _resolve_position((0, 2), "bottom-center", 768, 64, 128, 32) == (320, 30)


def _centered_grid_scene():
    from wideboy.core.scene import WidgetDef

    return SceneDef(
        widgets=[
            WidgetDef(type="clock", position=(2, 0), anchor="top-right"),
            WidgetDef(
                type="tile_grid",
                position=(0, 0),
                anchor="top-center",
                settings={
                    "groups": [
                        {"tiles": [{"entity_id": "sensor.a"}]},
                        {"tiles": [{"entity_id": "sensor.b"}]},
                    ]
                },
            ),
        ]
    )


def test_build_widgets_centered_grid_ignores_clock_side():
    from wideboy.core.factory import build_widgets

    right_clock, right_grid = build_widgets(_centered_grid_scene(), clock_side="right")
    left_clock, left_grid = build_widgets(_centered_grid_scene(), clock_side="left")
    centered_x = (768 - right_grid.content_size[0]) // 2
    assert right_grid.position == (centered_x, 0)
    assert left_grid.position == (centered_x, 0)
    assert right_clock.position == (638, 0)
    assert left_clock.position == (2, 0)


def _composite(effects):
    from wideboy.backgrounds.composite import CompositeBackground
    from wideboy.backgrounds.procedural import ProceduralBackground

    bgs = [ProceduralBackground(settings={"effect": e}) for e in effects]
    return CompositeBackground(backgrounds=bgs, conditions=[None] * len(bgs))


def _dummy_composite(names):
    from wideboy.backgrounds.composite import CompositeBackground

    bgs = [DummyBg(n) for n in names]
    return CompositeBackground(backgrounds=bgs, conditions=[None] * len(bgs)), bgs


def test_composite_rejects_unknown_effect_and_tag():
    comp, _ = _dummy_composite(["plasma", "tetris"])
    assert comp.set_effect("no-such-effect") is False
    assert comp.locked is False
    assert comp.set_tag("no-such-tag") is False
    assert comp.tag_filter == ""
    assert comp.effect_names() == ["plasma", "tetris"]


def test_composite_palette_and_speed_apply_to_every_child():
    comp, bgs = _dummy_composite(["plasma", "tetris", "waves"])
    comp.set_palette("ocean")
    comp.set_speed(2.0)
    assert all(b.palette == "ocean" for b in bgs)
    assert all(b.speed == 2.0 for b in bgs)
    comp.set_palette(None)
    assert all(b.palette is None for b in bgs)


def test_composite_lock_survives_tag_filter_and_update():
    comp, _ = _dummy_composite(["plasma", "tetris"])
    comp.set_tag("retro")  # tetris only
    assert comp.current_effect == "tetris"
    assert comp.set_effect("plasma") is True
    comp.update(0.1)
    assert comp.current_effect == "plasma"
    assert comp.locked_effect == "plasma"
    comp.set_effect(None)
    comp.update(0.1)
    assert comp.current_effect == "tetris"


def test_composite_rotates_on_interval_slots(monkeypatch):
    from wideboy.backgrounds import composite as comp_mod
    from wideboy.backgrounds.composite import CompositeBackground

    now = [1000.0]
    monkeypatch.setattr(comp_mod.time, "time", lambda: now[0])
    comp = CompositeBackground([DummyBg("plasma"), DummyBg("aurora")], [None, None])
    comp.set_interval(10)
    comp.update(0.1)
    assert comp.current_effect == "plasma"
    now[0] = 1009.0  # same 10 s slot
    comp.update(0.1)
    assert comp.current_effect == "plasma"
    now[0] = 1010.0  # next slot, aligned to the clock
    comp.update(0.1)
    assert comp.current_effect == "aurora"


# -- strict scene config -----------------------------------------------------


def _build(tmp_path, text: str):
    from wideboy.core.factory import build_background, build_widgets
    from wideboy.render.palette import load_palettes

    (tmp_path / "s.yml").write_text(text)
    scene = load_scene(str(tmp_path / "s.yml"))
    build_background(scene, palette_definitions=load_palettes("palettes.yml"))
    build_widgets(scene)
    return scene


@pytest.mark.parametrize(
    ("text", "match"),
    [
        (
            "backgrounds:\n  - settings:\n      effect: nope\n",
            "unknown effect 'nope'",
        ),
        (
            "backgrounds:\n  - tags: [retro]\n    settings:\n      effect: plasma\n",
            "unknown setting.*effect",
        ),
        (
            "backgrounds:\n  - settings:\n      effect: plasma\n      palette: nope\n",
            "unknown palette 'nope'",
        ),
        ("palette:\n  default: nope\n", "unknown palette 'nope'"),
        ("palette:\n  defualt: neon\n", "unknown key.*defualt"),
        (
            "palette:\n  rules:\n    - after: '25:00'\n      palette: neon\n",
            "invalid time",
        ),
        ("backgrounds:\n  - tags: []\n    after: 'noon'\n", "invalid time"),
        ("widgets:\n  - type: clock\n    settings:\n      colour_time: [1, 2, 3]\n", "clock"),
        (
            "widgets:\n  - type: tile_grid\n    settings:\n      rows: 2\n",
            "tile_grid.*rows",
        ),
        (
            "widgets:\n  - type: tile_grid\n    settings:\n      groups:\n"
            "        - tiles:\n            - entity_id: sensor.a\n              visble_when: on\n",
            "visble_when",
        ),
        (
            "widgets:\n  - type: tile_grid\n    settings:\n      groups:\n"
            "        - tiles:\n            - entity_id: sensor.a\n"
            "              visible_when: below\n",
            "needs a threshold",
        ),
        (
            "widgets:\n  - type: tile_grid\n    settings:\n      groups:\n"
            "        - colour: [1, 2, 3]\n          tiles: []\n",
            "tile group",
        ),
    ],
)
def test_strict_scene_config(tmp_path, text, match):
    with pytest.raises(ValueError, match=match):
        _build(tmp_path, text)


def test_unquoted_yaml_time_accepted(tmp_path):
    scene = _build(tmp_path, "backgrounds:\n  - tags: []\n    after: 21:00\n")
    assert scene.backgrounds[0].after == "21:00"


def test_gif_zero_frame_delay_does_not_hang(tmp_path, monkeypatch):
    import pygame
    from PIL import Image

    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    pygame.display.init()
    pygame.display.set_mode((1, 1))

    from wideboy.backgrounds.gif import GifBackground

    frames = [Image.new("RGB", (8, 4), c) for c in ("red", "green", "blue")]
    path = tmp_path / "zero.gif"
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=0, loop=0)
    bg = GifBackground({"path": str(path)})
    assert len(bg._frames) == 3
    assert all(d >= 0.02 for d in bg._durations)
    bg.update(0.25)  # used to spin forever
    assert bg._frame_index in range(3)
