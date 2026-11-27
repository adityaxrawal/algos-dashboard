"""In-memory WebSocket broadcast hubs for live market ticks and worker telemetry."""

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
        self._logs: deque[dict[str, Any]] = deque(maxlen=max_logs)
        self._log_lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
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
        if not self._clients:
            return
        if self._loop is not None and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._broadcast(msg), self._loop)

    async def _broadcast(self, msg: dict[str, Any]) -> None:
        text = json.dumps(msg, default=str)
        clients = list(self._clients)
        if not clients:
            return
        results = await asyncio.gather(
            *(asyncio.wait_for(ws.send_text(text), timeout=2.0) for ws in clients),
            return_exceptions=True,
        )
        for ws, res in zip(clients, results):
            if isinstance(res, Exception):
                self._clients.discard(ws)

    def recent_logs(self, worker: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        with self._log_lock:
            items = list(self._logs)
        if worker and worker != "all":
            items = [m for m in items if m.get("worker") == worker]
        return items[-limit:]


class MarketFeedHub:
    """Manages WebSocket subscribers for /ws/market and polls Dhan quotes when active."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._subscriptions: dict[WebSocket, list[str]] = {}
        self._task: asyncio.Task | None = None

    async def connect(self, ws: WebSocket, symbols: list[str] | None = None) -> None:
        await ws.accept()
        self._clients.add(ws)
        self._subscriptions[ws] = symbols or []
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._poll_loop())

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)
        self._subscriptions.pop(ws, None)

    def update_subscription(self, ws: WebSocket, symbols: list[str]) -> None:
        self._subscriptions[ws] = symbols

    async def _poll_loop(self) -> None:
        from .dhan_market import DhanMarketService

        svc = DhanMarketService(ttl_seconds=1.0)
        while self._clients:
            try:
                all_syms: list[str] = []
                for syms in self._subscriptions.values():
                    for s in syms:
                        if s not in all_syms:
                            all_syms.append(s)
                snap = await asyncio.to_thread(svc.quotes, all_syms or None)
                all_quotes = snap.get("quotes") or []
                clients = list(self._clients)

                def _payload_for(ws: WebSocket, snap: dict[str, Any] = snap, all_quotes: list[dict[str, Any]] = all_quotes) -> str:
                    sub = self._subscriptions.get(ws)
                    if sub:
                        sub_set = set(sub)
                        filtered = [q for q in all_quotes if q.get("symbol") in sub_set]
                        client_snap = {**snap, "quotes": filtered}
                    else:
                        client_snap = snap
                    return json.dumps({"type": "quotes", **client_snap}, default=str)

                results = await asyncio.gather(
                    *(asyncio.wait_for(ws.send_text(_payload_for(ws)), timeout=2.0) for ws in clients),
                    return_exceptions=True,
                )
                for ws, res in zip(clients, results):
                    if isinstance(res, Exception):
                        self.disconnect(ws)
            except Exception as exc:  # noqa: BLE001
                logger.debug("market poll loop error: %s", exc)
            await asyncio.sleep(2.0)


TELEMETRY_BUS = TelemetryBus()
MARKET_HUB = MarketFeedHub()
