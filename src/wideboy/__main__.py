from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import signal
import time
from pathlib import Path
from typing import Any

import pygame

from . import __version__
from .config import Settings, load_settings
from .core.controller import DisplayController

os.environ["SDL_VIDEO_CENTERED"] = "1"

logger = logging.getLogger(__name__)

_MAX_FRAME_DT = 0.25  # seconds; longest step one frame may advance animations
_ERROR_LOG_INTERVAL = 60.0  # seconds between logged tracebacks from one source
_last_error: dict[str, float] = {}


def _log_throttled(key: str, message: str) -> None:
    """Log the current exception, at most once per interval for ``key``.

    A persistently failing effect or widget must not flood the journal at
    full fps.
    """
    now = time.monotonic()
    if now - _last_error.get(key, -_ERROR_LOG_INTERVAL) >= _ERROR_LOG_INTERVAL:
        _last_error[key] = now
        logger.exception(message)


def _setup_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="wideboy", description="RGB LED matrix dashboard")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--backend",
        choices=["emulator", "hardware"],
        default=None,
        help="Display backend (default: display.backend setting)",
    )
    parser.add_argument(
        "--test-pattern",
        action="store_true",
        help="Draw labelled colour bars per segment to verify wiring",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Project root holding settings, scenes, palettes and fonts (default: cwd)",
    )
    return parser


def _create_display(settings: Settings, backend: str):
    if backend == "hardware":
        from .display.hardware import HardwareDisplay

        return HardwareDisplay(settings)
    from .display.emulator import EmulatorDisplay

    return EmulatorDisplay(settings)


def _start_ha(settings: Settings, entity_ids: list[str]):
    ha_cfg = settings.homeassistant
    if not ha_cfg.host or not ha_cfg.token:
        return None
    from .services.homeassistant import HomeAssistantService

    svc = HomeAssistantService(
        host=ha_cfg.host,
        port=ha_cfg.port,
        token=ha_cfg.token,
        entity_ids=entity_ids,
        ssl=ha_cfg.ssl,
    )
    svc.start()
    return svc


def _start_mqtt(settings: Settings, controller: DisplayController):
    if not settings.mqtt.enabled:
        return None
    if not settings.mqtt.host:
        logger.warning("mqtt.enabled is set but mqtt.host is empty; MQTT disabled")
        return None
    from .services.mqtt_hass import MqttHassService

    svc = MqttHassService(settings.mqtt, controller)
    svc.start()
    return svc


def _render_frame(
    screen: pygame.Surface, controller: DisplayController, ha_service: Any, dt: float
) -> None:
    state = controller.state
    controller.expire_notification()
    screen.fill((0, 0, 0))
    if not state.power:
        return

    # A buggy effect or widget must not take down the whole display: skip
    # it for this frame and keep going.
    if state.palette_clock is not None:
        state.palette_clock.update(dt)
    try:
        state.background.update(dt)
        state.background.render(screen)
    except Exception:
        screen.fill((0, 0, 0))
        _log_throttled("background", "Background render failed; skipping frame")

    bg_level = state.brightness.background_level
    if bg_level < 1.0:
        k = int(255 * bg_level)
        screen.fill((k, k, k), special_flags=pygame.BLEND_RGB_MULT)

    if ha_service and state.tile_grids:
        snapshot = ha_service.snapshot
        for grid in state.tile_grids:
            try:
                grid.set_state(snapshot)
            except Exception:
                _log_throttled(f"state:{id(grid)}", "Tile grid state update failed")

    fg_level = state.brightness.foreground_level
    for widget in state.widgets:
        try:
            widget.update(dt)
            widget.render(screen, brightness=fg_level)
        except Exception:
            _log_throttled(
                f"widget:{id(widget)}", f"{type(widget).__name__} failed; skipping it this frame"
            )


async def run_loop(
    screen: pygame.Surface,
    display: Any,
    controller: DisplayController,
    ha_service: Any,
    mqtt_service: Any,
    settings: Settings,
    test_pattern: bool,
    stop_event: asyncio.Event,
) -> None:
    frame_time = 1.0 / settings.general.fps
    last = time.monotonic() - frame_time

    while not stop_event.is_set():
        for event in pygame.event.get():
            if event.type == pygame.QUIT or (
                event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE
            ):
                return

        frame_start = time.monotonic()
        # Real elapsed time, so animations keep pace when frames run long;
        # capped so a stall (or a suspended process) doesn't jump ahead.
        dt = min(_MAX_FRAME_DT, max(0.0, frame_start - last))
        last = frame_start

        if mqtt_service:
            mqtt_service.drain_commands()

        if test_pattern:
            from .display.remap import draw_test_pattern

            draw_test_pattern(screen, settings.display.matrix.remap.output_order)
        else:
            _render_frame(screen, controller, ha_service, dt)

        display.present(screen)

        elapsed = time.monotonic() - frame_start
        await asyncio.sleep(max(0.0, frame_time - elapsed))


async def async_main(args) -> None:
    if args.root is not None:
        os.chdir(args.root)
    settings = load_settings()
    _setup_logging(settings.general.log_level)

    from .backgrounds.procedural import set_extra_tags

    set_extra_tags(settings.effect_tags)

    backend = args.backend or settings.display.backend
    logger.info("wideboy v%s starting (backend=%s)", __version__, backend)

    pygame.init()
    pygame.mixer.quit()

    controller = DisplayController(settings)

    w = settings.display.canvas.width
    h = settings.display.canvas.height
    screen = pygame.display.set_mode((w, h))
    pygame.display.set_caption(f"wideboy v{__version__}")

    display = _create_display(settings, backend)
    display.start()

    ha_service = _start_ha(settings, controller.entity_ids)
    controller.ha_service = ha_service
    mqtt_service = _start_mqtt(settings, controller)

    stop_event = asyncio.Event()

    def _request_stop() -> None:
        if not stop_event.is_set():
            logger.info("Stop signal received, initiating shutdown")
            stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
            loop.add_signal_handler(sig, _request_stop)

    try:
        await run_loop(
            screen,
            display,
            controller,
            ha_service,
            mqtt_service,
            settings,
            args.test_pattern,
            stop_event,
        )
    finally:
        if mqtt_service:
            mqtt_service.stop()
        if ha_service:
            ha_service.stop()
        with contextlib.suppress(Exception):
            display.stop()
        with contextlib.suppress(Exception):
            pygame.quit()
        logger.info("Shutdown complete")


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()
    asyncio.run(async_main(args))


if __name__ == "__main__":
    main()
