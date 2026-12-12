from __future__ import annotations

from pathlib import Path

import pytest

from wideboy.config import Settings
from wideboy.core.controller import DisplayController

ROOT = Path(__file__).parent.parent


@pytest.fixture
def scenes(tmp_path):
    d = tmp_path / "scenes"
    d.mkdir()
    (d / "rotate.yml").write_text(
        "backgrounds:\n  - type: procedural\n    tags: []\n"
        "widgets:\n  - type: clock\n    position: [2, 0]\n    anchor: top-right\n"
    )
    (d / "single.yml").write_text(
        "backgrounds:\n  - type: procedural\n    settings:\n      effect: plasma\n"
        "widgets:\n  - type: clock\n    position: [2, 0]\n    anchor: top-right\n"
    )
    (d / "broken.yml").write_text("widgets:\n  - type: nope\n")
    return d


def make_controller(scenes, **defaults) -> DisplayController:
    settings = Settings(
        paths={"scenes": str(scenes), "palettes": str(ROOT / "palettes.yml")},
        defaults={"scene": "rotate", **defaults},
    )
    return DisplayController(settings)
