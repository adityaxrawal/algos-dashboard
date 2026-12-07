"""Watchlists (API_SPEC INS-04..08). Names are unique case-insensitively."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from ..errors import AppError

logger = logging.getLogger(__name__)

MAX_ITEMS = 500


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned or len(cleaned) > 40:
        raise AppError(
            "Watchlist name must be 1-40 characters",
            error_code="INVALID_PARAMS",
            http_status=400,
            details={"name": "1-40 chars"},
        )
    if any(ord(ch) < 32 for ch in cleaned):
        raise AppError(
            "Watchlist name contains control characters",
            error_code="INVALID_PARAMS",
            http_status=400,
            details={"name": "invalid characters"},
        )
    return cleaned


def _find_by_name(db, name: str) -> dict[str, Any] | None:
    with db.connection() as conn:
        row = conn.execute(
            "SELECT * FROM watchlists WHERE lower(name) = lower(?)", (name,)
        ).fetchone()
        return dict(row) if row else None


def _require(db, watchlist_id: str) -> dict[str, Any]:
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM watchlists WHERE watchlist_id = ?", (watchlist_id,)).fetchone()
    if row is None:
        raise AppError(f"Unknown watchlist {watchlist_id!r}", error_code="NOT_FOUND", http_status=404)
    return dict(row)


def _items(db, watchlist_id: str) -> list[dict[str, Any]]:
    with db.connection() as conn:
        rows = conn.execute(
            """
            SELECT wi.instrument_id, wi.position, i.symbol, i.segment, i.instrument_type,
                   i.security_id, i.lot_size, i.expiry, i.strike, i.option_type, i.kind
              FROM watchlist_items wi
              LEFT JOIN instruments i ON i.instrument_id = wi.instrument_id
             WHERE wi.watchlist_id = ?
             ORDER BY wi.position, wi.instrument_id
            """,
            (watchlist_id,),
        ).fetchall()
    return [
        {
            "instrument_id": r["instrument_id"],
            "position": r["position"],
            "symbol": r["symbol"],
            "segment": r["segment"],
            "instrument_type": r["instrument_type"],
            "security_id": r["security_id"],
            "lot_size": r["lot_size"],
            "expiry": r["expiry"],
            "strike": str(r["strike"]) if r["strike"] is not None else None,
            "option_type": r["option_type"],
            "kind": r["kind"],
            "in_master": r["symbol"] is not None,
        }
        for r in rows
    ]


def _summary(row: dict[str, Any], item_count: int) -> dict[str, Any]:
    return {
        "watchlist_id": row["watchlist_id"],
        "name": row["name"],
        "item_count": item_count,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_watchlists(db) -> dict[str, Any]:
    with db.connection() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM watchlists ORDER BY lower(name)").fetchall()]
        counts = {
            r["watchlist_id"]: r["n"]
            for r in conn.execute(
                "SELECT watchlist_id, COUNT(*) AS n FROM watchlist_items GROUP BY watchlist_id"
            ).fetchall()
        }
    return {"items": [_summary(r, counts.get(r["watchlist_id"], 0)) for r in rows]}


def create_watchlist(db, name: str) -> dict[str, Any]:
    cleaned = _validate_name(name)
    if _find_by_name(db, cleaned) is not None:
        raise AppError(
            f"A watchlist named {cleaned!r} already exists",
            error_code="CONFLICT",
            http_status=409,
            details={"name": cleaned},
        )
    wid = f"wl_{uuid.uuid4().hex[:12]}"
    now = _now()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO watchlists (watchlist_id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (wid, cleaned, now, now),
        )
    return _summary({"watchlist_id": wid, "name": cleaned, "created_at": now, "updated_at": now}, 0)


def get_watchlist(db, watchlist_id: str) -> dict[str, Any]:
    row = _require(db, watchlist_id)
    items = _items(db, watchlist_id)
    out = _summary(row, len(items))
    out["items"] = items
    return out


def update_watchlist(db, watchlist_id: str, *, name: str | None = None, instrument_ids: list[str] | None = None) -> dict[str, Any]:
    _require(db, watchlist_id)
    if name is not None:
        cleaned = _validate_name(name)
        existing = _find_by_name(db, cleaned)
        if existing is not None and existing["watchlist_id"] != watchlist_id:
            raise AppError(
                f"A watchlist named {cleaned!r} already exists",
                error_code="CONFLICT",
                http_status=409,
                details={"name": cleaned},
            )
        with db.transaction() as conn:
            conn.execute(
                "UPDATE watchlists SET name = ?, updated_at = ? WHERE watchlist_id = ?",
                (cleaned, _now(), watchlist_id),
            )
    if instrument_ids is not None:
        if len(instrument_ids) > MAX_ITEMS:
            raise AppError(
                f"at most {MAX_ITEMS} instruments per watchlist",
                error_code="INVALID_PARAMS",
                http_status=400,
            )
        seen: set[str] = set()
        unique: list[str] = []
        for raw in instrument_ids:
            iid = str(raw).strip()
            if not iid or iid in seen:
                continue
            seen.add(iid)
            unique.append(iid)
        now = _now()
        with db.transaction() as conn:
            conn.execute("DELETE FROM watchlist_items WHERE watchlist_id = ?", (watchlist_id,))
            conn.executemany(
                """
                INSERT INTO watchlist_items (watchlist_id, instrument_id, position, added_at)
                VALUES (?, ?, ?, ?)
                """,
                [(watchlist_id, iid, pos, now) for pos, iid in enumerate(unique)],
            )
            conn.execute("UPDATE watchlists SET updated_at = ? WHERE watchlist_id = ?", (now, watchlist_id))
    return get_watchlist(db, watchlist_id)


def delete_watchlist(db, watchlist_id: str) -> None:
    _require(db, watchlist_id)  # raises NOT_FOUND when missing
    with db.transaction() as conn:
        conn.execute("DELETE FROM watchlist_items WHERE watchlist_id = ?", (watchlist_id,))
        conn.execute("DELETE FROM watchlists WHERE watchlist_id = ?", (watchlist_id,))
