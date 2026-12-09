"""Coverage, gap detection, quality findings and candle reads over parquet.

Source of truth is the parquet store (`data/<timeframe>/<SYMBOL>.parquet`,
UTC index named `timestamp`). DuckDB reads the files directly; the
`candle_coverage` table is a bookkeeping cache that the ingest job upserts —
`coverage_report(source="scan")` re-derives reality from the files so tests
can assert the table matches (M1 acceptance criterion).
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import duckdb

from ..data.calendar import NSECalendar

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
UTC = ZoneInfo("UTC")

TIMEFRAMES = ("1m", "5m", "15m", "25m", "60m", "daily")
TF_MINUTES: dict[str, int] = {"1m": 1, "5m": 5, "15m": 15, "25m": 25, "60m": 60}

QUALITY_CHECKS = ("ohlc_violation", "non_positive_price", "zero_volume", "duplicate_timestamp", "misaligned_bucket")
CHECK_SEVERITY = {
    "ohlc_violation": "error",
    "non_positive_price": "error",
    "duplicate_timestamp": "warning",
    "misaligned_bucket": "warning",
    "zero_volume": "info",
}


def validate_timeframe(tf: str) -> str:
    if tf not in TIMEFRAMES:
        from ..errors import AppError

        raise AppError(
            f"Unknown timeframe {tf!r}; expected one of {', '.join(TIMEFRAMES)}",
            error_code="INVALID_PARAMS",
            http_status=400,
        )
    return tf


def _iso_z(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parquet_path(root: Path, symbol: str, timeframe: str) -> Path:
    return Path(root) / timeframe / f"{symbol.upper()}.parquet"


def list_files(root: Path, timeframe: str) -> dict[str, Path]:
    d = Path(root) / timeframe
    if not d.is_dir():
        return {}
    return {p.stem.upper(): p for p in sorted(d.glob("*.parquet")) if p.stat().st_size > 0}


def _duck() -> duckdb.DuckDBPyConnection:
    # Pin UTC: CAST(timestamptz -> timestamp) otherwise renders in the
    # *session* timezone (system-local), which made output machine-dependent.
    con = duckdb.connect(":memory:", config={"TimeZone": "UTC"})
    return con


# ---- coverage ------------------------------------------------------------


def scan_coverage(root: Path, timeframe: str | None = None) -> list[dict[str, Any]]:
    """Derive coverage directly from parquet files (reality)."""
    timeframes = [timeframe] if timeframe else list(TIMEFRAMES)
    out: list[dict[str, Any]] = []
    for tf in timeframes:
        files = list_files(root, tf)
        if not files:
            continue
        paths = [str(p) for p in files.values()]
        con = _duck()
        try:
            rows = con.execute(
                """
                SELECT regexp_extract(filename, '([^/\\\\]+)\\.parquet$', 1) AS sym,
                       CAST(min(timestamp) AS TIMESTAMP) AS first_ts,
                       CAST(max(timestamp) AS TIMESTAMP) AS last_ts,
                       count(*) AS n
                  FROM read_parquet(?, filename = true)
                 GROUP BY 1
                """,
                [paths],
            ).fetchall()
        finally:
            con.close()
        for sym, first_ts, last_ts, n in rows:
            out.append(
                {
                    "symbol": sym.upper(),
                    "timeframe": tf,
                    "first_ts": _iso_z(first_ts) if first_ts else None,
                    "last_ts": _iso_z(last_ts) if last_ts else None,
                    "bar_count": int(n),
                }
            )
    out.sort(key=lambda c: (c["timeframe"], c["symbol"]))
    return out


def upsert_coverage(db, root: Path, symbol: str, timeframe: str) -> dict[str, Any] | None:
    """Recompute one cell from parquet and upsert into `candle_coverage`."""
    cells = [c for c in scan_coverage(root, timeframe) if c["symbol"] == symbol.upper()]
    cell = cells[0] if cells else {"symbol": symbol.upper(), "timeframe": timeframe, "first_ts": None, "last_ts": None, "bar_count": 0}
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO candle_coverage (symbol, timeframe, first_ts, last_ts, bar_count, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, timeframe) DO UPDATE SET
                first_ts = excluded.first_ts,
                last_ts = excluded.last_ts,
                bar_count = excluded.bar_count,
                updated_at = excluded.updated_at
            """,
            (cell["symbol"], cell["timeframe"], cell["first_ts"], cell["last_ts"], cell["bar_count"], now),
        )
    cell["updated_at"] = now
    return cell


