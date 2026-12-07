"""MKT-* endpoints: read-only market display data for the UI chrome."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Query

from ..clock import RealClock
from ..errors import AppError
from ..services import market_indices
from ..services.market_session import IST, session_for

router = APIRouter(prefix="/api/v1")


@router.get("/market/indices")
def market_indices_get() -> dict[str, Any]:
    """MKT-01 — NIFTY / BANKNIFTY / INDIA VIX last price, previous close and change (Dhan, cached 5 s)."""
    return market_indices.get_indices()


@router.get("/market/session")
def market_session_get(date_: str | None = Query(None, alias="date")) -> dict[str, Any]:
    """MKT-02 — the NSE session of a date (default: today, IST): trading day or not, open/close, reason, live state."""
    now = RealClock().now_utc()
    try:
        day = date.fromisoformat(date_) if date_ else now.astimezone(IST).date()
    except ValueError as e:
        raise AppError(f"date must be YYYY-MM-DD, got {date_!r}", error_code="BAD_DATE", http_status=400) from e
    return session_for(day, now)
