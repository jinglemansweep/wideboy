from wideboy.config import Settings, load_settings


def test_default_settings():
    s = Settings()
    assert s.display.canvas.width == 768
    assert s.display.canvas.height == 64
    assert s.display.matrix.driver.rows == 64
    assert s.display.matrix.driver.cols == 128
    assert s.display.matrix.driver.chain == 2
    assert s.display.matrix.driver.parallel == 3
    assert s.display.matrix.remap.output_order == [0, 1, 2]
    assert s.general.fps == 30


def test_load_settings_from_yaml(tmp_path):
    (tmp_path / "settings.yml").write_text(
        "general:\n  log_level: debug\n  fps: 60\ndisplay:\n  backend: hardware\n"
    )
    s = load_settings(base_dir=tmp_path, settings_files=["settings.yml"])
    assert s.general.log_level == "debug"
    assert s.general.fps == 60
    assert s.display.backend == "hardware"


def test_load_settings_deep_merge(tmp_path):
    (tmp_path / "settings.yml").write_text("general:\n  log_level: info\n")
    (tmp_path / "settings.local.yml").write_text("general:\n  fps: 25\n")
    s = load_settings(
        base_dir=tmp_path,
        settings_files=["settings.yml", "settings.local.yml"],
    )
    assert s.general.log_level == "info"
    assert s.general.fps == 25


def test_layout_clock_side():
    import pytest
    from pydantic import ValidationError

    assert Settings().layout.clock_side == "right"
    assert Settings(layout={"clock_side": "left"}).layout.clock_side == "left"
    with pytest.raises(ValidationError):
        Settings(layout={"clock_side": "middle"})


def test_defaults_from_local_settings(tmp_path):
    (tmp_path / "settings.yml").write_text("defaults:\n  tag: all\n  brightness: 80\n")
    (tmp_path / "settings.local.yml").write_text("defaults:\n  tag: festive\n")
    s = load_settings(
        base_dir=tmp_path,
        settings_files=["settings.yml", "settings.local.yml"],
    )
    assert s.defaults.tag == "festive"
    assert s.defaults.brightness == 80
    assert Settings().defaults.tag == "all"
    assert Settings().defaults.effect == "auto"


def test_env_overrides_yaml(tmp_path, monkeypatch):
    (tmp_path / "settings.yml").write_text(
        "general:\n  fps: 25\n  log_level: debug\ndefaults:\n  tag: calm\n"
    )
    monkeypatch.setenv("WIDEBOY_GENERAL__FPS", "10")
    monkeypatch.setenv("WIDEBOY_DEFAULTS__TAG", "retro")
    s = load_settings(base_dir=tmp_path, settings_files=["settings.yml"])
    assert s.general.fps == 10
    assert s.defaults.tag == "retro"
    # Keys not set in env still come from YAML.
    assert s.general.log_level == "debug"


def test_unknown_keys_rejected(tmp_path):
    import pytest
    from pydantic import ValidationError

    (tmp_path / "settings.yml").write_text("general:\n  default_tag: festive\n")
    with pytest.raises(ValidationError, match="default_tag"):
        load_settings(base_dir=tmp_path, settings_files=["settings.yml"])

    (tmp_path / "settings.yml").write_text("brightness:\n  background:\n    default: 0.5\n")
    with pytest.raises(ValidationError, match="brightness"):
        load_settings(base_dir=tmp_path, settings_files=["settings.yml"])


def test_defaults_bounds():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Settings(defaults={"brightness": 150})
    with pytest.raises(ValidationError):
        Settings(defaults={"speed": 10})


def test_committed_settings_file_is_valid():
    from pathlib import Path

    s = load_settings(base_dir=Path(__file__).parent.parent, settings_files=["settings.yml"])
    assert s == Settings()


def test_empty_sections_ignored(tmp_path):
    (tmp_path / "settings.yml").write_text("defaults:\n  tag: retro\nmqtt:\n")
    (tmp_path / "settings.local.yml").write_text("defaults:\nlayout:\neffect_tags:\n")
    s = load_settings(
        base_dir=tmp_path,
        settings_files=["settings.yml", "settings.local.yml"],
    )
    assert s.defaults.tag == "retro"  # an empty heading doesn't wipe the section
    assert s.mqtt.enabled is False
    assert s.layout.clock_side == "right"
    assert s.effect_tags == {}


def test_null_value_still_overrides(tmp_path):
    (tmp_path / "settings.yml").write_text(
        "display:\n  matrix:\n    driver:\n      panel_type: FM6126A\n"
    )
    (tmp_path / "settings.local.yml").write_text(
        "display:\n  matrix:\n    driver:\n      panel_type:\n"
    )
    s = load_settings(
        base_dir=tmp_path,
        settings_files=["settings.yml", "settings.local.yml"],
    )
    assert s.display.matrix.driver.panel_type is None
