from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from conftest import make_controller

from wideboy.config import MqttConfig
from wideboy.services.mqtt_hass import MqttHassService


@pytest.fixture
def svc(scenes):
    cfg = MqttConfig(
        enabled=True,
        host="localhost",
        device_id="test_display",
        device_name="Test Display",
    )
    service = MqttHassService(cfg, make_controller(scenes))
    service._client = MagicMock()
    return service


def _msg(topic: str, payload: str | bytes):
    if isinstance(payload, str):
        payload = payload.encode()
    return SimpleNamespace(topic=topic, payload=payload)


def _restored(svc) -> MqttHassService:
    """Finish the startup restore with nothing retained."""
    _restored_raw(svc)
    svc._client.reset_mock()
    return svc


def _restored_raw(svc) -> MqttHassService:
    """Finish the startup restore, keeping what it published."""
    svc._dispatch("connected", "", "")
    svc._restore_deadline = 0
    svc.drain_commands()
    return svc


def _send(svc, object_id: str, payload: str) -> None:
    svc._on_message(None, None, _msg(f"test_display/{object_id}/set", payload))
    svc.drain_commands()


def _published(svc) -> dict[str, str]:
    return {c.args[0]: c.args[1] for c in svc._client.publish.call_args_list}


# -- threading ---------------------------------------------------------------


def test_messages_are_queued_not_applied(svc):
    _restored(svc)
    svc._on_message(None, None, _msg("test_display/tag/set", "retro"))
    assert svc._ctrl.controls.tag == "all"  # nothing applied on the paho thread
    svc.drain_commands()
    assert svc._ctrl.controls.tag == "retro"


def test_foreign_topics_ignored(svc):
    _restored(svc)
    svc._on_message(None, None, _msg("other/tag/set", "retro"))
    svc._on_message(None, None, _msg("test_display/tag/config", "retro"))
    svc.drain_commands()
    assert svc._ctrl.controls.tag == "all"


# -- restore -----------------------------------------------------------------


def test_restore_applies_retained_state_in_order(svc):
    svc._dispatch("connected", "", "")
    for object_id, payload in [
        ("effect", "plasma"),
        ("palette", "ocean"),
        ("scene", "single"),
        ("light", json.dumps({"state": "OFF", "brightness": 30})),
        ("speed", "2"),
        ("active_effect", "tetris"),
    ]:
        svc._on_message(None, None, _msg(f"test_display/{object_id}/state", payload))
    svc.drain_commands()
    assert svc._ctrl.controls.scene == "rotate"  # still inside the restore window

    svc._restore_deadline = 0
    svc.drain_commands()
    c = svc._ctrl.controls
    assert (c.scene, c.effect, c.palette, c.speed) == ("single", "plasma", "ocean", 2.0)
    assert (c.power, c.brightness) == (False, 30)
    svc._client.unsubscribe.assert_called_once_with("test_display/+/state")
    published = _published(svc)
    assert published["test_display/effect/state"] == "plasma"
    assert "homeassistant/select/test_display/effect/config" in published


def test_restore_migrates_legacy_values(svc):
    svc._dispatch("connected", "", "")
    svc._on_message(None, None, _msg("test_display/effect_speed/state", "2.5"))
    svc._on_message(
        None, None, _msg("test_display/light/state", json.dumps({"state": "ON", "brightness": 255}))
    )
    svc._restore_deadline = 0
    svc.drain_commands()
    assert svc._ctrl.controls.speed == 2.5
    assert svc._ctrl.controls.brightness == 100
    published = _published(svc)
    assert published["homeassistant/number/test_display/effect_speed/config"] == ""


def test_restore_ignores_bad_values(svc):
    svc._dispatch("connected", "", "")
    svc._on_message(None, None, _msg("test_display/tag/state", "no-such-tag"))
    svc._on_message(None, None, _msg("test_display/light/state", "not json"))
    svc._restore_deadline = 0
    svc.drain_commands()
    assert svc._ctrl.controls.tag == "all"
    assert svc._ctrl.controls.power is True


