"""Candle ingest: Dhan historical APIs → parquet store.

Job function with cooperative cancellation (`jobs.check_cancelled`),
progress reporting, idempotent appends (safe resume/retry) and coverage
bookkeeping after every symbol. The request fingerprint is the DB-level
duplicate guard (partial unique index on `jobs.ingest_fingerprint`).
"""

from __future__ import annotations

import hashlib
import logging
from datetime import date
from typing import Any

from ..config import Settings
from ..data.dhan_client import DhanClient
from ..errors import AppError
from ..jobs import check_cancelled
from .coverage import upsert_coverage, validate_timeframe

logger = logging.getLogger(__name__)

MAX_RANGE_DAYS = {"daily": 3653, "intraday": 1827}  # 10y daily / 5y minute (Dhan limits)


def ingest_fingerprint(symbols: list[dict[str, Any]], timeframe: str, from_date: str, to_date: str) -> str:
    key = "|".join(
        [
            ",".join(
                sorted(
                    f"{s.get('symbol', '').upper()}:{s.get('segment', '')}:{s.get('instrument', '')}:{s.get('security_id', '')}"
                    for s in symbols
                )
            ),
            timeframe,
            from_date,
            to_date,
        ]
    )
    return hashlib.sha256(key.encode()).hexdigest()[:24]


def validate_ingest_request(body: dict[str, Any]) -> dict[str, Any]:
    """Normalise + validate an ingest request; raises AppError INVALID_PARAMS."""
    timeframe = validate_timeframe(str(body.get("timeframe") or ""))
    raw_symbols = body.get("symbols")
    if not isinstance(raw_symbols, list) or not raw_symbols:
        raise AppError("symbols must be a non-empty list", error_code="INVALID_PARAMS", http_status=400)
    if len(raw_symbols) > 200:
        raise AppError("at most 200 symbols per ingest job", error_code="INVALID_PARAMS", http_status=400)

    seen: set[tuple[str, str, str]] = set()
    symbols: list[dict[str, Any]] = []
    for item in raw_symbols:
        if not isinstance(item, dict):
            raise AppError("each symbol must be an object", error_code="INVALID_PARAMS", http_status=400)
        sym = str(item.get("symbol") or "").strip().upper()
        seg = str(item.get("segment") or "").strip().upper()
        inst = str(item.get("instrument") or "").strip().upper()
        sec = str(item.get("security_id") or "").strip()
        if not sym or not seg or not inst:
            raise AppError(
                "each symbol requires symbol, segment and instrument",
                error_code="INVALID_PARAMS",
                http_status=400,
                details={"symbol": sym},
            )
        key = (sym, seg, sec)
        if key in seen:
            continue
        seen.add(key)
        symbols.append({"symbol": sym, "segment": seg, "instrument": inst, "security_id": sec})

    try:
        from_d = date.fromisoformat(str(body.get("from")))
        to_d = date.fromisoformat(str(body.get("to")))
    except (TypeError, ValueError) as exc:
        raise AppError(
            "from/to must be ISO dates (YYYY-MM-DD)",
            error_code="INVALID_PARAMS",
            http_status=400,
        ) from exc
    if from_d > to_d:
        raise AppError("from must be <= to", error_code="INVALID_PARAMS", http_status=400)

    kind = "daily" if timeframe == "daily" else "intraday"
    span = (to_d - from_d).days + 1
    if span > MAX_RANGE_DAYS[kind]:
        raise AppError(
            f"{timeframe} range of {span} days exceeds the {MAX_RANGE_DAYS[kind]}-day limit",
            error_code="INVALID_PARAMS",
            http_status=400,
        )

    on_gap = str(body.get("on_gap") or "fill")
    if on_gap not in ("fill", "skip"):
        raise AppError("on_gap must be 'fill' or 'skip'", error_code="INVALID_PARAMS", http_status=400)

    return {
        "symbols": symbols,
        "timeframe": timeframe,
        "from": from_d.isoformat(),
        "to": to_d.isoformat(),
        "on_gap": on_gap,
    }


def run_ingest(log, params: dict[str, Any]) -> dict[str, Any]:
    """Job fn: fetch [from..to] candles for each symbol. M32.18: through the data sync's own path — one priority-0 sync
    task per symbol, worked by this job (raw first, curated rebuilt from raw, catalog), whether auto-sync is on or not.
    Re-running the same request reuses its tasks, so resume/retry stays safe."""
    import uuid

    from . import data_sync as ds

    settings = Settings.load()
    if not settings.has_dhan_credentials:
        raise AppError(
            "Dhan credentials not configured — set DHAN_CLIENT_ID / DHAN_ACCESS_TOKEN",
            error_code="PRECONDITION_FAILED",
            http_status=412,
        )

    validated = validate_ingest_request(params)  # re-validate (resume path)
    symbols = validated["symbols"]
    timeframe = validated["timeframe"]

    client = DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)
    from ..db import Database

    db = Database(settings.data_dir / "algo.db")
    worker = ds.SyncWorker(db, settings.data_dir, client_factory=lambda: client, owner=f"ingest:{uuid.uuid4().hex[:8]}",
                           lane="interactive")
    ids = ds.enqueue_manual(db, [
        {"security_id": str(spec["security_id"]), "symbol": spec["symbol"], "segment": spec["segment"],
         "instrument": spec["instrument"], "tf": timeframe, "window_start": validated["from"], "window_end": validated["to"]}
        for spec in symbols])
    per_symbol: dict[str, Any] = {}
    try:
        for n, (spec, tid) in enumerate(zip(symbols, ids, strict=True), start=1):
            check_cancelled()
            ds.work_task(worker, tid, check=check_cancelled)
            fetched = ds.fetched_rows(settings.data_dir, timeframe, tid)
            cell = upsert_coverage(db, settings.data_dir, spec["symbol"], timeframe)
            per_symbol[spec["symbol"]] = {"bars_fetched": fetched, "bar_count": (cell or {}).get("bar_count", 0)}
            log(f"{spec['symbol']} {validated['from']}..{validated['to']}: +{fetched} bars",
                min(95, 5 + int(90 * n / max(1, len(symbols)))))
        check_cancelled()  # honour cancel even after the final symbol
    except BaseException:
        ds.cancel_queued(db, ids, "ingest job stopped")
        raise

    log(f"Ingest complete: {sum(v['bars_fetched'] for v in per_symbol.values())} bars", 100)
    return {
        "timeframe": timeframe,
        "from": validated["from"],
        "to": validated["to"],
        "on_gap": validated["on_gap"],
        "symbols": per_symbol,
        # on_gap: M1 always merges (idempotent append fills any holes present
        # in the fetched range); 'skip' is stored for forward-compat and is a
        # no-op until selective-fetch lands with the plugin milestone.
    }
