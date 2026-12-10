"""Backtest run artifacts: manifest/artifact paths, the run list, delete, symbol resolution and trade breakdowns.

Split out of `services/backtest.py`, which re-exports every name here, so callers keep using `services.backtest`.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path
from typing import Any

from ..errors import AppError

logger = logging.getLogger(__name__)


def _summary_path(data_dir: Path, run_id: str) -> Path:
    from ..config import ensure_within

    base = data_dir / "backtests"
    try:
        return ensure_within(base / f"{run_id}-summary.json", base)
    except ValueError as exc:
        raise AppError("Invalid run id", error_code="INVALID_PARAMS", http_status=400) from exc


def _artifact(data_dir: Path, run_id: str, suffix: str) -> Path:
    from ..config import ensure_within

    base = data_dir / "backtests"
    try:
        return ensure_within(base / f"{run_id}{suffix}", base)
    except ValueError as exc:
        raise AppError("Invalid run id", error_code="INVALID_PARAMS", http_status=400) from exc


def load_manifest(data_dir: Path, run_id: str) -> dict[str, Any]:
    path = _summary_path(data_dir, run_id)
    if not path.exists():
        raise AppError(f"Unknown backtest run {run_id!r}", error_code="NOT_FOUND", http_status=404)
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise AppError(f"Unreadable manifest for {run_id!r}", error_code="INTERNAL_ERROR", http_status=500) from exc


def resolve_symbols_from_db(req: dict[str, Any], db, data_dir: Path) -> None:
    """Expand universe members when `symbols` is empty (PAR-1) and resolve segments from `instruments` (PAR-2)."""
    if not req["symbols"] and req.get("universe") and req["universe"].get("name"):
        req["symbols"] = _universe_symbols(req, data_dir)
    if not req["symbols"]:
        return
    with db.connection() as conn:
        for item in req["symbols"]:
            _resolve_symbol(conn, item)


def _universe_symbols(req: dict[str, Any], data_dir: Path) -> list[dict[str, str]]:
    """The stored universe's members over the run window, as NSE cash symbols (capped at MAX_UNIVERSE_SYMBOLS)."""
    from . import backtest
    from .universes import load_point_in_time

    cap = backtest.MAX_UNIVERSE_SYMBOLS
    base = load_point_in_time(data_dir, req["universe"]["name"])
    members = sorted(base.members_over(date.fromisoformat(req["from"]), date.fromisoformat(req["to"])))
    if len(members) > cap:
        raise AppError(
            f"universe {req['universe']['name']!r} has {len(members)} members over {req['from']}..{req['to']}; at most "
            f"{cap} per run — shorten the window or use `algod strategy-test`",
            error_code="INVALID_PARAMS", http_status=400, details={"field": "universe", "members": len(members)},
        )
    return [{"symbol": s, "segment": "NSE_EQ", "instrument": "EQUITY", "security_id": ""} for s in members]


def _resolve_symbol(conn, item: dict[str, Any]) -> None:
    """Fill one symbol's segment, instrument type and (when blank) security id from the instrument master."""
    # The requested segment wins when the master has it (RELIANCE stays NSE_EQ even though BSE_EQ:… sorts
    # first); otherwise NSE cash, then indices (NIFTY typed with the default NSE_EQ resolves to IDX_I).
    row = conn.execute(
        "SELECT segment, instrument_type, security_id FROM instruments WHERE symbol = ? ORDER BY "
        "CASE WHEN upper(segment) = ? THEN 0 WHEN upper(segment) = 'NSE_EQ' THEN 1 WHEN upper(segment) = 'IDX_I' THEN 2 "
        "ELSE 3 END, instrument_id LIMIT 1",
        (item["symbol"], str(item.get("segment") or "").upper()),
    ).fetchone()
    if not row:
        return
    item["segment"] = str(row["segment"] or item["segment"] or "NSE_EQ").upper()
    item["instrument"] = str(row["instrument_type"] or item["instrument"] or "EQUITY").upper()
    if not item.get("security_id"):
        item["security_id"] = str(row["security_id"] or "")


