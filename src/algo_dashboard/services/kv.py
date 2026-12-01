"""Tiny JSON key/value helpers over the `settings` table."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def kv_get(db, key: str) -> tuple[dict[str, Any], str | None]:
    with db.connection() as conn:
        row = conn.execute("SELECT value_json, updated_at FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return {}, None
    try:
        parsed = json.loads(row["value_json"])
    except (TypeError, json.JSONDecodeError):
        return {}, row["updated_at"]
    return (parsed if isinstance(parsed, dict) else {}), row["updated_at"]


def kv_put(db, key: str, value: dict[str, Any], actor: str = "api") -> str:
    ts = now_iso()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO settings (key, value_json, updated_at, updated_by) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at, "
            "updated_by=excluded.updated_by",
            (key, json.dumps(value), ts, actor),
        )
        conn.execute(
            "INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES (?, ?, ?, ?, ?)",
            (actor, f"settings.{key}.update", key, json.dumps(value), ts),
        )
    return ts
