"""MD-* endpoints: coverage, ingest, candles, gaps, quality."""

from __future__ import annotations

from typing import Any

import pandas as pd
from fastapi import APIRouter, Query

from ..data.corporate_actions import CorporateActionStore, detect_volume_steps
from ..errors import AppError
from ..services.coverage import (
    QUALITY_CHECKS,
    coverage_report,
    detect_gaps,
    quality_findings,
    read_candles,
    validate_timeframe,
)
from ..services.ingest import ingest_fingerprint, run_ingest, validate_ingest_request
from .common import data_dir, db, now_iso, page, runner
from .schemas import CorporateActionBody, IngestRequest
from .system import get_job

router = APIRouter(prefix="/api/v1")


@router.get("/market-data/coverage")
def coverage(source: str = "table", timeframe: str | None = None, symbol: str | None = None) -> dict[str, Any]:
    if source not in ("table", "scan"):
        raise AppError(
            "source must be 'table' or 'scan'",
            error_code="INVALID_PARAMS",
            http_status=400,
        )
    if timeframe:
        validate_timeframe(timeframe)
    return coverage_report(data_dir(), db(), source=source, timeframe=timeframe, symbol=symbol)


@router.post("/market-data/ingest", status_code=202)
def start_ingest(body: IngestRequest) -> dict[str, Any]:
    params = validate_ingest_request(body.model_dump(by_alias=True))
    fp = ingest_fingerprint(params["symbols"], params["timeframe"], params["from"], params["to"])
    # No dedupe_key: the DB-level fingerprint index turns a duplicate active
    # ingest into 409 CONFLICT (with details.existing_job_id), per API_SPEC.
    new = runner().submit("ingest", run_ingest, params, params=params, ingest_fingerprint=fp)
    return {
        "job_id": new["job_id"],
        "status": new["status"],
        "fingerprint": fp,
        "submitted_at": now_iso(),
    }


@router.get("/market-data/ingest/{job_id}")
def ingest_status(job_id: str) -> dict[str, Any]:
    return get_job(job_id)


@router.get("/market-data/candles")
def candles(
    symbol: str,
    timeframe: str,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    limit: int = 300,
) -> dict[str, Any]:
    validate_timeframe(timeframe)
    if not symbol.strip():
        raise AppError("symbol is required", error_code="INVALID_PARAMS", http_status=400)
    limit = max(1, min(limit, 5000))
    items, has_more = read_candles(
        data_dir(),
        symbol,
        timeframe,
        from_ts=from_,
        to_ts=to,
        limit=limit,
    )
    # cursor semantics: pass the page's oldest ts back as `to` to fetch older bars
    next_cursor = items[0]["ts"] if has_more and items else None
    out = page(items, next_cursor, has_more)
    out.update({"symbol": symbol.upper(), "timeframe": timeframe, "generated_at": now_iso()})
    return out


@router.get("/market-data/gaps")
def gaps(timeframe: str, symbol: str | None = None) -> dict[str, Any]:
    validate_timeframe(timeframe)
    from ..services.coverage import list_files

    root = data_dir()
    symbols = [symbol.upper()] if symbol else sorted(list_files(root, timeframe))
    items: list[dict[str, Any]] = []
    for sym in symbols:
        items.extend(detect_gaps(root, sym, timeframe))
    return {"timeframe": timeframe, "generated_at": now_iso(), "items": items}


@router.get("/market-data/quality")
def quality(symbol: str, timeframe: str, check: str | None = None, limit: int = 200) -> dict[str, Any]:
    validate_timeframe(timeframe)
    if check is not None and check not in QUALITY_CHECKS:
        raise AppError(
            f"Unknown check {check!r}; expected one of {', '.join(QUALITY_CHECKS)}",
            error_code="INVALID_PARAMS",
            http_status=400,
        )
    if not symbol.strip():
        raise AppError("symbol is required", error_code="INVALID_PARAMS", http_status=400)
    limit = max(1, min(limit, 2000))
    findings = quality_findings(data_dir(), symbol, timeframe, check=check, limit=limit)
    return {
        "symbol": symbol.upper(),
        "timeframe": timeframe,
        "checks_run": [check] if check else list(QUALITY_CHECKS),
        "generated_at": now_iso(),
        "items": findings,
    }


# ---- corporate actions & daily-volume basis (M11a) ------------------------------------------------------------


@router.post("/market-data/corporate-actions", status_code=201)
def add_corporate_action(body: CorporateActionBody) -> dict[str, Any]:
    """MD-07 — record a split/bonus (`factor` = new shares per old share) so daily volume is re-based in backtests."""
    return CorporateActionStore(db()).add(body.symbol, body.ex_date, body.kind, body.factor, body.note)


@router.get("/market-data/corporate-actions")
def list_corporate_actions(symbol: str | None = None) -> dict[str, Any]:
    """MD-08 — recorded actions, optionally for one symbol."""
    return {"items": CorporateActionStore(db()).list(symbol)}


@router.delete("/market-data/corporate-actions/{action_id}", status_code=204)
def delete_corporate_action(action_id: str) -> None:
    """MD-09 — delete a recorded action."""
    CorporateActionStore(db()).delete(action_id)


@router.get("/market-data/volume-anomalies")
def volume_anomalies(symbol: str, window: int = Query(10, ge=3, le=60), min_ratio: float = Query(1.8, gt=1.0, le=50.0)) -> dict[str, Any]:
    """MD-10 — suggestions: persistent steps in RAW daily volume that look like an un-recorded split/bonus."""
    from ..data.store import BarStore

    frame = BarStore(data_dir()).load(symbol.strip().upper(), "daily")
    if frame is None or frame.empty:
        raise AppError(f"No daily bars stored for {symbol!r}", error_code="NOT_FOUND", http_status=404)
    recorded = {a["ex_date"] for a in CorporateActionStore(db()).list(symbol)}
    items = detect_volume_steps(frame, window=window, min_ratio=min_ratio)
    for it in items:
        it["already_recorded"] = any(abs((pd.Timestamp(it["date"]).tz_localize(None).normalize() - pd.Timestamp(d)).days) <= window for d in recorded)
    return {"symbol": symbol.strip().upper(), "window": window, "min_ratio": min_ratio, "items": items}
