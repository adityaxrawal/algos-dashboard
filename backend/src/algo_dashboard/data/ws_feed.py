"""In-memory WebSocket broadcast hub for worker telemetry."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections import deque
from datetime import datetime
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class TelemetryBus:
    """Thread-safe pub/sub + ring buffer for worker heartbeats, orders, fills, and logs."""

    def __init__(self, max_logs: int = 500) -> None:
        self._clients: set[WebSocket] = set()
        self._clients_lock = threading.Lock()
        self._logs: deque[dict[str, Any]] = deque(maxlen=max_logs)
        self._log_lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._listeners: list[Any] = []  # callables receiving every emitted msg

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def add_listener(self, fn) -> None:
        """Register a non-WebSocket consumer (e.g. the /api/v1/ws/stream hub)."""
        with self._clients_lock:
            self._listeners.append(fn)

    def remove_listener(self, fn) -> None:
        with self._clients_lock:
            if fn in self._listeners:
                self._listeners.remove(fn)

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        with self._clients_lock:
            self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        with self._clients_lock:
            self._clients.discard(ws)

    def emit(self, event_type: str, payload: dict[str, Any], worker: str = "system", level: str = "info") -> None:
        msg = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "type": event_type,
            "worker": worker,
            "level": level,
            "data": payload,
        }
        if event_type in ("log", "alert", "order", "fill", "rejection", "job"):
            with self._log_lock:
                self._logs.append(msg)
        with self._clients_lock:
            listeners = list(self._listeners)
            has_clients = bool(self._clients)
        for fn in listeners:
            try:
                fn(msg)
            except Exception:  # a listener must never break emit
                logger.debug("telemetry listener failed", exc_info=True)
        if not has_clients:
            return
        loop = self._loop
        if loop is not None and loop.is_running():
            try:
                fut = asyncio.run_coroutine_threadsafe(self._broadcast(msg), loop)
                fut.add_done_callback(_log_broadcast_error)
            except RuntimeError:
                pass

    async def _broadcast(self, msg: dict[str, Any]) -> None:
        text = json.dumps(msg, default=str)
        with self._clients_lock:
            clients = list(self._clients)
        if not clients:
            return
        results = await asyncio.gather(
            *(asyncio.wait_for(ws.send_text(text), timeout=2.0) for ws in clients),
            return_exceptions=True,
        )
        dead = [ws for ws, res in zip(clients, results) if isinstance(res, Exception)]
        if dead:
            with self._clients_lock:
                for ws in dead:
                    self._clients.discard(ws)

    def recent_logs(self, worker: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        with self._log_lock:
            items = list(self._logs)
        if worker and worker != "all":
            items = [m for m in items if m.get("worker") == worker]
        return items[-limit:]


def _log_broadcast_error(fut) -> None:
    try:
        exc = fut.exception()
    except Exception:  # noqa: BLE001
        return
    if exc is not None:
        logger.debug("TelemetryBus broadcast failed: %s", exc)


TELEMETRY_BUS = TelemetryBus()
