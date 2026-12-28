"""Home Assistant control over MQTT (discovery, commands, retained state).

paho runs its network loop on its own thread. Its callbacks only enqueue
messages; :meth:`MqttHassService.drain_commands` applies them on the main
thread between frames, so the render loop never sees a half-applied change.

On the first connection the service reads back its own retained ``state``
topics and applies them before publishing anything, so whatever Home
Assistant last set survives a restart. The ``defaults:`` settings only apply
when nothing is retained.
"""

from __future__ import annotations

import contextlib
import json
import logging
import queue
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import paho.mqtt.client as mqtt

from .. import __version__
from ..config import INTERVAL_MAX, INTERVAL_MIN, SPEED_MAX, SPEED_MIN, MqttConfig
from ..core.controller import DisplayController

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EntitySpec:
    component: str
    object_id: str
    name: str
    discovery: dict[str, Any] = field(default_factory=dict)
    options: Callable[[DisplayController], list[str]] | None = None
    has_state: bool = True
    has_command: bool = True


ENTITIES: tuple[EntitySpec, ...] = (
    EntitySpec(
        "light",
        "light",
        "Display",
        {"schema": "json", "brightness": True, "brightness_scale": 100},
    ),
    EntitySpec(
        "number",
        "fg_brightness",
        "Foreground Brightness",
        {
            "min": 0,
            "max": 100,
            "step": 1,
            "unit_of_measurement": "%",
            "entity_category": "config",
        },
    ),
    EntitySpec(
        "number",
        "speed",
        "Speed",
        {"min": SPEED_MIN, "max": SPEED_MAX, "step": 0.1, "entity_category": "config"},
    ),
    EntitySpec(
        "number",
        "interval",
        "Rotation Interval",
        {
            "min": INTERVAL_MIN,
            "max": INTERVAL_MAX,
            "step": 5,
            "mode": "box",
            "unit_of_measurement": "s",
            "icon": "mdi:timer-sync-outline",
            "entity_category": "config",
        },
    ),
    EntitySpec(
        "switch",
        "shake",
        "Screen Shake",
        {"icon": "mdi:vibrate", "entity_category": "config"},
    ),
    EntitySpec(
        "switch",
        "flash",
        "Screen Flash",
        {"icon": "mdi:flash", "entity_category": "config"},
    ),
    EntitySpec("select", "scene", "Scene", options=DisplayController.available_scenes),
    EntitySpec("select", "effect", "Effect", options=DisplayController.available_effects),
    EntitySpec("select", "tag", "Tag", options=DisplayController.available_tags),
    EntitySpec("select", "palette", "Palette", options=DisplayController.available_palettes),
    EntitySpec(
        "sensor",
        "active_effect",
        "Active Effect",
        {"entity_category": "diagnostic", "icon": "mdi:animation-play"},
        has_command=False,
    ),
    EntitySpec("notify", "notify", "Notify", has_state=False),
)

OCCASION_PREFIX = "occasion_"


def occasion_entities(tags: list[str]) -> tuple[EntitySpec, ...]:
    """One on/off switch per occasion tag."""
    return tuple(
        EntitySpec(
            "switch",
            f"{OCCASION_PREFIX}{tag}",
            f"Occasion {tag.replace('_', ' ').title()}",
            {"icon": "mdi:calendar-star"},
        )
        for tag in tags
    )


# Which entity publishes each control's state.
CONTROL_ENTITY = {
    "power": "light",
    "brightness": "light",
    "fg_brightness": "fg_brightness",
    "speed": "speed",
    "interval": "interval",
    "shake": "shake",
    "flash": "flash",
    "scene": "scene",
    "effect": "effect",
    "tag": "tag",
    "palette": "palette",
    # "occasions" publishes every occasion switch; see _entities_for().
}

# Entities from earlier versions whose retained topics are cleared.
LEGACY_ENTITIES = (("number", "effect_speed"),)


