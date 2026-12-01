"""Strategy parameter presets (STR-04..07)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from ..errors import AppError
from ..strategies import registry as strategy_registry


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "preset_id": r["preset_id"], "strategy_id": r["strategy_id"], "name": r["name"],
        "params": json.loads(r["params_json"]), "created_at": r["created_at"], "updated_at": r["updated_at"],
    }


def _validated(strategy_id: str, params: Any) -> dict[str, Any]:
    cls = strategy_registry.get(strategy_id)
    if cls is None:
        raise AppError(f"Unknown strategy {strategy_id!r}", error_code="NOT_FOUND", http_status=404)
    if not isinstance(params, dict):
        raise AppError("params must be an object", error_code="INVALID_PARAMS", http_status=400)
    model = getattr(cls, "params_model", None)
    if model is None:
        return params
    try:
        return model.model_validate(params).model_dump(mode="json")
    except Exception as exc:  # pydantic ValidationError
        raise AppError(f"Invalid strategy params: {exc}", error_code="INVALID_PARAMS", http_status=400) from exc


def _clean_name(name: Any) -> str:
    name = str(name or "").strip()
    if not name or len(name) > 60:
        raise AppError("name must be 1-60 characters", error_code="INVALID_PARAMS", http_status=400)
    return name


def list_presets(db, strategy_id: str) -> list[dict[str, Any]]:
    if strategy_registry.get(strategy_id) is None:
        raise AppError(f"Unknown strategy {strategy_id!r}", error_code="NOT_FOUND", http_status=404)
    with db.connection() as conn:
        rows = conn.execute(
            "SELECT * FROM strategy_presets WHERE strategy_id = ? ORDER BY lower(name)", (strategy_id,)
        ).fetchall()
    return [_row(r) for r in rows]


def create_preset(db, strategy_id: str, name: Any, params: Any) -> dict[str, Any]:
    name = _clean_name(name)
    params = _validated(strategy_id, params)
    pid = f"pre-{uuid.uuid4().hex[:10]}"
    now = _now()
    try:
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO strategy_presets (preset_id, strategy_id, name, params_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (pid, strategy_id, name, json.dumps(params), now, now),
            )
    except sqlite3.IntegrityError as exc:
        raise AppError(f"a preset named {name!r} already exists", error_code="CONFLICT", http_status=409) from exc
    return get_preset(db, strategy_id, pid)


def get_preset(db, strategy_id: str, preset_id: str) -> dict[str, Any]:
    with db.connection() as conn:
        r = conn.execute(
            "SELECT * FROM strategy_presets WHERE strategy_id = ? AND preset_id = ?", (strategy_id, preset_id)
        ).fetchone()
    if r is None:
        raise AppError(f"Unknown preset {preset_id!r}", error_code="NOT_FOUND", http_status=404)
    return _row(r)


def update_preset(db, strategy_id: str, preset_id: str, body: dict[str, Any]) -> dict[str, Any]:
    cur = get_preset(db, strategy_id, preset_id)
    name = _clean_name(body["name"]) if "name" in body else cur["name"]
    params = _validated(strategy_id, body["params"]) if "params" in body else cur["params"]
    try:
        with db.transaction() as conn:
            conn.execute(
                "UPDATE strategy_presets SET name = ?, params_json = ?, updated_at = ? WHERE preset_id = ?",
                (name, json.dumps(params), _now(), preset_id),
            )
    except sqlite3.IntegrityError as exc:
        raise AppError(f"a preset named {name!r} already exists", error_code="CONFLICT", http_status=409) from exc
    return get_preset(db, strategy_id, preset_id)


def delete_preset(db, strategy_id: str, preset_id: str) -> None:
    get_preset(db, strategy_id, preset_id)
    with db.transaction() as conn:
        conn.execute("DELETE FROM strategy_presets WHERE preset_id = ?", (preset_id,))
