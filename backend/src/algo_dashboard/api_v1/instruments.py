"""INS-* endpoints: instrument master sync + search/detail."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from ..errors import AppError
from ..services import watchlists as watchlist_svc
from ..services.instruments import (
    DEFAULT_SEGMENTS,
    get_instrument,
    list_instruments,
    sync_instrument_master,
)
from .common import db, decode_cursor, encode_cursor, now_iso, page, runner
from .schemas import InstrumentSyncRequest, WatchlistCreate, WatchlistUpdate

router = APIRouter(prefix="/api/v1")


@router.post("/instruments/sync", status_code=202)
def sync_instruments(body: InstrumentSyncRequest | None = None) -> dict[str, Any]:
    body = body or InstrumentSyncRequest()
    segments = [s.strip().upper() for s in (body.segments or list(DEFAULT_SEGMENTS)) if s.strip()]
    if not segments:
        raise AppError("segments must not be empty", error_code="INVALID_PARAMS", http_status=400)
    if len(segments) > 6:
        raise AppError("at most 6 segments per sync", error_code="INVALID_PARAMS", http_status=400)
    for s in segments:
        if not s.replace("_", "").isalnum():
            raise AppError(
                f"Invalid segment {s!r}",
                error_code="INVALID_PARAMS",
                http_status=400,
                details={"segment": s},
            )
    params = {"segments": segments, "refresh": bool(body.refresh)}
    new = runner().submit("instruments_sync", sync_instrument_master, params, params=params)
    return {"job_id": new["job_id"], "status": new["status"], "submitted_at": now_iso()}


@router.get("/instruments")
def instruments(
    q: str = "",
    segment: str | None = None,
    instrument_type: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    limit = max(1, min(limit, 200))
    cur = decode_cursor(cursor)
    after = (cur["s"], cur["i"]) if cur.get("s") and cur.get("i") else None
    rows = list_instruments(
        db(),
        q=q,
        segment=segment,
        instrument_type=instrument_type,
        after=after,
        limit=limit + 1,
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = None
    if has_more and rows:
        next_cursor = encode_cursor({"s": rows[-1]["symbol"], "i": rows[-1]["instrument_id"]})
    return page(rows, next_cursor, has_more)


@router.get("/instruments/{instrument_id}")
def instrument_detail(instrument_id: str) -> dict[str, Any]:
    found = get_instrument(db(), instrument_id)
    if found is None:
        raise AppError(f"Unknown instrument {instrument_id!r}", error_code="NOT_FOUND", http_status=404)
    return found


# ---- INS-04..08: watchlists ------------------------------------------------


@router.get("/watchlists")
def get_watchlists() -> dict[str, Any]:
    """INS-04 — list watchlists with item counts."""
    return watchlist_svc.list_watchlists(db())


@router.post("/watchlists", status_code=201)
def create_watchlist(body: WatchlistCreate) -> dict[str, Any]:
    """INS-05 — create (409 on duplicate name, case-insensitive)."""
    return watchlist_svc.create_watchlist(db(), body.name)


@router.get("/watchlists/{watchlist_id}")
def get_watchlist(watchlist_id: str) -> dict[str, Any]:
    """INS-06 — detail with instrument rows (LEFT JOIN for unsynced ids)."""
    return watchlist_svc.get_watchlist(db(), watchlist_id)


@router.put("/watchlists/{watchlist_id}")
def update_watchlist(watchlist_id: str, body: WatchlistUpdate) -> dict[str, Any]:
    """INS-07 — rename and/or replace membership (array order = display order)."""
    if body.name is None and body.instrument_ids is None:
        raise AppError(
            "Provide name and/or instrument_ids",
            error_code="INVALID_PARAMS",
            http_status=400,
        )
    return watchlist_svc.update_watchlist(
        db(), watchlist_id, name=body.name, instrument_ids=body.instrument_ids
    )


@router.delete("/watchlists/{watchlist_id}", status_code=204)
def delete_watchlist(watchlist_id: str) -> None:
    """INS-08 — delete watchlist + items."""
    watchlist_svc.delete_watchlist(db(), watchlist_id)
