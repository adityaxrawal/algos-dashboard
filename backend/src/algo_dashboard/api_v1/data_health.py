"""DHL-* endpoints: data health (MIS-1), per-dataset coverage (MIS-5), report text. Read-only."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Query
from fastapi.responses import PlainTextResponse

from ..clock import RealClock
from ..data import nse_archives
from ..data.calendar import NSECalendar
from ..data.layout import DataLayout
from ..errors import AppError
from ..services import data_health, events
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


@router.get("/data/metrics")
def data_metrics(days: int = Query(7, ge=1, le=365)) -> dict[str, Any]:
    """DHL-04 — what the data commands did lately (the `data_runs` ledger: runs, failed runs, requests, rows written, failed
    items per command) and each monitored dataset's lag, for the lag-SLO view."""
    from ..services import data_runs

    out = data_runs.metrics(db(), days=days)
    health = data_health.compute(data_dir(), db(), NSECalendar(), RealClock().now_utc(), token=_token())
    out["lag"] = [{"id": d["id"], "label": d["label"], "status": d["status"], "lag_days": d["lag_days"],
                   "monitored": d["monitored"]} for d in health["datasets"]]
    return out


@router.get("/data/health/{dataset}")
def data_health_dataset(dataset: str, days: int = Query(60, ge=7, le=400)) -> dict[str, Any]:
    """DHL-02 — coverage calendar (ok / no_session / not_published / error / missing) and quality flags of one NSE dataset."""
    if dataset not in nse_archives.DATASETS:
        raise AppError(f"unknown NSE dataset {dataset!r}", error_code="NOT_FOUND", http_status=404)
    return data_health.dataset_detail(data_dir(), db(), NSECalendar(), RealClock().now_utc(), dataset, days=days)


@router.get("/data/reports/{name}", response_class=PlainTextResponse)
def data_report(name: str) -> str:
    """DHL-03 — text of one `data-check-YYYY-MM-DD.txt` report."""
    path = DataLayout(data_dir()).reports() / name
    if not _REPORT_NAME.match(name) or not path.is_file():
        raise AppError("report not found", error_code="NOT_FOUND", http_status=404)
    return path.read_text(errors="replace")


_BODY_REQ = Body(...)


def _events_path() -> Path:
    cfg = data_dir().parent / "config"
    return (cfg if cfg.exists() else Path("config")) / "events.csv"


@router.get("/data/events")
def events_get() -> dict[str, Any]:
    """EVT-01 — the event calendar (`config/events.csv`): dates event-aware strategies skip."""
    return {"items": events.load(_events_path()), "types": list(events.TYPES), "used_by": events.USED_BY}


@router.put("/data/events")
def events_put(body: dict[str, Any] = _BODY_REQ) -> dict[str, Any]:
    """EVT-02 — replace the whole calendar (validated, sorted, written atomically, audited as `events.update`)."""
    items = body.get("items")
    if not isinstance(items, list):
        raise AppError("body must be {items: [{date, type, label, source}]}", error_code="INVALID_PARAMS", http_status=400)
    return {"items": events.save(_events_path(), items, db()), "types": list(events.TYPES), "used_by": events.USED_BY}


@router.post("/data/events/parse")
def events_parse(body: dict[str, Any] = _BODY_REQ) -> dict[str, Any]:
    """EVT-03 — validate pasted CSV and return the rows; writes nothing (the UI merges them, then saves)."""
    return {"items": events.parse_csv(str(body.get("csv", "")))}


@router.get("/data/nifty500/history")
def nifty500_history(date_str: str | None = Query(default=None, alias="date")) -> dict[str, Any]:
    """MIS-6 — NIFTY 500 members on a chosen date, change log, corrections, and open conflicts."""
    from datetime import date as _date

    from ..services import nifty500_history as svc

    try:
        d = _date.fromisoformat(date_str) if date_str else RealClock().today_ist()
    except ValueError:
        raise AppError("date must be YYYY-MM-DD", error_code="INVALID_PARAMS", http_status=400, details={"field": "date"}) from None
    return svc.build_history(data_dir(), d)
