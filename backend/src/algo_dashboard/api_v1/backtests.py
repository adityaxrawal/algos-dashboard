"""BT-* endpoints: backtest runs (docs/api/reference.md §4.2)."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pandas as pd
from fastapi import APIRouter, Query, Response

from ..errors import AppError
from ..services import analytics as analytics_svc
from ..services import backtest as bt_svc
from ..services.research_guard import ResearchGuard
from ..strategies import registry as strategy_registry
from .common import (
    data_dir,
    db,
    decode_cursor,
    encode_cursor,
    now_iso,
    page,
    research_dir,
    runner,
)
from .schemas import BacktestRequest

router = APIRouter(prefix="/api/v1")


def _db_dir():
    return db(), data_dir()


@router.post("/backtests", status_code=202)
def create_backtest(body: BacktestRequest) -> dict[str, Any]:
    """BT-01 — queue a backtest (202 + run_id + job_id + queue position)."""
    params = body.model_dump(by_alias=True)
    config = bt_svc.validate_request(params)
    strategy_registry.require(config["strategy_id"])  # 412 before anything queues
    bt_svc.resolve_symbols_from_db(config, db(), data_dir())
    params["symbols"] = config["symbols"]
    guard = ResearchGuard(research_dir())
    plan = guard.plan_backtest(config)
    flags = guard.check(plan)  # 409 HOLDOUT_LOCKED before anything queues (PRC-1)

    with db().connection() as conn:
        active = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE job_type = 'backtest' AND status IN ('queued','running')"
        ).fetchone()["n"]

    run_id = f"bt-{uuid.uuid4().hex[:12]}"
    params["run_id"] = run_id
    params["holdout_read"] = flags["holdout_read"]
    new = runner().submit("backtest", bt_svc.run_backtest, params, params=params)
    guard.commit(plan, "backtest", run_id)  # PRC-2: counted as a trial of its prereg, hold-out reads logged
    return {
        "run_id": run_id,
        "job_id": new["job_id"],
        "status": "queued",
        "queue_position": int(active),
        "submitted_at": now_iso(),
        "holdout_read": flags["holdout_read"],
    }


@router.get("/backtests")
def list_backtests(
    strategy: str | None = None,
    status: str | None = None,
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    """BT-02 — run history (newest first, keyset cursor)."""
    limit = max(1, min(limit, 200))
    cur = decode_cursor(cursor)
    after = (str(cur["c"]), str(cur["i"])) if cur.get("c") and cur.get("i") else None
    items, has_more = bt_svc.list_runs(db(), strategy=strategy, status=status, date_from=from_, date_to=to, limit=limit, after=after)
    next_cursor = None
    if has_more and items:
        next_cursor = encode_cursor({"c": items[-1]["created_at"], "i": items[-1]["run_id"]})
    return page(items, next_cursor, has_more)


@router.get("/backtests/compare")
def compare_backtests(ids: str) -> dict[str, Any]:
    """BT-09 — side-by-side config + metrics for up to 6 runs."""
    run_ids = [i.strip() for i in ids.split(",") if i.strip()][:6]
    if not run_ids:
        raise AppError("ids is required (comma-separated, max 6)", error_code="INVALID_PARAMS", http_status=400)
    out = []
    for rid in run_ids:
        m = bt_svc.load_manifest(data_dir(), rid)
        out.append({"run_id": rid, "config": m.get("config"), "metrics": m.get("metrics")})
    return {"items": out}


@router.get("/backtests/{run_id}")
def get_backtest(run_id: str) -> dict[str, Any]:
    """BT-03 — detail: stored input config + config/code/data hashes."""
    directory = data_dir()
    manifest_path = bt_svc._summary_path(directory, run_id)
    if manifest_path.exists():
        return bt_svc.load_manifest(directory, run_id)
    # not finished yet (or never ran): fall back to the queued job's params
    with db().connection() as conn:
        row = conn.execute(
            "SELECT job_id, status, params_json, error, created_at FROM jobs "
            "WHERE job_type = 'backtest' AND json_extract(params_json, '$.run_id') = ? "
            "ORDER BY created_at DESC LIMIT 1",
            (run_id,),
        ).fetchone()
    if row is None:
        raise AppError(f"Unknown backtest run {run_id!r}", error_code="NOT_FOUND", http_status=404)
    if row["status"] == "completed":
        # job finished but artifacts are gone -> the run was deleted (BT-10)
        raise AppError(f"Unknown backtest run {run_id!r}", error_code="NOT_FOUND", http_status=404)
    try:
        params = json.loads(row["params_json"] or "{}")
    except (TypeError, json.JSONDecodeError):
        params = {}
    return {
        "run_id": run_id,
        "status": row["status"],
        "job_id": row["job_id"],
        "error": row["error"],
        "config": params,
        "config_hash": None,
        "code_git_hash": None,
        "data_version_hash": None,
        "created_at": row["created_at"],
    }


def _read_csv(run_id: str, suffix: str) -> pd.DataFrame:
    path = bt_svc._artifact(data_dir(), run_id, suffix)
    if not path.exists():
        raise AppError(f"No {suffix.strip('-')} artifact for {run_id!r}", error_code="NOT_FOUND", http_status=404)
    try:
        return pd.read_csv(path)
    except pd.errors.EmptyDataError:
        return pd.DataFrame()  # a run with zero trades/rows is valid
    except Exception as exc:
        raise AppError(f"Unreadable {suffix} artifact", error_code="INTERNAL_ERROR", http_status=500) from exc


def _offset_page(records: list[dict[str, Any]], cursor: str | None, limit: int) -> dict[str, Any]:
    cur = decode_cursor(cursor)
    offset = int(cur.get("o", 0) or 0)
    limit = max(1, min(limit, 5000))
    window = records[offset : offset + limit]
    has_more = offset + limit < len(records)
    return page(window, encode_cursor({"o": offset + limit}) if has_more else None, has_more)


@router.get("/backtests/{run_id}/trades")
def backtest_trades(run_id: str, limit: int = 500, cursor: str | None = None) -> dict[str, Any]:
    """BT-04 — trade list (CSV artifact → records)."""
    bt_svc.load_manifest(data_dir(), run_id)  # 404 for unknown runs
    frame = _read_csv(run_id, "-trades.csv")
    records = json.loads(frame.to_json(orient="records", date_format="iso"))
    return _offset_page(records, cursor, limit)


@router.get("/backtests/{run_id}/equity")
def backtest_equity(run_id: str, limit: int = 5000, cursor: str | None = None) -> dict[str, Any]:
    """BT-05 — equity curve points."""
    bt_svc.load_manifest(data_dir(), run_id)
    frame = _read_csv(run_id, "-equity.csv")
    frame = frame.rename(columns={frame.columns[0]: "ts", "equity": "equity"})
    records = [{"ts": str(r["ts"]), "equity": float(r["equity"])} for r in frame.to_dict("records")]
    return _offset_page(records, cursor, limit)


@router.get("/backtests/{run_id}/metrics")
def backtest_metrics(run_id: str) -> dict[str, Any]:
    """BT-06 — metrics + year/month/day-of-week breakdowns."""
    manifest = bt_svc.load_manifest(data_dir(), run_id)
    trades: list[dict[str, Any]] = []
    path = bt_svc._artifact(data_dir(), run_id, "-trades.csv")
    if path.exists():
        frame = _read_csv(run_id, "-trades.csv")
        trades = json.loads(frame.to_json(orient="records", date_format="iso"))
    return {
        "run_id": run_id,
        "metrics": manifest.get("metrics") or {},
        "breakdowns": bt_svc.trade_breakdowns(
            trades, (manifest.get("config") or {}).get("oos_split_date")
        ),
        "skipped_trades": manifest.get("skipped_trades") or {},
        "rejected_count": manifest.get("rejected_count"),
    }


@router.get("/backtests/{run_id}/analytics")
def backtest_analytics(run_id: str, window: int = 63) -> dict[str, Any]:
    """BT-12 — rolling Sharpe/vol, benchmark-relative stats, regime attribution, MAE/MFE and cost attribution."""
    return analytics_svc.run_analytics(data_dir(), run_id, window)


@router.get("/backtests/{run_id}/export")
def backtest_export(run_id: str, what: str = "trades") -> Response:
    """BT-07 — CSV export of trades | equity | metrics."""
    if what not in ("trades", "equity", "metrics"):
        raise AppError("what must be trades|equity|metrics", error_code="INVALID_PARAMS", http_status=400)
    if what == "metrics":
        manifest = bt_svc.load_manifest(data_dir(), run_id)
        metrics = manifest.get("metrics") or {}
        csv = "metric,value\n" + "\n".join(f"{k},{v}" for k, v in metrics.items())
        return Response(
            content=csv,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{run_id}-metrics.csv"'},
        )
    suffix = "-trades.csv" if what == "trades" else "-equity.csv"
    path = bt_svc._artifact(data_dir(), run_id, suffix)
    if not path.exists():
        raise AppError(f"No {what} artifact for {run_id!r}", error_code="NOT_FOUND", http_status=404)
    return Response(
        content=path.read_text(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{run_id}-{what}.csv"'},
    )


@router.post("/backtests/{run_id}/clone", status_code=202)
def clone_backtest(run_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """BT-08 — clone a run with partial parameter overrides → new 202 run."""
    manifest = bt_svc.load_manifest(data_dir(), run_id)
    stored = dict(manifest.get("config") or {})
    overrides = body or {}
    if not isinstance(overrides, dict):
        raise AppError("overrides must be an object", error_code="INVALID_PARAMS", http_status=400)
    merged = {**stored, **overrides}
    merged.pop("run_id", None)
    config = bt_svc.validate_request(merged)
    strategy_registry.require(config["strategy_id"])
    guard = ResearchGuard(research_dir())
    plan = guard.plan_backtest(config)
    flags = guard.check(plan)

    new_run_id = f"bt-{uuid.uuid4().hex[:12]}"
    merged["run_id"] = new_run_id
    merged["holdout_read"] = flags["holdout_read"]
    new = runner().submit("backtest", bt_svc.run_backtest, merged, params=merged)
    guard.commit(plan, "backtest", new_run_id)
    return {
        "run_id": new_run_id,
        "job_id": new["job_id"],
        "cloned_from": run_id,
        "status": "queued",
        "submitted_at": now_iso(),
    }


@router.delete("/backtests/{run_id}", status_code=204)
def delete_backtest(run_id: str) -> None:
    """BT-10 — delete run + artifacts."""
    bt_svc.delete_run(db(), data_dir(), run_id)
