"""DHL-* endpoints: data health (MIS-1), per-dataset coverage (MIS-5), report text. Read-only."""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse

from ..clock import RealClock
from ..data import nse_archives
from ..data.calendar import NSECalendar
from ..errors import AppError
from ..services import data_health
from .common import data_dir, db

router = APIRouter(prefix="/api/v1")
_REPORT_NAME = re.compile(r"^data-check-\d{4}-\d{2}-\d{2}\.txt$")


def _token() -> dict[str, Any]:
    """Broker token facts for the health screen; never raises (the broker call is cached and may be offline)."""
    try:
        from ..services.broker import get_status

        t = get_status().get("token") or {}
        return {
            "configured": bool(t.get("configured")), "valid": t.get("valid"), "expires_at": t.get("expires_at"),
            "hours_left": t.get("hours_until_expiry"),
        }
    except Exception:  # noqa: BLE001
        return {"configured": False, "valid": None, "expires_at": None, "hours_left": None}


@router.get("/data/health")
def data_health_get() -> dict[str, Any]:
    """DHL-01 — per-dataset freshness (last date, expected date, lag in trading days), nightly job card, token, latest report."""
    return data_health.compute(data_dir(), db(), NSECalendar(), RealClock().now_utc(), token=_token())


@router.get("/data/health/{dataset}")
def data_health_dataset(dataset: str, days: int = Query(60, ge=7, le=400)) -> dict[str, Any]:
    """DHL-02 — coverage calendar (ok / no_session / not_published / error / missing) and quality flags of one NSE dataset."""
    if dataset not in nse_archives.DATASETS:
        raise AppError(f"unknown NSE dataset {dataset!r}", error_code="NOT_FOUND", http_status=404)
    return data_health.dataset_detail(data_dir(), db(), NSECalendar(), RealClock().now_utc(), dataset, days=days)


@router.get("/data/reports/{name}", response_class=PlainTextResponse)
def data_report(name: str) -> str:
    """DHL-03 — text of one `data-check-YYYY-MM-DD.txt` report."""
    path = data_dir() / "reports" / name
    if not _REPORT_NAME.match(name) or not path.is_file():
        raise AppError("report not found", error_code="NOT_FOUND", http_status=404)
    return path.read_text(errors="replace")