def list_runs(
    db,
    *,
    strategy: str | None = None,
    status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 50,
    after: tuple[str, str] | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Keyset page of runs; `after` = (created_at, run_id) of the last row."""
    where, args = [], []
    if strategy:
        where.append("strategy = ?")
        args.append(strategy)
    if status:
        where.append("status = ?")
        args.append(status)
    if date_from:
        where.append("substr(created_at, 1, 10) >= ?")
        args.append(date_from)
    if date_to:
        where.append("substr(created_at, 1, 10) <= ?")
        args.append(date_to)
    if after is not None:
        where.append("(created_at < ? OR (created_at = ? AND run_id < ?))")
        args.extend([after[0], after[0], after[1]])
    sql = "SELECT * FROM backtest_runs"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY created_at DESC, run_id DESC LIMIT ?"
    args.append(limit + 1)
    with db.connection() as conn:
        rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
    has_more = len(rows) > limit
    out = []
    for r in rows[:limit]:
        metrics = {}
        try:
            metrics = json.loads(r.get("metrics_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            metrics = {}
        out.append(
            {
                "run_id": r["run_id"],
                "strategy": r["strategy"],
                "timeframe": r["timeframe"],
                "date_from": r["date_from"],
                "date_to": r["date_to"],
                "status": r["status"],
                "config_hash": r["config_hash"],
                "code_git_hash": r["code_git_hash"],
                "data_version_hash": r["data_version_hash"],
                "created_at": r["created_at"],
                "metrics": metrics,
            }
        )
    return out, has_more


def delete_run(db, data_dir: Path, run_id: str) -> None:
    manifest_path = _summary_path(data_dir, run_id)
    if not manifest_path.exists():
        raise AppError(f"Unknown backtest run {run_id!r}", error_code="NOT_FOUND", http_status=404)
    for path in (data_dir / "backtests").glob(f"{run_id}-*"):
        try:
            path.unlink()
        except OSError:
            logger.warning("could not delete artifact %s", path)
    with db.transaction() as conn:
        conn.execute("DELETE FROM backtest_runs WHERE run_id = ?", (run_id,))


def _segment_stats(rows: list[float]) -> dict[str, Any]:
    from decimal import Decimal

    wins = [r for r in rows if r > 0]
    losses = [r for r in rows if r < 0]
    gross_loss = -sum(losses)
    total = sum((Decimal(str(r)) for r in rows), Decimal(0))
    return {
        "trades": len(rows),
        "net_pnl": f"{total:.2f}",
        "win_rate": round(len(wins) / len(rows), 4) if rows else None,
        "avg_pnl": f"{(total / len(rows)):.2f}" if rows else None,
        "profit_factor": round(sum(wins) / gross_loss, 4) if gross_loss > 0 else None,
    }


def trade_breakdowns(trades: list[dict[str, Any]], oos_split_date: str | None = None) -> dict[str, Any]:
    """year / month / day-of-week net-PnL buckets (+ IS/OOS by exit date) from trade rows."""
    from collections import defaultdict

    by_year: dict[str, float] = defaultdict(float)
    by_month: dict[str, float] = defaultdict(float)
    by_dow: dict[str, float] = defaultdict(float)
    is_rows: list[float] = []
    oos_rows: list[float] = []
    dow_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    for t in trades:
        exit_ts = str(t.get("exit_ts") or "")
        net = float(t.get("net_pnl") or 0)
        if len(exit_ts) < 10:
            continue
        try:
            d = date.fromisoformat(exit_ts[:10])
        except ValueError:
            continue
        by_year[d.strftime("%Y")] += net
        by_month[d.strftime("%Y-%m")] += net
        by_dow[dow_names[d.weekday()]] += net
        if oos_split_date:
            (oos_rows if d >= date.fromisoformat(oos_split_date) else is_rows).append(net)

    def _r(d: dict[str, float]) -> dict[str, float]:
        return {k: round(v, 2) for k, v in sorted(d.items())}

    ios = (
        {
            "split_date": oos_split_date,
            "rule": "by exit date: OOS = exit on/after split_date",
            "in_sample": _segment_stats(is_rows),
            "out_of_sample": _segment_stats(oos_rows),
        }
        if oos_split_date
        else None
    )
    return {
        "by_year": _r(by_year),
        "by_month": _r(by_month),
        "by_day_of_week": _r(by_dow),
        "in_vs_out_of_sample": ios,
    }