class MqttHassService:
    RESTORE_WINDOW = 1.5  # seconds to collect retained state after connecting

    def __init__(self, config: MqttConfig, controller: DisplayController) -> None:
        self._config = config
        self._ctrl = controller
        self._base = config.device_id
        self._prefix = config.discovery_prefix
        self._client: mqtt.Client | None = None
        self._queue: queue.SimpleQueue[tuple[str, str, str]] = queue.SimpleQueue()

        self._online = False
        self._restored = False
        self._restore_deadline: float | None = None
        self._restore_values: dict[str, Any] = {}
        self._deferred: list[tuple[str, str]] = []
        self._last_active_effect: str | None = None
        self._entities = ENTITIES + occasion_entities(controller.occasion_tags)
        self._entity_by_id = {e.object_id: e for e in self._entities}

    # -- topics ------------------------------------------------------------

    def _topic(self, object_id: str, kind: str) -> str:
        return f"{self._base}/{object_id}/{kind}"

    @property
    def _status_topic(self) -> str:
        return f"{self._base}/status"

    def _discovery_topic(self, component: str, object_id: str) -> str:
        return f"{self._prefix}/{component}/{self._config.device_id}/{object_id}/config"

    # -- connection (paho thread) ------------------------------------------

    def start(self) -> None:
        cfg = self._config
        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=cfg.device_id,
        )
        if cfg.username:
            client.username_pw_set(cfg.username, cfg.password)
        client.will_set(self._status_topic, payload="offline", qos=1, retain=True)
        client.reconnect_delay_set(min_delay=1, max_delay=60)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        self._client = client
        client.connect_async(cfg.host, cfg.port, keepalive=60)
        client.loop_start()
        logger.info("MQTT connecting to %s:%d", cfg.host, cfg.port)

    def stop(self) -> None:
        client = self._client
        if client is None:
            return
        with contextlib.suppress(Exception):
            info = client.publish(self._status_topic, "offline", qos=1, retain=True)
            info.wait_for_publish(timeout=2)
        client.disconnect()
        client.loop_stop()
        logger.info("MQTT disconnected")

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code.is_failure:
            logger.error("MQTT connect failed: %s", reason_code)
            return
        logger.info("MQTT connected to %s:%d", self._config.host, self._config.port)
        client.subscribe(self._topic("+", "set"))
        if not self._restored:
            client.subscribe(self._topic("+", "state"))
        client.publish(self._status_topic, "online", qos=1, retain=True)
        self._queue.put(("connected", "", ""))

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code.is_failure:
            logger.warning("MQTT connection lost (%s); reconnecting", reason_code)
        self._queue.put(("disconnected", "", ""))

    def _on_message(self, client, userdata, msg) -> None:
        prefix = f"{self._base}/"
        if not msg.topic.startswith(prefix):
            return
        object_id, _, kind = msg.topic[len(prefix) :].partition("/")
        if kind not in ("set", "state"):
            return
        payload = msg.payload.decode("utf-8", errors="replace")
        logger.debug("MQTT recv: %s = %s", msg.topic, payload)
        self._queue.put((kind, object_id, payload))

    # -- main thread -------------------------------------------------------

    def drain_commands(self) -> None:
        """Apply queued MQTT messages. Call once per frame on the main thread."""
        while True:
            try:
                kind, object_id, payload = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                self._dispatch(kind, object_id, payload)
            except Exception:
                logger.exception("Error handling MQTT %s: %s = %s", kind, object_id, payload)

        if (
            not self._restored
            and self._restore_deadline is not None
            and time.monotonic() >= self._restore_deadline
        ):
            self._finish_restore()

        if self._restored and self._online:
            active = self._ctrl.active_effect
            if active != self._last_active_effect:
                self._publish_state("active_effect")

    def _dispatch(self, kind: str, object_id: str, payload: str) -> None:
        if kind == "connected":
            self._online = True
            if self._restored:
                self._publish_discovery()
                self._publish_all_states()
            else:
                self._restore_deadline = time.monotonic() + self.RESTORE_WINDOW
        elif kind == "disconnected":
            self._online = False
        elif kind == "state":
            if not self._restored:
                self._collect_restore(object_id, payload)
        elif kind == "set":
            if self._restored:
                self._handle_command(object_id, payload)
            else:
                self._deferred.append((object_id, payload))

    # -- restore -----------------------------------------------------------

    def _collect_restore(self, object_id: str, payload: str) -> None:
        if not payload:
            return
        try:
            if object_id == "effect_speed":  # renamed to "speed"; "speed" wins
                self._restore_values.setdefault("speed", float(payload))
                return
            values = self._decode(object_id, payload)
        except ValueError:
            logger.debug("Ignoring unparseable retained state %s = %s", object_id, payload)
            return
        # Earlier versions published light brightness on a 0-255 scale.
        b = values.get("brightness")
        if b is not None and b > 100:
            values["brightness"] = round(b * 100 / 255)
        # Each occasion switch retains its own state; merge them.
        if "occasions" in values:
            merged = self._restore_values.get("occasions", {})
            values["occasions"] = {**merged, **values["occasions"]}
        self._restore_values.update(values)

    def _finish_restore(self) -> None:
        if self._client:
            self._client.unsubscribe(self._topic("+", "state"))
        values, self._restore_values = self._restore_values, {}
        if values:
            changed = self._ctrl.apply_many(values)
            logger.info(
                "Restored from retained MQTT state: %s",
                ", ".join(f"{k}={getattr(self._ctrl.controls, k)}" for k in sorted(changed))
                or "(matches defaults)",
            )
        self._restored = True
        self._restore_deadline = None
        self._clear_legacy()
        self._publish_discovery()
        self._publish_all_states()
        deferred, self._deferred = self._deferred, []
        for object_id, payload in deferred:
            self._handle_command(object_id, payload)

    def _clear_legacy(self) -> None:
        if not self._client:
            return
        for component, object_id in LEGACY_ENTITIES:
            self._client.publish(self._discovery_topic(component, object_id), "", retain=True)
            self._client.publish(self._topic(object_id, "state"), "", retain=True)

    # -- commands ----------------------------------------------------------

    @staticmethod
    def _decode(object_id: str, payload: str) -> dict[str, Any]:
        """Turn an entity payload into control values. Raises ValueError."""
        if object_id == "light":
            data = json.loads(payload)
            if not isinstance(data, dict):
                raise ValueError("light payload must be a JSON object")
            out: dict[str, Any] = {}
            if "state" in data:
                out["power"] = str(data["state"]).upper() == "ON"
            if "brightness" in data:
                out["brightness"] = float(data["brightness"])
            return out
        if object_id in ("fg_brightness", "speed", "interval"):
            return {object_id: float(payload)}
        if object_id in ("scene", "effect", "tag", "palette"):
            return {object_id: payload.strip()}
        if object_id in ("shake", "flash"):
            state = payload.strip().upper()
            if state not in ("ON", "OFF"):
                raise ValueError("switch payload must be ON or OFF")
            return {object_id: state == "ON"}
        if object_id.startswith(OCCASION_PREFIX):
            state = payload.strip().upper()
            if state not in ("ON", "OFF"):
                raise ValueError("switch payload must be ON or OFF")
            return {"occasions": {object_id[len(OCCASION_PREFIX) :]: state == "ON"}}
        return {}

    def _handle_command(self, object_id: str, payload: str) -> None:
        spec = self._entity_by_id.get(object_id)
        if spec is None or not spec.has_command:
            logger.debug("Ignoring command for unknown entity: %s", object_id)
            return
        logger.info("MQTT command: %s = %s", object_id, payload[:100])
        if object_id == "notify":
            self._ctrl.notify(payload)
            return
        try:
            values = self._decode(object_id, payload)
        except ValueError:
            logger.warning("Invalid payload for %s: %s", object_id, payload)
            values = {}
        changed = self._ctrl.apply_many(values)
        if "scene" in changed:
            # Effect and tag options depend on the scene.
            self._publish_discovery()
        # Always echo the requested entity so HA resyncs after a rejection.
        to_publish = {oid for c in changed for oid in self._entities_for(c)} | {object_id}
        for oid in to_publish:
            self._publish_state(oid)

    def _entities_for(self, control: str) -> list[str]:
        """Entities that publish a control's state."""
        if control == "occasions":
            return [f"{OCCASION_PREFIX}{t}" for t in self._ctrl.occasion_tags]
        return [CONTROL_ENTITY[control]]

    # -- publishing --------------------------------------------------------

    def _device_info(self) -> dict[str, Any]:
        return {
            "identifiers": [self._config.device_id],
            "name": self._config.device_name,
            "manufacturer": "wideboy",
            "model": "768x64 LED Matrix",
            "sw_version": __version__,
        }

    def _discovery_payload(self, spec: EntitySpec) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": spec.name,
            "unique_id": f"{self._config.device_id}_{spec.object_id}",
            "device": self._device_info(),
            "origin": {"name": "wideboy", "sw_version": __version__},
            "availability_topic": self._status_topic,
            **spec.discovery,
        }
        if spec.has_state:
            payload["state_topic"] = self._topic(spec.object_id, "state")
        if spec.has_command:
            payload["command_topic"] = self._topic(spec.object_id, "set")
        if spec.options is not None:
            payload["options"] = spec.options(self._ctrl)
        return payload

    def _publish_discovery(self) -> None:
        if not self._client:
            return
        for spec in self._entities:
            topic = self._discovery_topic(spec.component, spec.object_id)
            self._client.publish(topic, json.dumps(self._discovery_payload(spec)), retain=True)
        logger.debug("Published discovery for %d entities", len(self._entities))

    def _encode_state(self, object_id: str) -> str | None:
        c = self._ctrl.controls
        if object_id == "light":
            return json.dumps({"state": "ON" if c.power else "OFF", "brightness": c.brightness})
        if object_id == "fg_brightness":
            return str(c.fg_brightness)
        if object_id == "speed":
            return f"{c.speed:g}"
        if object_id == "interval":
            return str(c.interval)
        if object_id == "shake":
            return "ON" if c.shake else "OFF"
        if object_id == "flash":
            return "ON" if c.flash else "OFF"
        if object_id in ("scene", "effect", "tag", "palette"):
            return str(getattr(c, object_id))
        if object_id == "active_effect":
            return self._ctrl.active_effect
        if object_id.startswith(OCCASION_PREFIX):
            return "ON" if object_id[len(OCCASION_PREFIX) :] in c.occasions else "OFF"
        return None

    def _publish_state(self, object_id: str) -> None:
        payload = self._encode_state(object_id)
        if payload is None or not self._client:
            return
        if object_id == "active_effect":
            self._last_active_effect = payload
        self._client.publish(self._topic(object_id, "state"), payload, retain=True)

    def _publish_all_states(self) -> None:
        for spec in self._entities:
            if spec.has_state:
                self._publish_state(spec.object_id)
