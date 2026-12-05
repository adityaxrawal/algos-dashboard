"""SYS-* endpoints: health, status, job list/detail/cancel/resume/retry."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from ..errors import AppError
from .common import (
    data_dir,
    db,
    decode_cursor,
    encode_cursor,
    job_payload,
    now_iso,
    page,
    runner,
)

router = APIRouter(prefix="/api/v1")

_JOB_STATES = ("queued", "running", "completed", "failed", "cancelled")
_TERMINAL = ("completed", "failed", "cancelled")


def _version() -> str:
    try:
        from importlib.metadata import version

        return version("algo-dashboard")
    except Exception:  # noqa: BLE001
        return "0.1.0"


@router.get("/health")
def health() -> dict[str, Any]:
    from ..db.migrations import current_schema_version

    conn = db().connect()
    try:
        schema_ok = current_schema_version(conn) >= 1
    finally:
        conn.close()
    return {
        "status": "ok",
        "utc_time": now_iso(),
        "db_ok": bool(schema_ok),
        "version": _version(),
    }


@router.get("/system/status")
def system_status() -> dict[str, Any]:
    from ..config import Settings
    from ..db.migrations import current_schema_version
    from ..services.coverage import TIMEFRAMES, list_files
    from ..services.deployments import STREAM_STATES

    settings = Settings.load()
    conn = db().connect()
    try:
        schema_version = current_schema_version(conn)
        counts = {
            r["status"]: r["n"]
            for r in conn.execute(
                "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"
            ).fetchall()
        }
        coverage_rows = conn.execute("SELECT COUNT(*) AS n FROM candle_coverage").fetchone()["n"]
        instrument_rows = conn.execute("SELECT COUNT(*) AS n FROM instruments").fetchone()["n"]
    finally:
        conn.close()

    root = data_dir()
    files_by_tf = {tf: len(list_files(root, tf)) for tf in TIMEFRAMES}
    return {
        "generated_at": now_iso(),
        "version": _version(),
        "db": {"ok": True, "schema_version": schema_version},
        "jobs": {state: int(counts.get(state, 0)) for state in _JOB_STATES},
        "dhan": {"credentials_configured": settings.has_dhan_credentials},
        "data": {
            "root": str(root),
            "symbols_with_files": files_by_tf,
            "coverage_cells": coverage_rows,
        },
        "instruments": {"rows": instrument_rows},
        # Deployment states whose positions/P&L the UI fetches and the stream snapshots (one definition, server side).
        "deployments": {"stream_states": list(STREAM_STATES)},
    }


@router.get("/system/jobs")
def list_jobs(
    status: str | None = None,
    kind: str | None = None,
    limit: int = 30,
    cursor: str | None = None,
) -> dict[str, Any]:
    limit = max(1, min(limit, 200))
    if status is not None and status not in _JOB_STATES:
        raise AppError(
            f"Unknown status {status!r}; expected one of {', '.join(_JOB_STATES)}",
            error_code="INVALID_PARAMS",
            http_status=400,
        )
    cur = decode_cursor(cursor)
    where: list[str] = []
    args: list[Any] = []
    if status:
        where.append("status = ?")
        args.append(status)
    if kind:
        where.append("job_type = ?")
        args.append(kind)
    if cur.get("c") and cur.get("i"):
        where.append("(created_at < ? OR (created_at = ? AND job_id < ?))")
        args.extend([cur["c"], cur["c"], cur["i"]])
    sql = "SELECT * FROM jobs"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY created_at DESC, job_id DESC LIMIT ?"
    args.append(limit + 1)

    with db().connection() as conn:
        rows = [dict(r) for r in conn.execute(sql, args).fetchall()]

    has_more = len(rows) > limit
    rows = rows[:limit]
    items = [job_payload(r["job_id"]) for r in rows]
    items = [i for i in items if i is not None]
    next_cursor = None
    if has_more and rows:
        next_cursor = encode_cursor({"c": rows[-1]["created_at"], "i": rows[-1]["job_id"]})
    return page(items, next_cursor, has_more)


@router.get("/system/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    payload = job_payload(job_id)
    if payload is None:
        raise AppError(f"Unknown job {job_id!r}", error_code="NOT_FOUND", http_status=404)
    return payload


@router.post("/system/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict[str, Any]:
    live = runner().request_cancel(job_id)
    if live is not None:
        return live
    payload = job_payload(job_id)
    if payload is None:
        raise AppError(f"Unknown job {job_id!r}", error_code="NOT_FOUND", http_status=404)
    if payload["status"] in ("queued", "running"):
        # Row survived a restart without a worker — mark it interrupted.
        with db().transaction() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'failed', error = 'interrupted by restart', updated_at = ? WHERE job_id = ?",
                (now_iso(), job_id),
            )
        payload = job_payload(job_id)
    return payload


def _resumable_params(payload: dict[str, Any]) -> dict[str, Any]:
    params = payload.get("params")
    if not isinstance(params, dict) or not params:
        raise AppError(
            "Only jobs stored with parameters (ingest/sync) can be resumed or retried",
            error_code="INVALID_PARAMS",
            http_status=400,
            details={"job_id": payload["job_id"], "kind": payload["kind"]},
        )
    return params


def _require_status(payload: dict[str, Any], allowed: tuple[str, ...], action: str) -> None:
    if payload["status"] not in allowed:
        raise AppError(
            f"Cannot {action} a job in status {payload['status']!r}",
            error_code="CONFLICT",
            http_status=409,
            details={"status": payload["status"]},
        )


@router.post("/system/jobs/{job_id}/resume", status_code=202)
def resume_job(job_id: str) -> dict[str, Any]:
    """Resume a cancelled ingest: re-queues the same (idempotent) range."""
    payload = job_payload(job_id)
    if payload is None:
        raise AppError(f"Unknown job {job_id!r}", error_code="NOT_FOUND", http_status=404)
    _require_status(payload, ("cancelled",), "resume")
    if payload["kind"] != "ingest":
        raise AppError(
            "Only ingest jobs support resume",
            error_code="INVALID_PARAMS",
            http_status=400,
            details={"kind": payload["kind"]},
        )
    from ..services.ingest import (
        ingest_fingerprint,
        run_ingest,
        validate_ingest_request,
    )

    params = validate_ingest_request(_resumable_params(payload))
    fp = ingest_fingerprint(params["symbols"], params["timeframe"], params["from"], params["to"])
    new = runner().submit("ingest", run_ingest, params, params=params, ingest_fingerprint=fp)
    return _queued(new, resumed_from=job_id)


@router.post("/system/jobs/{job_id}/retry", status_code=202)
def retry_job(job_id: str) -> dict[str, Any]:
    """Retry a failed job with its original parameters."""
    payload = job_payload(job_id)
    if payload is None:
        raise AppError(f"Unknown job {job_id!r}", error_code="NOT_FOUND", http_status=404)
    _require_status(payload, ("failed",), "retry")
    params = _resumable_params(payload)
    kind = payload["kind"]
    if kind == "ingest":
        from ..services.ingest import (
            ingest_fingerprint,
            run_ingest,
            validate_ingest_request,
        )

        validated = validate_ingest_request(params)
        fp = ingest_fingerprint(validated["symbols"], validated["timeframe"], validated["from"], validated["to"])
        new = runner().submit("ingest", run_ingest, validated, params=validated, ingest_fingerprint=fp)
    elif kind == "instruments_sync":
        from ..services.instruments import sync_instrument_master

        new = runner().submit("instruments_sync", sync_instrument_master, params, params=params)
    elif kind == "account_sync":
        from ..services.account import sync_account

        new = runner().submit("account_sync", sync_account, params, params=params)
    else:
        raise AppError(
            f"No retry handler for job kind {kind!r}",
            error_code="INVALID_PARAMS",
            http_status=400,
            details={"kind": kind},
        )
    return _queued(new, retried_from=job_id)


def _queued(new: dict[str, Any], **extra: Any) -> dict[str, Any]:
    out = {"job_id": new["job_id"], "status": new["status"]}
    out.update(extra)
    return out
