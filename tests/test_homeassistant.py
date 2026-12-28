from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from wideboy.services.homeassistant import HomeAssistantService


def _svc(entity_ids=("sensor.a",)) -> HomeAssistantService:
    return HomeAssistantService(host="ha", port=8123, token="t", entity_ids=list(entity_ids))


def _run_with_sessions(svc: HomeAssistantService, results: list) -> list[float]:
    """Run the reconnect loop over canned session results; return the waits."""
    waits: list[float] = []
    sessions = iter(results)

    def session():
        try:
            r = next(sessions)
        except StopIteration:
            svc._stop.set()
            return False
        if isinstance(r, Exception):
            raise r
        return r

    def wait(delay):
        waits.append(delay)
        return False

    with (
        patch.object(svc, "_session", side_effect=session),
        patch.object(svc._stop, "wait", side_effect=wait),
    ):
        svc._run()
    return waits


def test_failed_sessions_back_off_exponentially():
    svc = _svc()
    waits = _run_with_sessions(svc, [False, False, OSError("refused"), False, False, False])
    assert waits == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0]


def test_successful_session_resets_backoff():
    svc = _svc()
    waits = _run_with_sessions(svc, [False, False, True, False])
    assert waits == [5.0, 10.0, 5.0, 10.0]


def _fake_ws(messages: list[dict]):
    import websocket

    ws = MagicMock()
    ws.recv.side_effect = [json.dumps(m) for m in messages] + [""]
    return ws, websocket


def test_auth_failure_returns_false():
    svc = _svc()
    ws, websocket = _fake_ws([{"type": "auth_required"}, {"type": "auth_invalid"}])
    with patch.object(websocket, "WebSocket", return_value=ws):
        assert svc._session() is False
    ws.close.assert_called()


def test_session_subscribes_and_tracks_states():
    svc = _svc(["sensor.a"])
    ws, websocket = _fake_ws(
        [
            {"type": "auth_required"},
            {"type": "auth_ok"},
            {"type": "result", "id": 1, "success": True},
            {"type": "event", "event": {"a": {"sensor.a": {"s": "21", "a": {"unit": "C"}}}}},
            {"type": "event", "event": {"c": {"sensor.a": {"+": {"s": "22"}}}}},
        ]
    )
    with patch.object(websocket, "WebSocket", return_value=ws):
        assert svc._session() is True
    sent = [json.loads(c.args[0]) for c in ws.send.call_args_list]
    assert sent[1] == {"id": 1, "type": "subscribe_entities", "entity_ids": ["sensor.a"]}
    assert svc.snapshot["sensor.a"]["state"] == "22"
    assert svc.snapshot["sensor.a"]["attributes"] == {"unit": "C"}


def test_set_entity_ids_triggers_resubscribe():
    svc = _svc(["sensor.a"])
    svc._ws = MagicMock()
    svc.set_entity_ids(["sensor.a"])
    assert not svc._resubscribe.is_set()
    svc.set_entity_ids(["sensor.b"])
    assert svc._resubscribe.is_set()
    svc._ws.close.assert_called_once()
    assert svc.entity_ids == ["sensor.b"]


def test_change_event_removes_attributes():
    svc = _svc()
    svc._handle_ws_message(
        {
            "type": "event",
            "event": {"a": {"sensor.a": {"s": "1", "a": {"unit": "W", "icon": "mdi:x"}}}},
        }
    )
    svc._handle_ws_message(
        {
            "type": "event",
            "event": {"c": {"sensor.a": {"+": {"s": "2"}, "-": {"a": ["icon"]}}}},
        }
    )
    entity = svc.snapshot["sensor.a"]
    assert entity["state"] == "2"
    assert entity["attributes"] == {"unit": "W"}

    # A removal on its own is applied too.
    svc._handle_ws_message({"type": "event", "event": {"c": {"sensor.a": {"-": {"a": ["unit"]}}}}})
    assert svc.snapshot["sensor.a"]["attributes"] == {}
    assert svc.snapshot["sensor.a"]["state"] == "2"