def table_coverage(db, timeframe: str | None = None, symbol: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT symbol, timeframe, first_ts, last_ts, bar_count, updated_at FROM candle_coverage"
    where, args = [], []
    if timeframe:
        where.append("timeframe = ?")
        args.append(timeframe)
    if symbol:
        where.append("symbol = ?")
        args.append(symbol.upper())
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY timeframe, symbol"
    with db.connection() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


def coverage_report(
    root: Path,
    db,
    *,
    source: str = "table",
    timeframe: str | None = None,
    symbol: str | None = None,
) -> dict[str, Any]:
    if source == "scan":
        cells = scan_coverage(root, timeframe)
        if symbol:
            cells = [c for c in cells if c["symbol"] == symbol.upper()]
    else:
        cells = table_coverage(db, timeframe, symbol)
    return {
        "source": source,
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cells": cells,
    }


# ---- candles -------------------------------------------------------------


def read_candles(
    root: Path,
    symbol: str,
    timeframe: str,
    *,
    from_ts: str | None = None,
    to_ts: str | None = None,
    limit: int = 300,
) -> tuple[list[dict[str, Any]], bool]:
    """Newest `limit` bars in [from_ts, to_ts) — `to` is EXCLUSIVE so a
    cursor (page's oldest ts) can be passed back as `to` to page backwards.
    Returns (ascending_items, has_more_older)."""
    path = parquet_path(root, symbol, timeframe)
    if not path.exists():
        return [], False
    con = _duck()
    try:
        where, args = [], [str(path)]
        if from_ts:
            where.append("CAST(timestamp AS TIMESTAMP) >= CAST(? AS TIMESTAMP)")
            args.append(from_ts)
        if to_ts:
            where.append("CAST(timestamp AS TIMESTAMP) < CAST(? AS TIMESTAMP)")
            args.append(to_ts)
        sql = (
            "SELECT CAST(timestamp AS TIMESTAMP) AS ts, open, high, low, close, volume "
            "FROM read_parquet(?)"
        )
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY ts DESC LIMIT ?"
        args.append(int(limit) + 1)
        rows = con.execute(sql, args).fetchall()
    finally:
        con.close()
    has_more = len(rows) > int(limit)
    rows = rows[: int(limit)]
    rows.reverse()
    items = [
        {
            "ts": _iso_z(ts),
            "open": str(o),
            "high": str(h),
            "low": str(l),
            "close": str(c),
            "volume": int(v or 0),
        }
        for ts, o, h, l, c, v in rows
    ]
    return items, has_more


def read_timestamps(root: Path, symbol: str, timeframe: str) -> list[datetime]:
    path = parquet_path(root, symbol, timeframe)
    if not path.exists():
        return []
    con = _duck()
    try:
        rows = con.execute(
            "SELECT DISTINCT CAST(timestamp AS TIMESTAMP) FROM read_parquet(?) ORDER BY 1",
            [str(path)],
        ).fetchall()
    finally:
        con.close()
    return [r[0] for r in rows]


# ---- gaps ----------------------------------------------------------------


def _session_grid(day: date, tf_min: int, window: tuple[time, time]) -> list[datetime]:
    open_t, close_t = window
    start = datetime.combine(day, open_t, tzinfo=IST)
    end = datetime.combine(day, close_t, tzinfo=IST)
    out, cur = [], start
    while cur < end:
        out.append(cur)
        cur += timedelta(minutes=tf_min)
    return out


def detect_gaps(
    root: Path,
    symbol: str,
    timeframe: str,
    *,
    calendar: NSECalendar | None = None,
) -> list[dict[str, Any]]:
    """Missing trading days + missing intraday buckets.

    Intraday gaps are computed *interior to the day's first/last present bar*
    so edge conventions (partial closing bars, late opens) never fabricate
    gaps. Missing whole trading days are reported separately.
    """
    cal = calendar or NSECalendar()
    present_utc = read_timestamps(root, symbol, timeframe)
    if not present_utc:
        return []
    present_ist = [t.replace(tzinfo=UTC).astimezone(IST) for t in present_utc]
    by_day: dict[date, list[datetime]] = {}
    for t in present_ist:
        by_day.setdefault(t.date(), []).append(t)

    days_sorted = sorted(by_day)
    gaps: list[dict[str, Any]] = []
    tf_min = TF_MINUTES.get(timeframe)

    # 1) missing trading days between first and last present day.
    #    Only years the built-in calendar covers (holiday data exists for
    #    2024-2026) are checked, otherwise holidays would look like gaps.
    present_days = set(days_sorted)
    known_years = {d.year for d in cal.holidays}
    min_year, max_year = min(known_years), max(known_years)
    expected_days = [
        d
        for d in cal.trading_days_between(days_sorted[0], days_sorted[-1])
        if min_year <= d.year <= max_year
    ]
    for d in expected_days:
        if d in present_days:
            continue
        info = cal.session_info(d)
        open_t = info.open_time or time(9, 15)
        close_t = info.close_time or time(15, 30)
        gaps.append(
            {
                "symbol": symbol.upper(),
                "timeframe": timeframe,
                "kind": "missing_day",
                "gap_start": _iso_z(datetime.combine(d, open_t, IST).astimezone(UTC)),
                "gap_end": _iso_z(datetime.combine(d, close_t, IST).astimezone(UTC)),
                "missing_bars": 1,
            }
        )

    # 2) intraday holes inside days that have bars (daily tf has no grid)
    if tf_min is None:
        return gaps

    for d in days_sorted:
        info = cal.session_info(d)
        if not info.is_trading_day:
            continue
        window = (info.open_time or time(9, 15), info.close_time or time(15, 30))
        day_ts = sorted(by_day[d])
        first, last = day_ts[0], day_ts[-1]
        expected = [b for b in _session_grid(d, tf_min, window) if first <= b <= last]
        have = set(day_ts)
        missing = [b for b in expected if b not in have]
        if not missing:
            continue
        gaps.append(
            {
                "symbol": symbol.upper(),
                "timeframe": timeframe,
                "kind": "intraday",
                "gap_start": _iso_z(missing[0].astimezone(UTC)),
                "gap_end": _iso_z(missing[-1].astimezone(UTC)),
                "missing_bars": len(missing),
            }
        )
    return gaps


# ---- quality -------------------------------------------------------------

_CHECK_SQL = {
    "ohlc_violation": (
        "high < low OR high < open OR high < close OR low > open OR low > close",
        "format('o={} h={} l={} c={}', open, high, low, close)",
    ),
    "non_positive_price": (
        "open <= 0 OR high <= 0 OR low <= 0 OR close <= 0",
        "format('o={} h={} l={} c={}', open, high, low, close)",
    ),
    "zero_volume": (
        "COALESCE(volume, 0) <= 0",
        "format('volume={}', COALESCE(volume, 0))",
    ),
}


def quality_findings(
    root: Path,
    symbol: str,
    timeframe: str,
    *,
    check: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Row-level findings from raw parquet (DuckDB SQL).

    Note: bars written through `BarStore.append` are already sanitised, so a
    healthy store yields zero findings; this scan also covers imported/vendor
    files written outside the store and is the M1 golden-test surface.
    """
    path = parquet_path(root, symbol, timeframe)
    if not path.exists():
        return []
    checks = [check] if check else list(QUALITY_CHECKS)
    unknown = [c for c in checks if c not in QUALITY_CHECKS]
    if unknown:
        from ..errors import AppError

        raise AppError(
            f"Unknown quality check {unknown[0]!r}; expected one of {', '.join(QUALITY_CHECKS)}",
            error_code="INVALID_PARAMS",
            http_status=400,
        )

    con = _duck()
    findings: list[dict[str, Any]] = []
    try:
        for c in checks:
            if c == "duplicate_timestamp":
                rows = con.execute(
                    """
                    SELECT CAST(timestamp AS TIMESTAMP) AS ts,
                           format('count={}', cnt) AS detail
                      FROM (
                          SELECT CAST(timestamp AS TIMESTAMP) AS timestamp, count(*) AS cnt
                            FROM read_parquet(?)
                           GROUP BY 1 HAVING count(*) > 1
                      )
                     ORDER BY ts LIMIT ?
                    """,
                    [str(path), int(limit)],
                ).fetchall()
            elif c == "misaligned_bucket":
                tf_min = TF_MINUTES.get(timeframe)
                if tf_min is None:
                    continue  # daily bars have no intraday grid
                rows = con.execute(
                    """
                    SELECT CAST(timestamp AS TIMESTAMP) AS ts,
                           format('minute={} second={}', minute(timestamp), second(timestamp)) AS detail
                      FROM read_parquet(?)
                     WHERE minute(timestamp) % ? <> 0 OR second(timestamp) <> 0
                     ORDER BY ts LIMIT ?
                    """,
                    [str(path), tf_min, int(limit)],
                ).fetchall()
            else:
                cond, detail_expr = _CHECK_SQL[c]
                rows = con.execute(
                    f"""
                    SELECT CAST(timestamp AS TIMESTAMP) AS ts, {detail_expr} AS detail
                      FROM read_parquet(?)
                     WHERE {cond}
                     ORDER BY ts LIMIT ?
                    """,  # nosec B608 - cond/detail_expr come from the constant _CHECK_SQL table
                    [str(path), int(limit)],
                ).fetchall()
            for ts, detail in rows:
                findings.append(
                    {
                        "symbol": symbol.upper(),
                        "timeframe": timeframe,
                        "check": c,
                        "severity": CHECK_SEVERITY[c],
                        "ts": _iso_z(ts),
                        "detail": detail,
                    }
                )
    finally:
        con.close()
    findings.sort(key=lambda f: (f["ts"], f["check"]))
    return findings[: int(limit)]
