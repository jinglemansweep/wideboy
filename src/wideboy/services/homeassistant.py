from __future__ import annotations

import contextlib
import json
import logging
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)


class HomeAssistantService:
    """Mirrors HA entity states via the WebSocket ``subscribe_entities`` API.

    Runs on a background thread. The subscription delivers the initial state
    of every entity followed by deltas. Reconnects back off exponentially.
    """

    _PING_INTERVAL = 30
    _PING_TIMEOUT = 90
    _CONNECT_TIMEOUT = 10
    _RETRY_MIN = 5.0
    _RETRY_MAX = 60.0

    def __init__(
        self,
        host: str,
        port: int,
        token: str,
        entity_ids: list[str],
        ssl: bool = False,
    ) -> None:
        self.host = host
        self.port = port
        self.token = token
        self.ssl = ssl
        self._ws_url = f"{'wss' if ssl else 'ws'}://{host}:{port}/api/websocket"

        self._entity_ids = list(entity_ids)
        self._snapshot: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._resubscribe = threading.Event()
        self._thread: threading.Thread | None = None
        self._ws: Any = None

    @property
    def entity_ids(self) -> list[str]:
        with self._lock:
            return list(self._entity_ids)

    @property
    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return dict(self._snapshot)

    def set_entity_ids(self, entity_ids: list[str]) -> None:
        """Change the subscribed entities (e.g. after a scene change)."""
        with self._lock:
            if list(entity_ids) == self._entity_ids:
                return
            self._entity_ids = list(entity_ids)
        logger.info("HA entity list changed (%d entities), resubscribing", len(entity_ids))
        self._resubscribe.set()
        self._close_ws()

    def start(self) -> None:
        if not self.host or not self.token:
            logger.warning("HA not configured (host/token empty), skipping")
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="ha-ws")
        self._thread.start()
        logger.info("HA service started")

    def stop(self) -> None:
        self._stop.set()
        self._close_ws()
        if self._thread:
            self._thread.join(timeout=3)
        logger.info("HA service stopped")

    def _close_ws(self) -> None:
        ws = self._ws
        if ws is not None:
            with contextlib.suppress(Exception):
                ws.close()

    # -- connection loop ---------------------------------------------------

    def _run(self) -> None:
        delay = self._RETRY_MIN
        while not self._stop.is_set():
            try:
                authenticated = self._session()
            except Exception as exc:
                logger.warning("HA WebSocket error: %s", exc)
                authenticated = False
            finally:
                self._ws = None
            if self._stop.is_set():
                break
            if self._resubscribe.is_set():
                self._resubscribe.clear()
                delay = self._RETRY_MIN
                continue
            if authenticated:
                delay = self._RETRY_MIN
            logger.info("HA reconnecting in %.0fs", delay)
            self._stop.wait(delay)
            delay = min(delay * 2, self._RETRY_MAX)

    def _session(self) -> bool:
        """Run one connection until it drops. Returns True if auth succeeded."""
        import websocket

        ws = websocket.WebSocket()
        self._ws = ws
        try:
            ws.connect(self._ws_url, timeout=self._CONNECT_TIMEOUT)
            ws.settimeout(self._PING_INTERVAL)

            hello = json.loads(ws.recv())
            if hello.get("type") != "auth_required":
                logger.error("Unexpected HA handshake message: %s", hello)
                return False
            ws.send(json.dumps({"type": "auth", "access_token": self.token}))
            result = json.loads(ws.recv())
            if result.get("type") != "auth_ok":
                logger.error("HA auth failed: %s", result.get("message", result))
                return False
            logger.info("HA WebSocket authenticated")

            self._resubscribe.clear()
            entity_ids = self.entity_ids
            with self._lock:
                self._snapshot = {k: v for k, v in self._snapshot.items() if k in entity_ids}
            if entity_ids:
                ws.send(
                    json.dumps({"id": 1, "type": "subscribe_entities", "entity_ids": entity_ids})
                )
                logger.info("Subscribing to %d entities", len(entity_ids))

            self._recv_loop(ws, websocket.WebSocketTimeoutException)
            return True
        finally:
            with contextlib.suppress(Exception):
                ws.close()

    def _recv_loop(self, ws: Any, timeout_exc: type[Exception]) -> None:
        ping_id = 2
        last_msg_time = time.monotonic()
        while not self._stop.is_set() and not self._resubscribe.is_set():
            try:
                raw = ws.recv()
            except timeout_exc:
                idle = time.monotonic() - last_msg_time
                if idle > self._PING_TIMEOUT:
                    logger.warning("HA WebSocket idle for %.0fs, reconnecting", idle)
                    return
                ws.send(json.dumps({"id": ping_id, "type": "ping"}))
                ping_id += 1
                continue
            if not raw:
                return  # closed
            last_msg_time = time.monotonic()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                logger.debug("HA sent non-JSON message: %.100s", raw)
                continue
            self._handle_ws_message(msg)

    # -- messages ----------------------------------------------------------

    @staticmethod
    def _normalize_entity(state_data: dict[str, Any]) -> dict[str, Any]:
        return {
            "state": state_data.get("s", state_data.get("state")),
            "attributes": state_data.get("a", state_data.get("attributes", {})),
            "last_changed": state_data.get("lc", state_data.get("last_changed")),
            "last_updated": state_data.get("lu", state_data.get("last_updated")),
            "entity_id": state_data.get("entity_id"),
        }

    def _handle_ws_message(self, msg: dict[str, Any]) -> None:
        msg_type = msg.get("type")
        if msg_type == "result":
            if msg.get("id") == 1:
                if msg.get("success"):
                    logger.info("HA entity subscription confirmed")
                else:
                    logger.error(
                        "HA entity subscription failed: %s", msg.get("error", "unknown error")
                    )
        elif msg_type == "event":
            event = msg.get("event", {})
            for entity_id, state_data in event.get("a", {}).items():
                normalized = self._normalize_entity(state_data)
                normalized["entity_id"] = entity_id
                with self._lock:
                    self._snapshot[entity_id] = normalized
                logger.debug("HA entity: %s = %s", entity_id, normalized.get("state"))
            for entity_id, change_data in event.get("c", {}).items():
                if not isinstance(change_data, dict):
                    continue
                added = change_data.get("+")
                removed = change_data.get("-")
                normalized = self._normalize_entity(added) if isinstance(added, dict) else None
                removed_attrs = removed.get("a", []) if isinstance(removed, dict) else []
                if normalized is None and not removed_attrs:
                    continue
                with self._lock:
                    updated = dict(self._snapshot.get(entity_id, {}))
                    attrs = dict(updated.get("attributes", {}))
                    for name in removed_attrs:
                        attrs.pop(name, None)
                    if normalized is not None:
                        if normalized["state"] is not None:
                            updated["state"] = normalized["state"]
                        attrs.update(normalized["attributes"] or {})
                    updated["attributes"] = attrs
                    self._snapshot[entity_id] = updated
                logger.debug("HA entity changed: %s = %s", entity_id, updated.get("state"))
            for entity_id in event.get("r", []):
                with self._lock:
                    self._snapshot.pop(entity_id, None)
        else:
            logger.debug("HA unhandled message type: %s", msg_type)
