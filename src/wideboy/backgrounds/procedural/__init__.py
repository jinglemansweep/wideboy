from ._base import Effect
from ._registry import (
    EFFECTS,
    ProceduralBackground,
    get_all_tags,
    get_effect_metadata,
    get_effect_tags,
    get_effects_by_tags,
    set_extra_tags,
    set_flash,
    set_shake,
)

__all__ = [
    "EFFECTS",
    "Effect",
    "ProceduralBackground",
    "get_all_tags",
    "get_effect_metadata",
    "get_effect_tags",
    "get_effects_by_tags",
    "set_extra_tags",
    "set_flash",
    "set_shake",
]
