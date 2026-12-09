"""SYN-* endpoints (M32.25): the background data sync's state and controls, and provisional live bars."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Body, Header, Query

from ..clock import IST, utc_now
from ..data.calendar import NSECalendar
from ..errors import AppError
from ..services import data_sync
from .common import data_dir, db, idempotent

router = APIRouter(prefix="/api/v1")
_BODY = Body(...)


@router.get("/settings/data-sync")
def sync_settings_get() -> dict[str, Any]:
    """SYN-08 — the `data_sync` settings and their defaults."""
    from ..services import data_sync_config

    return {"settings": data_sync_config.get(db()), "defaults": data_sync_config.defaults()}


@router.put("/settings/data-sync")
def sync_settings_put(body: dict[str, Any] = _BODY) -> dict[str, Any]:
    """SYN-09 — change some `data_sync` settings (partial); the sync and live capture follow at their next tick."""
    from ..services import data_sync_config

    try:
        data_sync_config.put(db(), body, actor="api")
    except ValueError as exc:
        raise AppError(str(exc), error_code="INVALID_PARAMS", http_status=400) from exc
    data_sync.emit_progress(db())
    return {"settings": data_sync_config.get(db()), "defaults": data_sync_config.defaults()}


@router.get("/data/sync")
def sync_status() -> dict[str, Any]:
    """SYN-01 — state, today's progress, budget used/left, cooldown, last EOD run, live capture."""
    return data_sync.status(db(), data_dir())


@router.post("/data/sync/run")
def sync_run(idempotency_key: str | None = Header(default=None)) -> dict[str, Any]:
    """SYN-02 — catch up now (header `Idempotency-Key`)."""
    from ..services.instance import server_owner

    def go() -> dict[str, Any]:
        try:
            return data_sync.run_now(db(), data_dir(), owner=server_owner())
        except ValueError as exc:
            raise AppError(str(exc), error_code="CONFLICT", http_status=409) from exc
        except RuntimeError as exc:
            raise AppError(str(exc), error_code="CONFLICT", http_status=409) from exc

    return idempotent(idempotency_key, "data_sync:run", {}, go)


@router.post("/data/sync/pause")
def sync_pause(idempotency_key: str | None = Header(default=None)) -> dict[str, Any]:
    """SYN-03 — stop leasing new tasks and skip the EOD trigger (a task in flight finishes)."""
    return idempotent(idempotency_key, "data_sync:pause", {}, lambda: data_sync.set_paused(db(), True))


@router.post("/data/sync/resume")
def sync_resume(idempotency_key: str | None = Header(default=None)) -> dict[str, Any]:
    """SYN-04 — undo a pause."""
    return idempotent(idempotency_key, "data_sync:resume", {}, lambda: data_sync.set_paused(db(), False))


@router.get("/data/sync/tasks")
def sync_tasks(state: str | None = Query(None), limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    """SYN-05 — queue rows, newest first, `?state=failed|queued|leased|done|waiting_token|cancelled`."""
    try:
        return {"items": data_sync.list_tasks(db(), state, limit)}
    except ValueError as exc:
        raise AppError(str(exc), error_code="INVALID_PARAMS", http_status=400) from exc


@router.post("/data/sync/tasks/{task_id}/retry")
def sync_retry(task_id: int) -> dict[str, Any]:
    """SYN-06 — a failed, cancelled or token-parked task back in the queue."""
    try:
        return data_sync.retry_task(db(), task_id)
    except KeyError as exc:
        raise AppError(f"sync task {task_id} not found", error_code="NOT_FOUND", http_status=404) from exc
    except ValueError as exc:
        raise AppError(str(exc), error_code="CONFLICT", http_status=409) from exc


@router.get("/data/live/bars")
def live_bars(symbol: str = Query(..., min_length=1), from_: str | None = Query(None, alias="from")) -> dict[str, Any]:
    """SYN-07 — today's 1-minute bars of `symbol`: official where published, else provisional (live.db), each flagged."""
    from ..data.catalog import security_map
    from ..data.layout import DataLayout
    from ..data.live_store import LiveStore
    from ..data.store import BarStore

    ids = security_map(data_dir())
    if symbol not in ids:
        raise AppError(f"unknown symbol {symbol!r}", error_code="NOT_FOUND", http_status=404)
    sid = ids[symbol][0]
    today = utc_now().astimezone(IST).date()
    if from_:
        try:
            start = datetime.fromisoformat(from_)
        except ValueError as exc:
            raise AppError("`from` must be an ISO date-time", error_code="INVALID_PARAMS", http_status=400) from exc
        start = start.replace(tzinfo=IST) if start.tzinfo is None else start
    else:
        start = datetime.combine(today, datetime.min.time(), tzinfo=IST)
    end = max(start, datetime.combine(today, datetime.min.time(), tzinfo=IST)) + timedelta(days=1)
    official = BarStore(data_dir()).load(symbol, "1m")
    frame = LiveStore(DataLayout(data_dir()), calendar=NSECalendar()).merged(official, sid, start, end)
    items = [{"time": ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"), "open": float(r["open"]),
              "high": float(r["high"]), "low": float(r["low"]), "close": float(r["close"]), "volume": int(r["volume"]),
              "source": str(r["source"]), "provisional": str(r["source"]) != "official",
              "gap_before": bool(r.get("gap_before", False)), "official_failed": bool(r.get("official_failed", False))}
             for ts, r in frame.iterrows()]
    return {"symbol": symbol, "security_id": sid, "items": items}
