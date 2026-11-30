"""Shared helpers for the /api/v1 surface (API_SPEC.md)."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import Settings
from ..db import Database


def data_dir() -> Path:
    return Settings.load().data_dir


def db() -> Database:
    return Database(data_dir() / "algo.db")


def runner():
    """The process-wide JobRunner singleton (defined in api.py)."""
    from ..api import _jobs

    return _jobs()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---- cursor pagination ---------------------------------------------------


def encode_cursor(payload: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()


def decode_cursor(cursor: str | None) -> dict[str, Any]:
    if not cursor:
        return {}
    try:
        raw = base64.urlsafe_b64decode(cursor.encode())
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except Exception:  # noqa: BLE001 — a bad cursor behaves like "first page"
        return {}


def page(items: list[Any], next_cursor: str | None, has_more: bool) -> dict[str, Any]:
    return {"items": items, "next_cursor": next_cursor, "has_more": has_more}


# ---- job row mapping (DB row + live memory overlay) -----------------------


def job_payload(job_id: str) -> dict[str, Any] | None:
    """JobRecord-shaped payload: live runner state when known, else DB row."""
    live = runner().get(job_id)
    row = _db_job_row(job_id)
    if live is None and row is None:
        return None
    if row is None:
        return live
    payload = {
        "job_id": row["job_id"],
        "kind": row["job_type"],
        "status": row["status"],
        "progress": int(row["progress_pct"] or 0),
        "params": _loads(row["params_json"]),
        "result": _loads(row["result_json"]),
        "error": row["error"],
        "error_code": None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "logs": [],
        "cancel_requested": False,
    }
    if live is not None:  # fresher progress/logs/cancel flag
        payload.update(
            {
                "status": live["status"],
                "progress": live["progress"],
                "logs": live.get("logs", []),
                "result": live.get("result", payload["result"]),
                "error": live.get("error", payload["error"]),
                "error_code": live.get("error_code"),
                "cancel_requested": live.get("cancel_requested", False),
            }
        )
    return payload


def _db_job_row(job_id: str) -> dict[str, Any] | None:
    with db().connection() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return dict(row) if row is not None else None


def _loads(raw: Any) -> Any:
    if not raw:
        return None if raw is None else {}
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None
