"""RPT-* endpoints: daily / weekly report (docs/api/reference.md)."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Query

from ..clock import RealClock
from ..config import Settings
from ..errors import AppError
from ..services import reports
from .common import db

router = APIRouter(prefix="/api/v1")


def _day(raw: str | None) -> date:
    if not raw:
        return RealClock().today_ist()
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise AppError("date must be YYYY-MM-DD", error_code="INVALID_PARAMS", http_status=400) from exc


@router.get("/reports")
def get_report(period: str = "daily", day: str | None = Query(None, alias="date")) -> dict[str, Any]:
    """RPT-01 — the report for a day (default: today, IST) or the 7 days ending that day."""
    return reports.build_report(db(), _day(day), period)


@router.post("/reports/send")
def send_report(period: str = "daily", day: str | None = Query(None, alias="date")) -> dict[str, Any]:
    """RPT-02 — queue the report as an HTML email through the SMTP outbox (delivered by the outbox worker)."""
    return reports.send_report(db(), Settings.load(), _day(day), period)
