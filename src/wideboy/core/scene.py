from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..render.palette import PaletteConfig, PaletteRule, parse_time

logger = logging.getLogger(__name__)

Anchor = Literal[
    "top-left",
    "top-center",
    "top-right",
    "bottom-left",
    "bottom-center",
    "bottom-right",
]


class _SceneModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class BackgroundDef(_SceneModel):
    type: Literal["procedural", "image", "slideshow", "gif"] = "procedural"
    settings: dict[str, Any] = Field(default_factory=dict)
    # Procedural only: expand to one background per effect matching any tag
    # ([] = every effect). Omit to use ``settings.effect``.
    tags: list[str] | None = None
    # Only show this background between these times ("HH:MM").
    after: str | None = None
    before: str | None = None

    @field_validator("after", "before", mode="before")
    @classmethod
    def _check_time(cls, value: Any) -> Any:
        if value is None:
            return None
        return parse_time(value).strftime("%H:%M")

    @property
    def condition(self) -> PaletteRule | None:
        if self.after is None and self.before is None:
            return None
        data = {k: v for k, v in (("after", self.after), ("before", self.before)) if v}
        return PaletteRule.from_dict(data)


class WidgetDef(_SceneModel):
    type: Literal["clock", "tile_grid"]
    position: tuple[int, int] = (0, 0)
    anchor: Anchor = "top-left"
    settings: dict[str, Any] = Field(default_factory=dict)


class SceneHomeAssistant(_SceneModel):
    entities: list[str] = Field(default_factory=list)


class SceneDef(_SceneModel):
    metadata: dict[str, str] = Field(default_factory=dict)
    palette_config: PaletteConfig = Field(default_factory=PaletteConfig, alias="palette")
    backgrounds: list[BackgroundDef] = Field(
        default_factory=lambda: [BackgroundDef(type="procedural", tags=[])],
        min_length=1,
    )
    widgets: list[WidgetDef] = Field(default_factory=list)
    homeassistant: SceneHomeAssistant = Field(default_factory=SceneHomeAssistant)

    @field_validator("palette_config", mode="before")
    @classmethod
    def _parse_palette(cls, value: Any) -> Any:
        if value is None or isinstance(value, dict):
            return PaletteConfig.from_dict(value)
        return value

    @property
    def homeassistant_entities(self) -> list[str]:
        return self.homeassistant.entities


def scene_path(scenes_dir: str | Path, name: str) -> Path:
    return Path(scenes_dir) / f"{name}.yml"


def list_scenes(scenes_dir: str | Path) -> list[str]:
    d = Path(scenes_dir)
    if not d.is_dir():
        return []
    return sorted(p.stem for p in d.glob("*.yml"))


def load_scene(path: str | Path) -> SceneDef:
    """Parse and validate a scene file. Raises on a missing or invalid file."""
    import yaml

    filepath = Path(path)
    with open(filepath) as f:
        raw = yaml.safe_load(f) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"Scene file {filepath} must contain a mapping")
    return SceneDef.model_validate(raw)