def test_commands_during_restore_are_deferred(svc):
    svc._dispatch("connected", "", "")
    svc._on_message(None, None, _msg("test_display/tag/state", "calm"))
    svc._on_message(None, None, _msg("test_display/tag/set", "retro"))
    svc.drain_commands()
    assert svc._ctrl.controls.tag == "all"
    svc._restore_deadline = 0
    svc.drain_commands()
    assert svc._ctrl.controls.tag == "retro"  # the newer command wins


def test_restore_occasions_before_tag(svc):
    svc._dispatch("connected", "", "")
    # The tag arrives first, but needs its occasion switched on.
    svc._on_message(None, None, _msg("test_display/tag/state", "festive"))
    svc._on_message(None, None, _msg("test_display/occasion_festive/state", "ON"))
    svc._on_message(None, None, _msg("test_display/occasion_gone/state", "ON"))
    svc._restore_deadline = 0
    svc.drain_commands()
    assert svc._ctrl.controls.occasions == ["festive"]
    assert svc._ctrl.controls.tag == "festive"


def test_reconnect_republishes_without_restore(svc):
    _restored(svc)
    svc._dispatch("disconnected", "", "")
    svc._dispatch("connected", "", "")
    svc._client.unsubscribe.assert_not_called()
    assert "test_display/tag/state" in _published(svc)


# -- commands ----------------------------------------------------------------


def test_light_command(svc):
    _restored(svc)
    _send(svc, "light", json.dumps({"state": "ON", "brightness": 50}))
    assert svc._ctrl.state.brightness.background_level == pytest.approx(0.5)
    _send(svc, "light", json.dumps({"state": "OFF"}))
    assert svc._ctrl.state.power is False
    assert json.loads(_published(svc)["test_display/light/state"]) == {
        "state": "OFF",
        "brightness": 50,
    }


def test_invalid_payloads_leave_state_and_resync(svc):
    _restored(svc)
    _send(svc, "light", "not json")
    _send(svc, "fg_brightness", "not_a_number")
    assert svc._ctrl.controls.power is True
    published = _published(svc)
    assert published["test_display/fg_brightness/state"] == "80"
    assert "test_display/light/state" in published


def test_tag_command_republishes_effect(svc):
    _restored(svc)
    _send(svc, "effect", "tetris")
    svc._client.reset_mock()
    _send(svc, "tag", "retro")
    published = _published(svc)
    assert published["test_display/tag/state"] == "retro"
    assert published["test_display/effect/state"] == "auto"


def test_occasion_switch(svc):
    _restored(svc)
    _send(svc, "occasion_festive", "ON")
    assert svc._ctrl.controls.occasions == ["festive"]
    assert _published(svc)["test_display/occasion_festive/state"] == "ON"
    _send(svc, "tag", "festive")
    svc._client.reset_mock()
    _send(svc, "occasion_festive", "OFF")
    published = _published(svc)
    assert published["test_display/occasion_festive/state"] == "OFF"
    assert published["test_display/tag/state"] == "all"


def test_bad_occasion_payload_resyncs(svc):
    _restored(svc)
    _send(svc, "occasion_festive", "maybe")
    assert svc._ctrl.controls.occasions == []
    assert _published(svc)["test_display/occasion_festive/state"] == "OFF"


def test_unconfigured_occasion_ignored(svc):
    _restored(svc)
    _send(svc, "occasion_halloween", "ON")
    assert svc._ctrl.controls.occasions == []
    svc._client.publish.assert_not_called()


def test_rejected_scene_is_echoed_back(svc):
    _restored(svc)
    _send(svc, "scene", "../../etc/passwd")
    assert svc._ctrl.controls.scene == "rotate"
    assert _published(svc)["test_display/scene/state"] == "rotate"


def test_scene_change_republishes_discovery(svc):
    _restored(svc)
    _send(svc, "scene", "single")
    published = _published(svc)
    payload = json.loads(published["homeassistant/select/test_display/tag/config"])
    assert payload["options"] == ["all", *sorted(svc._ctrl.state.background.effect_tags())]


