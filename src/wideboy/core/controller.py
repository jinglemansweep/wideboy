"""Runtime display state and the single place it is changed.

Everything Home Assistant can control over MQTT (power, brightness, scene,
effect, tag, occasions, palette, speed, interval, shake, flash) is a *control*.
Startup values come from the ``defaults:`` settings section; MQTT (including
retained state restored on startup) changes them through
:meth:`DisplayController.apply`. Every change happens on the main thread,
between frames.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Any

from ..config import INTERVAL_MAX, INTERVAL_MIN, SPEED_MAX, SPEED_MIN, ControlsConfig, Settings
from ..render.brightness import BrightnessManager
from ..render.palette import Palette, PaletteClock, load_palettes
from .scene import SceneDef, list_scenes, load_scene, scene_path

logger = logging.getLogger(__name__)

# Order matters when several controls are applied together (e.g. restoring
# retained state): a scene load rebuilds the background, so it goes first,
# a tag change unlocks the effect, so tag goes before effect, and occasions
# go before tag so a restored tag can rely on its occasion being on.
CONTROL_NAMES = (
    "scene",
    "occasions",
    "tag",
    "effect",
    "palette",
    "speed",
    "interval",
    "shake",
    "flash",
    "power",
    "brightness",
    "fg_brightness",
)

AUTO = "auto"
ALL = "all"


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().upper() in ("ON", "TRUE", "1")
    return bool(value)


def _finite(value: Any) -> float:
    """``value`` as a float; inf and nan are rejected (ValueError)."""
    f = float(value)
    if not math.isfinite(f):
        raise ValueError("must be a finite number")
    return f


class DisplayState:
    """What the render loop draws. Owned and mutated by DisplayController."""

    def __init__(self, brightness: BrightnessManager) -> None:
        self.scene: SceneDef | None = None
        self.background: Any = None
        self.widgets: list = []
        self.tile_grids: list = []
        # Shared by every background of the scene; ticked once per frame.
        self.palette_clock: PaletteClock | None = None
        self.brightness = brightness
        self.power: bool = True
        self.notification: dict | None = None


class DisplayController:
    def __init__(self, settings: Settings, palettes: dict[str, Palette] | None = None) -> None:
        self.settings = settings
        self.palettes = palettes if palettes is not None else load_palettes(settings.paths.palettes)
        self.controls: ControlsConfig = settings.defaults.model_copy()
        self.state = DisplayState(
            BrightnessManager(
                background=self.controls.brightness / 100,
                foreground=self.controls.fg_brightness / 100,
            )
        )
        self.state.power = self.controls.power
        self.entity_ids: list[str] = []
        self.ha_service: Any = None
        self.controls.occasions = self._known_occasions(self.controls.occasions)

        scene_name = self.controls.scene
        if scene_name not in self.available_scenes():
            raise ValueError(
                f"defaults.scene {scene_name!r} not found in {settings.paths.scenes}/ "
                f"(available: {', '.join(self.available_scenes()) or 'none'})"
            )
        self._load_scene(scene_name)
        self._apply_background_controls()

    # -- options -----------------------------------------------------------

    def available_scenes(self) -> list[str]:
        return list_scenes(self.settings.paths.scenes)

    def available_effects(self) -> list[str]:
        return [AUTO, *self.state.background.effect_names()]

    def available_tags(self) -> list[str]:
        return [ALL, *sorted(self.state.background.effect_tags())]

    @property
    def occasion_tags(self) -> list[str]:
        return list(dict.fromkeys(self.settings.occasion_tags))

    def _known_occasions(self, tags: Any) -> list[str]:
        """Configured occasion tags among ``tags``, in configured order."""
        wanted = {str(t) for t in tags}
        unknown = wanted - set(self.occasion_tags)
        if unknown:
            logger.warning(
                "Ignoring occasions not in occasion_tags: %s", ", ".join(sorted(unknown))
            )
        return [t for t in self.occasion_tags if t in wanted]

    def _set_bg_occasions(self, enabled: list[str]) -> bool:
        return self.state.background.set_occasions(set(self.occasion_tags), set(enabled))

    def available_palettes(self) -> list[str]:
        return [AUTO, *sorted(self.palettes)]

    @property
    def active_effect(self) -> str:
        return self.state.background.current_effect or ""

    def snapshot(self) -> dict[str, Any]:
        return self.controls.model_dump()

    # -- scene -------------------------------------------------------------

    def _load_scene(self, name: str) -> None:
        """Build background and widgets for a scene. Raises if it is invalid."""
        from ..widgets.notification import NotificationOverlay
        from ..widgets.tile_grid import TileGridWidget
        from .factory import build_background, build_widgets, collect_entity_ids

        s = self.settings
        w, h = s.display.canvas.width, s.display.canvas.height
        scene = load_scene(scene_path(s.paths.scenes, name))
        palette_clock = PaletteClock(definitions=self.palettes, config=scene.palette_config)
        background = build_background(
            scene, palette_definitions=self.palettes, palette_clock=palette_clock
        )
        widgets = build_widgets(
            scene, canvas_width=w, canvas_height=h, clock_side=s.layout.clock_side
        )
        widgets.append(
            NotificationOverlay(
                self.state, canvas_width=w, canvas_height=h, clock_side=s.layout.clock_side
            )
        )

        self.state.scene = scene
        self.state.background = background
        self.state.palette_clock = palette_clock
        self.state.widgets = widgets
        self.state.tile_grids = [wd for wd in widgets if isinstance(wd, TileGridWidget)]
        self.entity_ids = collect_entity_ids(scene)
        if self.ha_service is not None:
            self.ha_service.set_entity_ids(self.entity_ids)
        logger.info("Scene loaded: %s", name)

    def _apply_background_controls(self) -> set[str]:
        """Re-apply occasions/tag/effect/palette/speed to a freshly built background.

        Values the new background doesn't accept fall back to all/auto, and
        are returned as changed.
        """
        changed: set[str] = set()
        c = self.controls
        bg = self.state.background
        if not self._set_bg_occasions(c.occasions):
            logger.warning("Occasion switches leave nothing to show in this scene; ignoring them")
            bg.set_occasions(set(), set())
        if not bg.set_tag(None if c.tag == ALL else c.tag):
            logger.warning("Tag %r not available in this scene; using all", c.tag)
            c.tag = ALL
            bg.set_tag(None)
            changed.add("tag")
        if not bg.set_effect(None if c.effect == AUTO else c.effect):
            logger.warning("Effect %r not available in this scene; using auto", c.effect)
            c.effect = AUTO
            bg.set_effect(None)
            changed.add("effect")
        if c.palette != AUTO and c.palette not in self.palettes:
            logger.warning("Palette %r not defined; using auto", c.palette)
            c.palette = AUTO
            changed.add("palette")
        bg.set_palette(None if c.palette == AUTO else c.palette)
        bg.set_speed(c.speed)
        bg.set_interval(c.interval)
        bg.set_shake(c.shake)
        bg.set_flash(c.flash)
        return changed

    # -- controls ----------------------------------------------------------

    def apply(self, name: str, value: Any) -> set[str]:
        """Validate and apply one control.

        Returns the names of the controls whose value changed, which can be
        more than ``name`` (a tag change also resets the effect to auto).
        Invalid values are logged and leave everything unchanged.
        """
        handler = getattr(self, f"_set_{name}", None)
        if name not in CONTROL_NAMES or handler is None:
            logger.warning("Unknown control: %s", name)
            return set()
        try:
            return handler(value)
        except (TypeError, ValueError) as exc:
            logger.warning("Invalid value for %s: %r (%s)", name, value, exc)
            return set()

    def apply_many(self, values: dict[str, Any]) -> set[str]:
        changed: set[str] = set()
        for name in CONTROL_NAMES:
            if name in values:
                changed |= self.apply(name, values[name])
        return changed

    def _reject(self, name: str, value: Any, options: list[str]) -> set[str]:
        logger.warning("Rejected %s=%r (options: %s)", name, value, ", ".join(options))
        return set()

    def _set_scene(self, value: Any) -> set[str]:
        name = str(value)
        if name == self.controls.scene:
            return set()
        if name not in self.available_scenes():
            return self._reject("scene", name, self.available_scenes())
        try:
            self._load_scene(name)
        except Exception:
            logger.exception("Failed to load scene %r; keeping %r", name, self.controls.scene)
            return set()
        self.controls.scene = name
        return {"scene"} | self._apply_background_controls()

    def _set_tag(self, value: Any) -> set[str]:
        tag = str(value)
        if tag == self.controls.tag:
            return set()
        if not self.state.background.set_tag(None if tag == ALL else tag):
            return self._reject("tag", tag, self.available_tags())
        changed = {"tag"}
        self.controls.tag = tag
        # Choosing a tag resumes rotation within it.
        if self.controls.effect != AUTO:
            self.state.background.set_effect(None)
            self.controls.effect = AUTO
            changed.add("effect")
        return changed

    def _set_occasions(self, value: Any) -> set[str]:
        """Set which occasion tags are on.

        ``value`` is either the full list of tags to switch on, or a
        ``{tag: on}`` mapping that changes only the tags it names (one HA
        switch). If the selected tag would have nothing left to show, the
        tag falls back to ``all``; if even that leaves nothing, the change
        is rejected. A pinned effect stays pinned either way.
        """
        if isinstance(value, dict):
            enabled = set(self.controls.occasions)
            for tag, on in value.items():
                (enabled.add if _truthy(on) else enabled.discard)(str(tag))
        elif isinstance(value, (list, tuple, set)):
            enabled = set(value)
        else:
            raise ValueError("expected a list of tags or a {tag: on} mapping")
        new = self._known_occasions(enabled)
        if new == self.controls.occasions:
            return set()

        bg = self.state.background
        c = self.controls
        changed = {"occasions"}
        if not self._set_bg_occasions(new):
            if c.tag == ALL:
                return self._reject("occasions", new, self.occasion_tags)
            bg.set_tag(None)
            if not self._set_bg_occasions(new):
                # Put the tag (and any pinned effect, which set_tag unlocks) back.
                bg.set_tag(c.tag)
                if c.effect != AUTO:
                    bg.set_effect(c.effect)
                return self._reject("occasions", new, self.occasion_tags)
            logger.info("Tag %r has nothing left to show; using all", c.tag)
            c.tag = ALL
            changed.add("tag")
            if c.effect != AUTO:
                bg.set_effect(c.effect)  # set_tag unlocked it; a pinned effect stays
        c.occasions = new
        return changed

    def _set_effect(self, value: Any) -> set[str]:
        name = str(value)
        if name == self.controls.effect:
            return set()
        if not self.state.background.set_effect(None if name == AUTO else name):
            return self._reject("effect", name, self.available_effects())
        self.controls.effect = name
        return {"effect"}

    def _set_palette(self, value: Any) -> set[str]:
        name = str(value)
        if name == self.controls.palette:
            return set()
        if name != AUTO and name not in self.palettes:
            return self._reject("palette", name, self.available_palettes())
        self.state.background.set_palette(None if name == AUTO else name)
        self.controls.palette = name
        return {"palette"}

    def _set_speed(self, value: Any) -> set[str]:
        speed = round(max(SPEED_MIN, min(SPEED_MAX, _finite(value))), 2)
        if speed == self.controls.speed:
            return set()
        self.state.background.set_speed(speed)
        self.controls.speed = speed
        return {"speed"}

    def _set_interval(self, value: Any) -> set[str]:
        seconds = max(INTERVAL_MIN, min(INTERVAL_MAX, round(_finite(value))))
        if seconds == self.controls.interval:
            return set()
        self.state.background.set_interval(seconds)
        self.controls.interval = seconds
        logger.info("Rotation interval %ds", seconds)
        return {"interval"}

    def _set_shake(self, value: Any) -> set[str]:
        on = _truthy(value)
        if on == self.controls.shake:
            return set()
        self.state.background.set_shake(on)
        self.controls.shake = on
        logger.info("Screen shake %s", "on" if on else "off")
        return {"shake"}

    def _set_flash(self, value: Any) -> set[str]:
        on = _truthy(value)
        if on == self.controls.flash:
            return set()
        self.state.background.set_flash(on)
        self.controls.flash = on
        logger.info("Screen flash %s", "on" if on else "off")
        return {"flash"}

    def _set_power(self, value: Any) -> set[str]:
        on = _truthy(value)
        if on == self.controls.power:
            return set()
        self.controls.power = on
        self.state.power = on
        logger.info("Power %s", "on" if on else "off")
        return {"power"}

    @staticmethod
    def _percent(value: Any) -> int:
        return max(0, min(100, round(_finite(value))))

    def _set_brightness(self, value: Any) -> set[str]:
        pct = self._percent(value)
        if pct == self.controls.brightness:
            return set()
        self.controls.brightness = pct
        self.state.brightness.set_background(pct / 100)
        return {"brightness"}

    def _set_fg_brightness(self, value: Any) -> set[str]:
        pct = self._percent(value)
        if pct == self.controls.fg_brightness:
            return set()
        self.controls.fg_brightness = pct
        self.state.brightness.set_foreground(pct / 100)
        return {"fg_brightness"}

    # -- notifications -----------------------------------------------------

    def notify(self, text: str, duration: float | None = None) -> None:
        if not text.strip():
            return
        duration = duration or self.settings.notification.duration
        now = time.monotonic()
        self.state.notification = {
            "text": text,
            "received_at": now,
            "expire_time": now + duration,
        }
        logger.info("Notification: %s", text[:100])

    def expire_notification(self, now: float | None = None) -> None:
        """Drop the notification once its time is up. Call once per frame."""
        n = self.state.notification
        if n is not None and (time.monotonic() if now is None else now) >= n["expire_time"]:
            self.state.notification = None
