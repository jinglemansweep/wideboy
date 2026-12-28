from __future__ import annotations

import logging

from ..backgrounds.base import Background
from ..backgrounds.composite import CompositeBackground
from ..backgrounds.gif import GifBackground
from ..backgrounds.image import ImageBackground
from ..backgrounds.procedural import EFFECTS, ProceduralBackground, get_effects_by_tags
from ..backgrounds.slideshow import SlideshowBackground
from ..core.anchor import resolve_position
from ..core.scene import SceneDef
from ..render.palette import Palette, PaletteClock, PaletteResolver
from ..widgets.clock import ClockWidget
from ..widgets.tile_grid import TILE_GRID_DEFAULTS, TileGridWidget, TileGroup

logger = logging.getLogger(__name__)


_BACKGROUND_TYPES: dict[str, type[Background]] = {
    "procedural": ProceduralBackground,
    "image": ImageBackground,
    "slideshow": SlideshowBackground,
    "gif": GifBackground,
}

# Settings a tag-expanded procedural background passes on to each effect.
_TAGGED_SETTINGS = {"speed", "palette"}


def _reject_unknown(where: str, settings: dict, valid) -> None:
    unknown = set(settings) - set(valid)
    if unknown:
        raise ValueError(
            f"{where}: unknown setting(s) {', '.join(sorted(unknown))} "
            f"(valid: {', '.join(sorted(valid))})"
        )


def _build_tile_grid(position, settings: dict) -> TileGridWidget:
    _reject_unknown("tile_grid", settings, {*TILE_GRID_DEFAULTS, "groups"})
    groups = [TileGroup.from_dict(g) for g in settings.get("groups", [])]
    options = {k: settings[k] for k in TILE_GRID_DEFAULTS if k in settings}
    return TileGridWidget(groups=groups, position=position, **options)


def build_background(
    scene: SceneDef,
    palette_definitions: dict[str, Palette] | None = None,
    palette_clock: PaletteClock | None = None,
) -> Background:
    """Build the scene's background.

    Every procedural background resolves its palette against one shared
    ``palette_clock``; the caller ticks it once per frame.
    """
    defs = palette_definitions or {}
    clock = palette_clock or PaletteClock(definitions=defs, config=scene.palette_config)
    _check_scene_palettes(scene, defs)

    backgrounds = []
    conditions = []
    for i, bg_def in enumerate(scene.backgrounds):
        cls = _BACKGROUND_TYPES[bg_def.type]
        where = f"backgrounds[{i}]"
        if bg_def.type == "procedural":
            settings = bg_def.settings.copy()
            effect_palette = settings.pop("palette", None)
            _check_palette(f"{where}.settings.palette", effect_palette, defs)

            if bg_def.tags is not None:
                _reject_unknown(f"{where} (with tags)", bg_def.settings, _TAGGED_SETTINGS)
                matched = get_effects_by_tags(bg_def.tags)
                if not matched:
                    logger.warning("%s: no effect has any of tags %s", where, bg_def.tags)
                for effect_name, effect in matched.items():
                    s = {"effect": effect_name, "speed": settings.get("speed", 1.0)}
                    palette_name = effect_palette or effect.default_palette
                    s["_palette_resolver"] = PaletteResolver(clock, palette_name)
                    backgrounds.append(cls(settings=s))
                    conditions.append(bg_def.condition)
            else:
                effect_name = settings.get("effect", "plasma")
                if effect_name not in EFFECTS:
                    raise ValueError(
                        f"{where}: unknown effect {effect_name!r} "
                        f"(available: {', '.join(sorted(EFFECTS))})"
                    )
                if not effect_palette:
                    effect_palette = EFFECTS[effect_name].default_palette
                settings["_palette_resolver"] = PaletteResolver(clock, effect_palette)
                backgrounds.append(cls(settings=settings))
                conditions.append(bg_def.condition)
        else:
            backgrounds.append(cls(settings=bg_def.settings))
            conditions.append(bg_def.condition)

    if not backgrounds:
        raise ValueError("scene has no backgrounds to show")
    if len(backgrounds) == 1:
        return backgrounds[0]
    return CompositeBackground(backgrounds=backgrounds, conditions=conditions)


def _check_palette(where: str, name: str | None, defs: dict[str, Palette]) -> None:
    if name and defs and name not in defs:
        raise ValueError(f"{where}: unknown palette {name!r} (defined: {', '.join(sorted(defs))})")


def _check_scene_palettes(scene: SceneDef, defs: dict[str, Palette]) -> None:
    cfg = scene.palette_config
    _check_palette("palette.default", cfg.default, defs)
    for i, rule in enumerate(cfg.rules):
        _check_palette(f"palette.rules[{i}].palette", rule.palette, defs)


def _mirror_anchor(anchor: str) -> str:
    """Swap the horizontal side of an anchor (top-left <-> top-right, etc.).

    Center anchors are returned unchanged.
    """
    if "left" in anchor:
        return anchor.replace("left", "right")
    if "right" in anchor:
        return anchor.replace("right", "left")
    return anchor


def _needs_mirror(scene: SceneDef, clock_side: str | None) -> bool:
    if clock_side is None:
        return False
    clock = next((w for w in scene.widgets if w.type == "clock"), None)
    if clock is None:
        return False
    scene_side = "right" if "right" in clock.anchor else "left"
    return scene_side != clock_side


def build_widgets(
    scene: SceneDef,
    canvas_width: int = 768,
    canvas_height: int = 64,
    clock_side: str | None = None,
) -> list:
    """Build widgets from the scene.

    If ``clock_side`` differs from the side the scene anchors the clock to,
    the horizontal anchors of all widgets are mirrored. Center-anchored
    widgets stay centered (their x offset is negated).
    """
    mirror = _needs_mirror(scene, clock_side)
    widgets = []
    for wdef in scene.widgets:
        if wdef.type == "clock":
            widget = ClockWidget(position=(0, 0), settings=wdef.settings)
        elif wdef.type == "tile_grid":
            widget = _build_tile_grid((0, 0), wdef.settings)
        else:
            logger.warning("Unknown widget type: %s", wdef.type)
            continue
        cw, ch = getattr(widget, "content_size", (0, 0))
        anchor, position = wdef.anchor, wdef.position
        if mirror:
            anchor = _mirror_anchor(anchor)
            if anchor.endswith("-center"):
                position = (-position[0], position[1])
        if isinstance(widget, TileGridWidget):
            # Grid size changes as tiles come and go; it re-anchors itself.
            widget.set_anchor(anchor, position, canvas_width, canvas_height)
        else:
            widget.position = resolve_position(
                position, anchor, canvas_width, canvas_height, cw, ch
            )
        widgets.append(widget)
    return widgets


def collect_entity_ids(scene: SceneDef) -> list[str]:
    ids: list[str] = list(scene.homeassistant_entities)
    for wdef in scene.widgets:
        if wdef.type == "tile_grid":
            for group in wdef.settings.get("groups", []):
                for t in group.get("tiles", []):
                    eid = t.get("entity_id")
                    if eid and eid not in ids:
                        ids.append(eid)
    return ids
