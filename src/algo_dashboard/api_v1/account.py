"""ACC-* endpoints: account overview (broker = source of truth, cached)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from ..config import Settings
from ..errors import AppError
from ..services.account import (
    BLOCKS,
    read_block,
    read_funds,
    reconcile_positions,
    sync_account,
)
from .common import db, decode_cursor, encode_cursor, now_iso, page, runner

router = APIRouter(prefix="/api/v1")


def _require_creds() -> None:
    if not Settings.load().has_dhan_credentials:
        raise AppError(
            "No credentials configured — PUT /api/v1/broker/credentials first",
            error_code="PRECONDITION_FAILED",
            http_status=412,
        )


def _paged(items: list[Any], cursor: str | None, limit: int) -> dict[str, Any]:
    cur = decode_cursor(cursor)
    offset = int(cur.get("o", 0) or 0)
    limit = max(1, min(limit, 500))
    window = items[offset : offset + limit]
    has_more = offset + limit < len(items)
    next_cursor = encode_cursor({"o": offset + limit}) if has_more else None
    return page(window, next_cursor, has_more)


@router.get("/account/funds")
def account_funds(refresh: bool = False) -> dict[str, Any]:
    """ACC-01 — funds & margins (broker-sourced, cached with synced_at)."""
    _require_creds()
    return read_funds(db(), refresh=refresh)


@router.get("/account/holdings")
def account_holdings(refresh: bool = False, limit: int = 100, cursor: str | None = None) -> dict[str, Any]:
    _require_creds()
    out = read_block(db(), "holdings", refresh=refresh)
    result = _paged(out["items"], cursor, limit)
    result.update({"synced_at": out["synced_at"], "source": out["source"]})
    return result


@router.get("/account/positions")
def account_positions(refresh: bool = False, limit: int = 100, cursor: str | None = None) -> dict[str, Any]:
    """ACC-03 — positions + reconciliation against local deployment positions."""
    _require_creds()
    database = db()
    out = read_block(database, "positions", refresh=refresh)
    result = _paged(out["items"], cursor, limit)
    result.update(
        {
            "synced_at": out["synced_at"],
            "source": out["source"],
            "reconciliation": reconcile_positions(database, out["items"]),
        }
    )
    return result


@router.get("/account/orders")
def account_orders(
    refresh: bool = False,
    status: str | None = None,
    limit: int = 100,
    cursor: str | None = None,
) -> dict[str, Any]:
    _require_creds()
    out = read_block(db(), "orders", refresh=refresh)
    items = out["items"]
    if status:
        items = [o for o in items if str(o.get("orderStatus", "")).upper() == status.upper()]
    result = _paged(items, cursor, limit)
    result.update({"synced_at": out["synced_at"], "source": out["source"]})
    return result


@router.get("/account/trades")
def account_trades(refresh: bool = False, limit: int = 100, cursor: str | None = None) -> dict[str, Any]:
    _require_creds()
    out = read_block(db(), "trades", refresh=refresh)
    result = _paged(out["items"], cursor, limit)
    result.update({"synced_at": out["synced_at"], "source": out["source"]})
    return result


@router.post("/account/sync", status_code=202)
def account_sync() -> dict[str, Any]:
    """ACC-06 — pull every block into the local cache (202 + job id)."""
    _require_creds()
    params = {"blocks": list(BLOCKS)}
    new = runner().submit("account_sync", sync_account, params, params=params)
    return {"job_id": new["job_id"], "status": new["status"], "submitted_at": now_iso()}
