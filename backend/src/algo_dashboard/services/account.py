"""Account overview service (API_SPEC ACC-*).

Broker is the source of truth; we keep a local cache (settings key
`account_cache`) with per-block `synced_at` so the UI can show age and a
refresh button. Reconciliation compares the broker's positions against the
local deployment `positions` table.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from ..config import Settings
from ..data.dhan_client import DhanClient
from ..errors import AppError

logger = logging.getLogger(__name__)

BLOCKS = ("funds", "holdings", "positions", "orders", "trades")
CACHE_KEY = "account_cache"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _client() -> DhanClient:
    settings = Settings.load()
    if not settings.has_dhan_credentials:
        raise AppError(
            "No credentials configured — PUT /api/v1/broker/credentials first",
            error_code="PRECONDITION_FAILED",
            http_status=412,
        )
    return DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)


def _fetch_block(client: DhanClient, block: str) -> Any:
    if block == "funds":
        raw = client.fund_limits()
        return raw.get("data", raw) if isinstance(raw, dict) else raw
    if block == "holdings":
        return client.holdings()
    if block == "positions":
        return client.positions()
    if block == "orders":
        return client.order_list()
    if block == "trades":
        return client.trades()
    raise ValueError(f"unknown block {block!r}")


def load_cache(db) -> dict[str, Any]:
    with db.connection() as conn:
        row = conn.execute("SELECT value_json FROM settings WHERE key = ?", (CACHE_KEY,)).fetchone()
    if row is None:
        return {}
    try:
        parsed = json.loads(row["value_json"])
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def _save_cache(db, cache: dict[str, Any]) -> None:
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO settings (key, value_json, updated_at, updated_by)
            VALUES (?, ?, ?, 'account_sync')
            ON CONFLICT(key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at,
                updated_by = excluded.updated_by
            """,
            (CACHE_KEY, json.dumps(cache, default=str), _now()),
        )


def sync_account(log, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Job fn: pull every block from Dhan into the local cache."""
    from ..db import Database

    settings = Settings.load()
    db = Database(settings.data_dir / "algo.db")
    client = _client()
    cache = load_cache(db)
    blocks = [b for b in (params or {}).get("blocks", BLOCKS) if b in BLOCKS] or list(BLOCKS)
    synced: dict[str, str] = {}
    for i, block in enumerate(blocks):
        data = _fetch_block(client, block)
        entry = cache.get(block) if isinstance(cache.get(block), dict) else {}
        if not isinstance(entry, dict):
            entry = {}
        entry = {**entry, "data": data, "synced_at": _now()}
        cache[block] = entry
        synced[block] = entry["synced_at"]
        log(f"Synced {block}", int(100 * (i + 1) / len(blocks)))
    cache["last_sync"] = _now()
    _save_cache(db, cache)
    return {"blocks": synced, "synced_at": cache["last_sync"]}


def read_block(db, block: str, *, refresh: bool = False) -> dict[str, Any]:
    """Serve one block from cache; `refresh=True` fetches inline (no job)."""
    if block not in BLOCKS:
        raise AppError(f"Unknown block {block!r}", error_code="INVALID_PARAMS", http_status=400)
    if refresh:
        sync_account(lambda _m, _p=None: None, {"blocks": [block]})
    cache = load_cache(db)
    entry = cache.get(block)
    if not isinstance(entry, dict) or "data" not in entry:
        raise AppError(
            f"No cached {block} yet — POST /api/v1/account/sync first",
            error_code="PRECONDITION_FAILED",
            http_status=412,
            details={"block": block},
        )
    data = entry.get("data")
    return {
        "items": data if isinstance(data, list) else [],
        "block": block,
        "synced_at": entry.get("synced_at"),
        "source": "broker-cache",
    }


def read_funds(db, *, refresh: bool = False) -> dict[str, Any]:
    if refresh:
        sync_account(lambda _m, _p=None: None, {"blocks": ["funds"]})
    cache = load_cache(db)
    entry = cache.get("funds")
    if not isinstance(entry, dict) or "data" not in entry:
        raise AppError(
            "No cached funds yet — POST /api/v1/account/sync first",
            error_code="PRECONDITION_FAILED",
            http_status=412,
        )
    return {
        "funds": entry.get("data") if isinstance(entry.get("data"), dict) else {},
        "synced_at": entry.get("synced_at"),
        "source": "broker-cache",
    }


# ---- reconciliation --------------------------------------------------------


def _local_positions(db) -> dict[tuple[str, str], int]:
    with db.connection() as conn:
        rows = conn.execute(
            "SELECT symbol, COALESCE(security_id, '') AS sid, qty FROM positions WHERE qty <> 0"
        ).fetchall()
    return {(str(r["symbol"]).upper(), str(r["sid"])): int(r["qty"]) for r in rows}


def _broker_positions(items: list[dict[str, Any]]) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    for p in items:
        sym = str(p.get("tradingSymbol") or p.get("symbol") or "").upper()
        sid = str(p.get("securityId") or p.get("security_id") or "")
        try:
            qty = int(float(p.get("netQty") or p.get("qty") or 0))
        except (TypeError, ValueError):
            qty = 0
        if sym and qty:
            out[(sym, sid)] = out.get((sym, sid), 0) + qty
    return out


def reconcile_positions(db, broker_items: list[dict[str, Any]]) -> dict[str, Any]:
    local = _local_positions(db)
    broker = _broker_positions(broker_items)
    if not local and not broker:
        status = "match"
    elif not local:
        status = "no_local"  # broker has positions but nothing deployed locally
    elif local == broker:
        status = "match"
    else:
        status = "mismatch"
    diffs = []
    for key in sorted(set(local) | set(broker)):
        lq, bq = local.get(key, 0), broker.get(key, 0)
        if lq != bq:
            diffs.append({"symbol": key[0], "security_id": key[1], "local_qty": lq, "broker_qty": bq, "delta": bq - lq})
    return {
        "status": status,
        "diffs": diffs,
        "local_count": len(local),
        "broker_count": len(broker),
        "checked_at": _now(),
    }
