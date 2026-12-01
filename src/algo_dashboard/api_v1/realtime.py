"""RT-01: `WS /api/v1/ws/stream` — sequenced channels with resume + heartbeat.

Frame contract (docs/api/reference.md §4.2 Real-time):

    { "seq": 18421, "channel": "jobs", "ts": "…Z",
      "type": "snapshot|delta|heartbeat", "data": {…} }

- `seq` is a shared monotonic counter of **delta** frames (snapshots and
  heartbeats carry the current seq without consuming it), so clients detect
  gaps as `seq > last_seq + 1` and send `{"op":"resume","from_seq":N}`.
- The server keeps a ring buffer (default 2 000 deltas); a resume beyond the
  ring is answered with fresh snapshots instead.
- Heartbeats every `heartbeat_s` (default 15 s) so dead connections are
  noticed by both sides.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections import deque
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from ..config import Settings

logger = logging.getLogger(__name__)

VALID_CHANNELS = ("jobs", "system", "positions", "pnl", "orders", "deployment", "market")

router = APIRouter()


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def channel_for(msg: dict[str, Any]) -> str | None:
    """Map a telemetry-bus message to an RT-01 channel (None = not forwarded)."""
    kind = msg.get("type")
    if kind == "job":
        return "jobs"
    if kind == "alert":
        return "system"
    if kind in ("deployment", "positions", "pnl", "orders"):
        return kind
    return None  # market channel arrives with its milestone


class StreamHub:
    def __init__(self, ring_size: int = 2000, default_heartbeat_s: float = 15.0) -> None:
        self._seq = 0
        self._ring: deque[dict[str, Any]] = deque(maxlen=ring_size)
        self._clients: dict[WebSocket, set[str]] = {}
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self.default_heartbeat_s = default_heartbeat_s
        self._snapshot_providers: dict[str, Callable[[], Any]] = {}

    # ---- wiring -----------------------------------------------------------

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def set_snapshot_provider(self, channel: str, fn: Callable[[], Any]) -> None:
        self._snapshot_providers[channel] = fn

    # ---- delta path (called from any thread via the telemetry bus) --------

    def on_telemetry(self, msg: dict[str, Any]) -> None:
        channel = channel_for(msg)
        if channel is None:
            return
        with self._lock:
            self._seq += 1
            frame = {
                "seq": self._seq,
                "channel": channel,
                "ts": _now_iso(),
                "type": "delta",
                "data": msg,
            }
            self._ring.append(frame)
            has_clients = bool(self._clients)
        if has_clients:
            self._schedule_broadcast(frame)

    def _schedule_broadcast(self, frame: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or not loop.is_running():
            return
        try:
            fut = asyncio.run_coroutine_threadsafe(self._broadcast(frame), loop)
            fut.add_done_callback(self._log_broadcast_error)
        except RuntimeError:
            pass

    @staticmethod
    def _log_broadcast_error(fut) -> None:
        try:
            exc = fut.exception()
        except Exception:  # noqa: BLE001
            return
        if exc is not None:
            logger.debug("rt-01 broadcast failed: %s", exc)

    async def _broadcast(self, frame: dict[str, Any]) -> None:
        with self._lock:
            targets = [(ws, chans) for ws, chans in self._clients.items() if frame["channel"] in chans]
        text = json.dumps(frame, default=str)
        results = await asyncio.gather(
            *(asyncio.wait_for(ws.send_text(text), timeout=2.0) for ws, _ in targets),
            return_exceptions=True,
        )
        dead = [ws for (ws, _), res in zip(targets, results) if isinstance(res, Exception)]
        for ws in dead:
            self.unregister(ws)

    # ---- client lifecycle --------------------------------------------------

    def register(self, ws: WebSocket, channels: set[str]) -> None:
        with self._lock:
            self._clients[ws] = channels

    def unregister(self, ws: WebSocket) -> None:
        with self._lock:
            self._clients.pop(ws, None)

    def current_seq(self) -> int:
        with self._lock:
            return self._seq

    def snapshot_frames(self, channels: set[str]) -> list[dict[str, Any]]:
        """State frames as of the current seq (do not consume seq)."""
        with self._lock:
            seq = self._seq
        frames: list[dict[str, Any]] = []
        for channel in sorted(channels):
            provider = self._snapshot_providers.get(channel)
            if provider is None:
                continue
            try:
                data = provider()
            except Exception:
                logger.debug("snapshot provider failed for %s", channel, exc_info=True)
                data = {"error": "snapshot_unavailable"}
            frames.append({"seq": seq, "channel": channel, "ts": _now_iso(), "type": "snapshot", "data": data})
        return frames

    def replay(self, from_seq: int, channels: set[str]) -> tuple[str, list[dict[str, Any]]]:
        """Resume: ('frames', deltas) when the ring covers from_seq, else ('snapshots', …)."""
        with self._lock:
            ring = [f for f in self._ring if f["seq"] > from_seq and f["channel"] in channels]
            oldest = self._ring[0]["seq"] if self._ring else self._seq + 1
        if self._ring and from_seq < oldest - 1:
            return "snapshots", self.snapshot_frames(channels)
        return "frames", ring

    def heartbeat_frame(self) -> dict[str, Any]:
        return {"seq": self.current_seq(), "channel": "all", "ts": _now_iso(), "type": "heartbeat", "data": {}}


hub = StreamHub()


# ---- the endpoint ----------------------------------------------------------


@router.websocket("/api/v1/ws/stream")
async def ws_stream(
    ws: WebSocket,
    channels: str = "jobs,system",
    token: str | None = Query(default=None),
    heartbeat_s: float | None = Query(default=None),
) -> None:
    settings = Settings.load()
    header_token = ws.headers.get("x-algo-token") or ""
    bearer = ws.headers.get("authorization", "")
    bearer = bearer[7:].strip() if bearer.lower().startswith("bearer ") else ""
    supplied = token or header_token or bearer
    if settings.api_token and supplied != settings.api_token:
        # accept first so the application close code reaches the client
        await ws.accept()
        await ws.close(code=4401)
        return

    wanted = {c.strip() for c in channels.split(",") if c.strip()}
    unknown = wanted - set(VALID_CHANNELS)
    if unknown:
        await ws.accept()
        await ws.close(code=4400)  # unknown channel
        return
    if not wanted:
        wanted = {"jobs", "system"}

    hb = hub.default_heartbeat_s if heartbeat_s is None else max(0.05, float(heartbeat_s))
    await ws.accept()
    hub.register(ws, wanted)
    try:
        for frame in hub.snapshot_frames(wanted):
            await ws.send_text(json.dumps(frame, default=str))
        while True:
            try:
                raw = await asyncio.wait_for(ws.receive_text(), timeout=hb)
            except asyncio.TimeoutError:
                await ws.send_text(json.dumps(hub.heartbeat_frame()))
                continue
            try:
                op = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(op, dict):
                continue
            if op.get("op") == "resume":
                try:
                    from_seq = int(op.get("from_seq", -1))
                except (TypeError, ValueError):
                    continue
                mode, frames = hub.replay(from_seq, wanted)
                if mode == "snapshots":
                    for frame in hub.snapshot_frames(wanted):
                        await ws.send_text(json.dumps(frame, default=str))
                else:
                    for frame in frames:
                        await ws.send_text(json.dumps(frame, default=str))
            elif op.get("op") == "ping":
                await ws.send_text(json.dumps(hub.heartbeat_frame()))
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.debug("rt-01 socket error", exc_info=True)
    finally:
        hub.unregister(ws)
