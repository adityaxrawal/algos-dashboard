"""Candle ingest: Dhan historical APIs → parquet store.

Job function with cooperative cancellation (`jobs.check_cancelled`),
progress reporting, idempotent appends (safe resume/retry) and coverage
bookkeeping after every symbol. The request fingerprint is the DB-level
duplicate guard (partial unique index on `jobs.ingest_fingerprint`).
"""

from __future__ import annotations

import hashlib
import logging
from datetime import date, timedelta
from typing import Any

from ..config import Settings
from ..data.dhan_client import DhanClient
from ..data.store import BarStore
from ..errors import AppError
from ..jobs import check_cancelled
from .coverage import TF_MINUTES, upsert_coverage, validate_timeframe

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


def _windows(from_d: date, to_d: date, timeframe: str) -> list[tuple[date, date]]:
    """Fetch windows: 30 days for minute data, 1 year for daily (progress granularity)."""
    step = 365 if timeframe == "daily" else 30
    out: list[tuple[date, date]] = []
    cur = from_d
    while cur <= to_d:
        end = min(cur + timedelta(days=step - 1), to_d)
        out.append((cur, end))
        cur = end + timedelta(days=1)
    return out


def run_ingest(log, params: dict[str, Any]) -> dict[str, Any]:
    """Job fn: fetch [from..to] candles for each symbol into the parquet store.

    Append is idempotent on timestamp, so resume/retry with the same params is
    always safe (re-fetches the remaining/full window and merges).
    """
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
    from_d = date.fromisoformat(validated["from"])
    to_d = date.fromisoformat(validated["to"])

    client = DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)
    store = BarStore(settings.data_dir)
    from ..db import Database

    db = Database(settings.data_dir / "algo.db")

    windows = _windows(from_d, to_d, timeframe)
    total_steps = max(1, len(windows) * len(symbols))
    step = 0
    per_symbol: dict[str, Any] = {}

    for spec in symbols:
        fetched = 0
        for w0, w1 in windows:
            check_cancelled()
            if timeframe == "daily":
                frame = client.historical_daily(
                    spec["security_id"], spec["segment"], spec["instrument"],
                    w0.isoformat(), w1.isoformat(),
                )
            else:
                frame = client.intraday_minute(
                    spec["security_id"], spec["segment"], spec["instrument"],
                    w0.isoformat(), w1.isoformat(), interval=TF_MINUTES[timeframe],
                )
            if frame is not None and not frame.empty:
                store.append(spec["symbol"], frame, timeframe, security_id=str(spec["security_id"]))
                fetched += len(frame)
            step += 1
            log(
                f"{spec['symbol']} {w0}..{w1}: +{fetched} bars",
                min(95, 5 + int(90 * step / total_steps)),
            )
        cell = upsert_coverage(db, settings.data_dir, spec["symbol"], timeframe)
        per_symbol[spec["symbol"]] = {
            "bars_fetched": fetched,
            "bar_count": (cell or {}).get("bar_count", 0),
        }
        check_cancelled()  # honour cancel even after the final window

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
