from __future__ import annotations

import logging
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

logger = logging.getLogger(__name__)

SETTINGS_FILES = ["settings.yml", "settings.local.yml", "secrets.yml"]

SPEED_MIN = 0.1
SPEED_MAX = 5.0
INTERVAL_MIN = 5  # seconds between effect rotations
INTERVAL_MAX = 3600


class _Section(BaseModel):
    """Base for settings sections: unknown keys are an error, not silently ignored."""

    model_config = ConfigDict(extra="forbid")


class GeneralConfig(_Section):
    log_level: str = "info"
    fps: int = Field(30, ge=1, le=120)


class CanvasConfig(_Section):
    width: int = 768
    height: int = 64


class DriverConfig(_Section):
    gpio_mapping: str = "regular"
    rows: int = 64
    cols: int = 128
    chain: int = 2
    parallel: int = 3
    multiplexing: int = 0
    pixel_mapper: str = ""
    pwm_bits: int = 8
    brightness: int = Field(50, ge=0, le=100)
    scan_mode: int = 0
    row_addr_type: int = 0
    show_refresh: bool = False
    rgb_sequence: str = "RGB"
    pwm_lsb_nanoseconds: int = 200
    pwm_dither_bits: int = 0
    no_hardware_pulse: bool = False
    panel_type: str | None = None
    slowdown_gpio: int = 4
    daemon: bool = False
    no_drop_privs: bool = True


class RemapConfig(_Section):
    output_order: list[int] = Field(default_factory=lambda: [0, 1, 2])


class MatrixConfig(_Section):
    driver: DriverConfig = Field(default_factory=DriverConfig)
    remap: RemapConfig = Field(default_factory=RemapConfig)


class DisplayConfig(_Section):
    backend: Literal["emulator", "hardware"] = "emulator"
    canvas: CanvasConfig = Field(default_factory=CanvasConfig)
    matrix: MatrixConfig = Field(default_factory=MatrixConfig)


class HomeAssistantConfig(_Section):
    host: str = ""
    port: int = 8123
    token: str = ""
    ssl: bool = False


class PathsConfig(_Section):
    scenes: str = "scenes"
    palettes: str = "palettes.yml"


class MqttConfig(_Section):
    enabled: bool = False
    host: str = ""
    port: int = 1883
    username: str = ""
    password: str = ""
    discovery_prefix: str = "homeassistant"
    device_id: str = "wideboy"
    device_name: str = "Wideboy LED Display"


class LayoutConfig(_Section):
    clock_side: Literal["left", "right"] = "right"


class NotificationConfig(_Section):
    duration: float = Field(30.0, gt=0)


class ControlsConfig(_Section):
    """Startup values for everything Home Assistant controls over MQTT.

    Each key maps one-to-one onto an MQTT entity. Retained MQTT state, when
    present, overrides these on startup.
    """

    power: bool = True
    brightness: int = Field(80, ge=0, le=100)
    fg_brightness: int = Field(80, ge=0, le=100)
    scene: str = "default"
    effect: str = "auto"
    tag: str = "all"
    occasions: list[str] = Field(default_factory=list)
    palette: str = "auto"
    speed: float = Field(1.0, ge=SPEED_MIN, le=SPEED_MAX)
    interval: int = Field(60, ge=INTERVAL_MIN, le=INTERVAL_MAX)
    shake: bool = False
    flash: bool = False


# YAML data for the settings source below; set by load_settings() for the
# duration of a single Settings() construction.
_YAML_DATA: ContextVar[dict[str, Any] | None] = ContextVar("_YAML_DATA", default=None)


class _YamlSettingsSource(PydanticBaseSettingsSource):
    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        data = _YAML_DATA.get() or {}
        return data.get(field_name), field_name, False

    def __call__(self) -> dict[str, Any]:
        return dict(_YAML_DATA.get() or {})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="WIDEBOY_",
        env_nested_delimiter="__",
        extra="forbid",
    )

    general: GeneralConfig = Field(default_factory=GeneralConfig)
    display: DisplayConfig = Field(default_factory=DisplayConfig)
    homeassistant: HomeAssistantConfig = Field(default_factory=HomeAssistantConfig)
    mqtt: MqttConfig = Field(default_factory=MqttConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    layout: LayoutConfig = Field(default_factory=LayoutConfig)
    notification: NotificationConfig = Field(default_factory=NotificationConfig)
    defaults: ControlsConfig = Field(default_factory=ControlsConfig)
    effect_tags: dict[str, list[str]] = Field(default_factory=dict)
    occasion_tags: list[str] = Field(default_factory=lambda: ["festive", "newyear"])

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # Highest priority first: explicit kwargs, then WIDEBOY_* env vars,
        # then the merged YAML files.
        return (init_settings, env_settings, _YamlSettingsSource(settings_cls))


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = base.copy()
    for key, value in override.items():
        # An empty section heading (``defaults:`` with nothing under it) is
        # YAML null: treat it as "no overrides", not as a value.
        if value is None and (key not in result or isinstance(result[key], dict)):
            continue
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _load_yaml_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    import yaml

    with open(path) as f:
        data = yaml.safe_load(f)
    return data if isinstance(data, dict) else {}


def load_settings(
    base_dir: Path | None = None,
    settings_files: list[str] | None = None,
) -> Settings:
    """Load settings: YAML files deep-merged in order, then env vars on top."""
    if base_dir is None:
        base_dir = Path.cwd()
    if settings_files is None:
        settings_files = SETTINGS_FILES

    merged: dict[str, Any] = {}
    for filename in settings_files:
        filepath = base_dir / filename
        if filepath.exists():
            logger.debug("Loading config from %s", filepath)
            merged = _deep_merge(merged, _load_yaml_file(filepath))

    token = _YAML_DATA.set(merged)
    try:
        return Settings()
    finally:
        _YAML_DATA.reset(token)
