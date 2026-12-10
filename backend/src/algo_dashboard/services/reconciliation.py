"""Live reconciliation: broker positions/orders vs local live deployments (blocks live start on mismatch).

State lives in the `settings` KV (`live_reconciliation`): status match | mismatch | acknowledged, the diffs,
when it was checked and (for acknowledged mismatches) who accepted exactly which diff set."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from ..clock import parse_utc, utc_iso, utc_now
from .kv import kv_get, kv_put

KEY = "live_reconciliation"
STALE_AFTER_S = 300


def _parse(ts: str) -> datetime:
    return parse_utc(ts)


def _local_live_positions(db) -> dict[tuple[str, str], int]:
    with db.connection() as conn:
        rows = conn.execute(
            "SELECT p.symbol, COALESCE(p.security_id, '') AS sid, p.qty FROM positions p "
            "JOIN deployments d ON d.deployment_id = p.run_id WHERE d.mode = 'live' AND p.qty <> 0"
        ).fetchall()
    out: dict[tuple[str, str], int] = {}
    for r in rows:
        k = (str(r["symbol"]).upper(), str(r["sid"]))
        out[k] = out.get(k, 0) + int(r["qty"])
    return out


def _broker_positions(items: list[dict[str, Any]]) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    for p in items:
        sym = str(p.get("tradingSymbol") or p.get("symbol") or "").upper()
        sid = str(p.get("securityId") or "")
        try:
            qty = int(float(p.get("netQty") or 0))
        except (TypeError, ValueError):
            qty = 0
        if qty:
            out[(sym, sid)] = out.get((sym, sid), 0) + qty
    return out


def _signature(diffs: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(diffs, sort_keys=True).encode()).hexdigest()[:16]


def _position_diffs(local: dict[tuple[str, str], int], broker: dict[tuple[str, str], int]) -> list[dict[str, Any]]:
    """Quantity differences, matched by security id when a side has one (symbol naming differs between Dhan and the
    master), else by symbol; sorted by that key."""
    local_by_sid = {sid or sym: (sym, q) for (sym, sid), q in local.items()}
    broker_by_sid = {sid or sym: (sym, q) for (sym, sid), q in broker.items()}
    diffs = []
    for key in sorted(set(local_by_sid) | set(broker_by_sid)):
        lsym, lq = local_by_sid.get(key, ("", 0))
        bsym, bq = broker_by_sid.get(key, ("", 0))
        if lq != bq:
            diffs.append({"symbol": bsym or lsym, "security_id": key, "local_qty": lq, "broker_qty": bq, "delta": bq - lq})
    return diffs


def _status(diffs: list, open_orders: list, prev: dict[str, Any], sig: str) -> str:
    if not diffs and not open_orders:
        return "match"
    if prev.get("acknowledged_signature") == sig and not open_orders:
        return "acknowledged"
    return "mismatch"


def reconcile(db, broker_positions: list[dict[str, Any]], broker_open_orders: list[dict[str, Any]]) -> dict[str, Any]:
    diffs = _position_diffs(_local_live_positions(db), _broker_positions(broker_positions))
    open_orders = [o for o in broker_open_orders if str(o.get("orderStatus", "")).upper() in ("PENDING", "TRANSIT", "PART_TRADED")]
    prev, _ = kv_get(db, KEY)
    sig = _signature(diffs)
    status = _status(diffs, open_orders, prev, sig)
    state = {
        "status": status, "diffs": diffs, "signature": sig,
        "unknown_open_orders": [{"order_id": o.get("orderId"), "status": o.get("orderStatus")} for o in open_orders],
        "checked_at": utc_iso(),
        "acknowledged_signature": prev.get("acknowledged_signature") if status == "acknowledged" else None,
        "acknowledged_by": prev.get("acknowledged_by") if status == "acknowledged" else None,
    }
    kv_put(db, KEY, state, actor="reconciler")
    return state


def get_state(db) -> dict[str, Any]:
    state, _ = kv_get(db, KEY)
    if not state:
        return {"status": "pending", "diffs": [], "checked_at": None, "stale": True}
    age = (utc_now() - _parse(state["checked_at"])).total_seconds()
    return {**state, "age_s": int(age), "stale": age > STALE_AFTER_S}


def is_clear(db) -> tuple[bool, str]:
    s = get_state(db)
    if s["status"] == "pending":
        return False, "never reconciled with the broker"
    if s["stale"]:
        return False, f"last reconciliation is {s.get('age_s', 0)}s old (> {STALE_AFTER_S}s)"
    if s["status"] == "mismatch":
        return False, f"broker/local mismatch: {len(s['diffs'])} position diff(s), {len(s.get('unknown_open_orders', []))} unknown open order(s)"
    return True, "broker and local state match" + (" (mismatch acknowledged)" if s["status"] == "acknowledged" else "")


def acknowledge(db, actor: str, note: str) -> dict[str, Any]:
    state, _ = kv_get(db, KEY)
    if not state or state.get("status") != "mismatch":
        from ..errors import AppError

        raise AppError("nothing to acknowledge: reconciliation has no mismatch", error_code="CONFLICT", http_status=409)
    if state.get("unknown_open_orders"):
        from ..errors import AppError

        raise AppError("unknown open broker orders must be cancelled, not acknowledged", error_code="CONFLICT", http_status=409)
    state["acknowledged_signature"] = state["signature"]
    state["acknowledged_by"] = actor
    state["status"] = "acknowledged"
    kv_put(db, KEY, state, actor=actor)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES (?, 'reconciliation.acknowledge', 'live', ?, ?)",
            (actor, json.dumps({"diffs": state["diffs"], "note": note}), state["checked_at"]),
        )
    return get_state(db)
