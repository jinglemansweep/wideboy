from __future__ import annotations

import logging
from typing import Any

import pygame

from ...config import SPEED_MAX, SPEED_MIN
from ...render.palette import Palette
from ..base import Background
from ._base import Effect
from .airwolf import airwolf
from .asteroids import asteroids
from .aurora import aurora
from .boids import boids
from .breakout import breakout
from .bubbles import bubbles
from .candles import candles
from .cityscape import cityscape
from .contraption import contraption
from .conveyor import conveyor
from .countdown import countdown
from .crackers import crackers
from .encounters import encounters
from .equalizer import equalizer
from .fairylights import fairylights
from .fireplace import fireplace
from .fireworks import fireworks
from .flappy import flappy
from .gradient import gradient_scroll
from .lavalamp import lavalamp
from .life import life
from .lightning import lightning
from .mandelbrot import mandelbrot
from .matrix_rain import matrix_rain
from .outrun import outrun
from .plasma import plasma
from .polyhedrons import polyhedrons
from .presents import presents
from .primes import primes
from .reaction import reaction
from .reeltoreel import reeltoreel
from .rings import rings
from .santa import santa
from .scanlines import scanlines
from .slosh import slosh
from .snow import snow
from .snowballs import snowballs
from .snowflakes import snowflakes
from .solar import solar
from .starfield import starfield
from .strobe import strobe
from .tetris import tetris
from .traffic import traffic
from .trench import trench
from .tunnel import tunnel
from .waves import waves

logger = logging.getLogger(__name__)

EFFECTS = {
    plasma.name: plasma,
    polyhedrons.name: polyhedrons,
    primes.name: primes,
    gradient_scroll.name: gradient_scroll,
    starfield.name: starfield,
    waves.name: waves,
    matrix_rain.name: matrix_rain,
    outrun.name: outrun,
    aurora.name: aurora,
    equalizer.name: equalizer,
    rings.name: rings,
    snow.name: snow,
    scanlines.name: scanlines,
    bubbles.name: bubbles,
    traffic.name: traffic,
    slosh.name: slosh,
    airwolf.name: airwolf,
    lightning.name: lightning,
    life.name: life,
    mandelbrot.name: mandelbrot,
    conveyor.name: conveyor,
    breakout.name: breakout,
    boids.name: boids,
    cityscape.name: cityscape,
    tetris.name: tetris,
    trench.name: trench,
    asteroids.name: asteroids,
    flappy.name: flappy,
    solar.name: solar,
    strobe.name: strobe,
    santa.name: santa,
    snowflakes.name: snowflakes,
    crackers.name: crackers,
    presents.name: presents,
    fairylights.name: fairylights,
    fireplace.name: fireplace,
    snowballs.name: snowballs,
    candles.name: candles,
    encounters.name: encounters,
    fireworks.name: fireworks,
    countdown.name: countdown,
    lavalamp.name: lavalamp,
    reaction.name: reaction,
    tunnel.name: tunnel,
    reeltoreel.name: reeltoreel,
    contraption.name: contraption,
}


_EXTRA_TAGS: dict[str, set[str]] = {}


def set_shake(on: bool) -> None:
    """Allow or suppress whole-frame screen shake in every effect."""
    Effect.shake_enabled = bool(on)


def set_flash(on: bool) -> None:
    """Allow or suppress whole-frame flashes in every effect."""
    Effect.flash_enabled = bool(on)


def set_extra_tags(extra: dict[str, list[str]]) -> None:
    _EXTRA_TAGS.clear()
    for name, tags in extra.items():
        if tags:
            _EXTRA_TAGS[name] = set(tags)


def get_effect_tags(name: str) -> set[str]:
    effect = EFFECTS.get(name)
    built_in = set(effect.tags) if effect else set()
    return built_in | _EXTRA_TAGS.get(name, set())


def get_effects_by_tags(tags: list[str] | None) -> dict[str, Effect]:
    if not tags:
        return dict(EFFECTS)
    tag_set = set(tags)
    return {name: effect for name, effect in EFFECTS.items() if tag_set & get_effect_tags(name)}


def get_effect_metadata() -> list[dict[str, Any]]:
    return [
        {
            "name": effect.name,
            "default_palette": effect.default_palette,
            "tags": sorted(get_effect_tags(effect.name)),
        }
        for effect in EFFECTS.values()
    ]


def get_all_tags() -> list[str]:
    tags: set[str] = set()
    for name in EFFECTS:
        tags.update(get_effect_tags(name))
    return sorted(tags)


class ProceduralBackground(Background):
    """A single procedural effect.

    ``settings.speed`` is the scene's base speed; ``set_speed`` applies a
    runtime multiplier on top of it.
    """

    _SCALE_EFFECTS = {"mandelbrot"}

    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        super().__init__(settings)
        s = settings or {}
        self._effect_name = s.get("effect", "plasma")
        if self._effect_name not in EFFECTS:
            logger.warning("Unknown effect %r, using plasma", self._effect_name)
            self._effect_name = "plasma"
        self._initial_effect = self._effect_name
        self._locked: str | None = None
        self._base_speed = float(s.get("speed", 1.0))
        self._speed = 1.0
        self._time = 0.0
        self._resolver = s.get("_palette_resolver")
        logger.debug("Procedural effect: %s", self._effect_name)

    def update(self, dt: float) -> None:
        self._time += dt * self._base_speed * self._speed

    # -- runtime controls --------------------------------------------------

    def effect_names(self) -> list[str]:
        return sorted(EFFECTS)

    def effect_tags(self) -> set[str]:
        return get_effect_tags(self._effect_name)

    @property
    def current_effect(self) -> str:
        return self._effect_name

    @property
    def locked_effect(self) -> str | None:
        return self._locked

    def set_effect(self, name: str | None) -> bool:
        if name is not None and name not in EFFECTS:
            return False
        self._locked = name
        target = name or self._initial_effect
        if target != self._effect_name:
            self._effect_name = target
            self._time = 0.0
            logger.info("Effect changed: %s", target)
        return True

    def set_tag(self, tag: str | None) -> bool:
        # A single effect can't be filtered; accept only tags it already has.
        return tag is None or tag in self.effect_tags()

    def set_speed(self, speed: float) -> None:
        self._speed = max(SPEED_MIN, min(SPEED_MAX, float(speed)))

    def set_shake(self, on: bool) -> None:
        set_shake(on)

    def set_flash(self, on: bool) -> None:
        set_flash(on)

    def set_palette(self, name: str | None) -> bool:
        if not self._resolver:
            return name is None
        if name is None:
            self._resolver.reset()
        else:
            self._resolver.set_base_name(name)
        return True

    def get_palette(self) -> str:
        return self._resolver.base_name if self._resolver else ""

    def render(self, surface: pygame.Surface) -> None:
        w, h = surface.get_size()
        fn = EFFECTS[self._effect_name]
        palette = self._resolver.palette if self._resolver else Palette()
        if self._effect_name in self._SCALE_EFFECTS:
            rw, rh = max(1, w // 2), max(1, h // 2)
            pixels = fn(self._time, rw, rh, palette)
            small = pygame.surfarray.make_surface(pixels.transpose(1, 0, 2))
            surf = pygame.transform.scale(small, (w, h))
        else:
            pixels = fn(self._time, w, h, palette)
            surf = pygame.surfarray.make_surface(pixels.transpose(1, 0, 2))
        surface.blit(surf, (0, 0))