def test_notify(svc):
    _restored(svc)
    _send(svc, "notify", "Hello world!")
    assert svc._ctrl.state.notification["text"] == "Hello world!"


def test_active_effect_published_on_change(svc):
    _restored(svc)
    svc.drain_commands()
    svc._client.publish.assert_not_called()  # already published after restore
    svc._ctrl.apply("effect", "tetris")  # e.g. rotation, outside MQTT
    svc.drain_commands()
    assert _published(svc)["test_display/active_effect/state"] == "tetris"
    svc._client.reset_mock()
    svc.drain_commands()
    svc._client.publish.assert_not_called()


# -- discovery ---------------------------------------------------------------


def test_discovery_payloads(svc):
    by_id = {e.object_id: svc._discovery_payload(e) for e in svc._entities}
    light = by_id["light"]
    assert light["unique_id"] == "test_display_light"
    assert light["brightness_scale"] == 100
    assert light["command_topic"] == "test_display/light/set"
    assert light["availability_topic"] == "test_display/status"
    assert light["device"]["identifiers"] == ["test_display"]
    assert by_id["speed"]["max"] == 5.0
    assert "state_topic" not in by_id["notify"]
    assert "command_topic" not in by_id["active_effect"]
    assert by_id["scene"]["options"] == ["broken", "rotate", "single"]
    effects = by_id["effect"]["options"]
    assert effects[0] == "auto" and "plasma" in effects
    assert by_id["palette"]["options"][0] == "auto"
    occasion = by_id["occasion_festive"]
    assert occasion["name"] == "Occasion Festive"
    assert occasion["command_topic"] == "test_display/occasion_festive/set"
    assert occasion["state_topic"] == "test_display/occasion_festive/state"
    published = _published(_restored_raw(svc))
    assert "homeassistant/switch/test_display/occasion_festive/config" in published
    assert published["test_display/occasion_festive/state"] == "OFF"


def test_stop_publishes_offline(svc):
    svc.stop()
    first = svc._client.publish.call_args_list[0]
    assert first.args[:2] == ("test_display/status", "offline")
    svc._client.disconnect.assert_called_once()


def test_interval_entity(svc):
    by_id = {e.object_id: svc._discovery_payload(e) for e in svc._entities}
    assert (by_id["interval"]["min"], by_id["interval"]["max"]) == (5, 3600)
    assert MqttHassService._decode("interval", "30") == {"interval": 30.0}
    svc._ctrl.apply("interval", 30)
    assert svc._encode_state("interval") == "30"


def test_shake_switch_entity(svc):
    by_id = {e.object_id: svc._discovery_payload(e) for e in svc._entities}
    assert by_id["shake"]["command_topic"] == "test_display/shake/set"
    assert MqttHassService._decode("shake", "on") == {"shake": True}
    with pytest.raises(ValueError):
        MqttHassService._decode("shake", "maybe")
    assert svc._encode_state("shake") == "OFF"


def test_flash_switch_entity(svc):
    by_id = {e.object_id: svc._discovery_payload(e) for e in svc._entities}
    assert by_id["flash"]["command_topic"] == "test_display/flash/set"
    assert MqttHassService._decode("flash", "ON") == {"flash": True}
    assert MqttHassService._decode("flash", "off") == {"flash": False}
    with pytest.raises(ValueError):
        MqttHassService._decode("flash", "maybe")
    assert svc._encode_state("flash") == "OFF"


@pytest.mark.parametrize("payload", ["inf", "-inf", "nan"])
def test_non_finite_numbers_rejected_and_resynced(svc, payload):
    _restored(svc)
    for object_id in ("speed", "interval", "fg_brightness"):
        _send(svc, object_id, payload)
    _send(svc, "light", '{"brightness": Infinity}')  # json.loads accepts it
    c = svc._ctrl.controls
    assert (c.speed, c.interval, c.fg_brightness, c.brightness) == (1.0, 60, 80, 80)
    published = _published(svc)
    assert published["test_display/speed/state"] == "1"
    assert published["test_display/interval/state"] == "60"
