"""Unified order views and operator actions (ORD-01..04)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from ..db.money import from_db
from ..errors import AppError

_IST = ZoneInfo("Asia/Kolkata")


def _ist_day(value: str, field: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise AppError(f"{field} must be an IST calendar date YYYY-MM-DD, got {value!r}", error_code="INVALID_PARAMS",
                       http_status=400, details={"field": field}) from None


def _ist_bounds(date_from: str | None, date_to: str | None) -> tuple[str | None, str | None]:
    """[from 00:00 IST, (to + 1 day) 00:00 IST) as UTC strings in the journal's `…HH:MM:SS.mmmZ` form, so plain string
    comparison is exact (with a bare `…SSZ` bound, '.' < 'Z' put the first second after IST midnight on the wrong day)."""
    def utc(d: date) -> str:
        return datetime.combine(d, datetime.min.time(), tzinfo=_IST).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    lo = utc(_ist_day(date_from, "from")) if date_from else None
    hi = utc(_ist_day(date_to, "to") + timedelta(days=1)) if date_to else None
    return lo, hi


TERMINAL = {"filled", "rejected", "cancelled", "expired"}
_SELECT = (
    "SELECT o.*, d.mode AS mode, d.strategy_id AS strategy_id FROM orders o "
    "LEFT JOIN deployments d ON d.deployment_id = o.run_id"
)


def split_fill_costs(price: Any, side: str, costs_json: str | None) -> tuple[dict[str, str], dict[str, str | None]]:
    """Charges (without the private `_ref_price` marker) and the slippage vs the price at send time. `price` is the
    stored decimal string (M32.8) or a number."""
    raw = json.loads(costs_json or "{}")
    ref_raw = raw.pop("_ref_price", None)
    costs = {k: f"{v:.4f}" for k, v in raw.items() if not k.startswith("_")}  # `_` keys are markers (M31.4 `_touch`)
    if not ref_raw:
        return costs, {"ref_price": None, "slippage": None, "slippage_bps": None}
    px, ref = from_db(price), Decimal(str(ref_raw))
    adverse = (px - ref) if side.upper() == "BUY" else (ref - px)  # positive = worse than the reference
    return costs, {"ref_price": f"{ref:.4f}", "slippage": f"{adverse:.4f}", "slippage_bps": f"{adverse / ref * 10000:.2f}"}


def _order(r) -> dict[str, Any]:
    return {
        "order_id": r["order_uid"], "deployment_id": r["run_id"], "mode": r["mode"], "strategy_id": r["strategy_id"],
        "broker_order_id": r["broker_order_id"], "symbol": r["symbol"], "side": r["side"], "order_type": r["order_type"],
        "product": r["product"], "qty": r["qty"], "filled_qty": r["filled_qty"], "state": r["state"],
        "reject_reason": r["reject_reason"], "created_at": r["created_at"], "updated_at": r["updated_at"],
    }


@dataclass(frozen=True)
class OrderFilter:
    """The blotter's filters (ORD-01); empty values do not filter. Dates are IST days, YYYY-MM-DD."""

    mode: str | None = None
    status: str | None = None
    symbol: str | None = None
    deployment_id: str | None = None
    side: str | None = None
    reason: str | None = None
    date_from: str | None = None
    date_to: str | None = None


def _check_range(date_from: str | None, date_to: str | None) -> None:
    if not (date_from and date_to):
        return
    try:
        span = (date.fromisoformat(date_to) - date.fromisoformat(date_from)).days
    except ValueError as exc:
        raise AppError("from/to must be YYYY-MM-DD", error_code="INVALID_PARAMS", http_status=400) from exc
    if span > 366 or span < 0:
        raise AppError("date range must be 0-366 days", error_code="INVALID_PARAMS", http_status=400)


def _filter_where(f: OrderFilter) -> tuple[list[str], list[Any]]:
    where, args = [], []
    for col, val in (("d.mode", f.mode), ("o.state", f.status), ("o.symbol", f.symbol), ("o.run_id", f.deployment_id),
                     ("o.side", f.side)):
        if val:
            where.append(f"{col} = ?")
            args.append(val.upper() if col in ("o.side",) else val)
    if f.reason:
        where.append("o.reject_reason LIKE ?")
        args.append(f"%{f.reason}%")
    lo_utc, hi_utc = _ist_bounds(f.date_from, f.date_to)
    if lo_utc:
        where.append("o.created_at >= ?")
        args.append(lo_utc)
    if hi_utc:
        where.append("o.created_at < ?")
        args.append(hi_utc)
    return where, args


def list_orders(db, *, filters: OrderFilter | None = None, limit: int = 50,
                after: tuple[str, str] | None = None) -> tuple[list[dict[str, Any]], bool]:
    f = filters or OrderFilter()
    _check_range(f.date_from, f.date_to)
    where, args = _filter_where(f)
    if after:
        where.append("(o.created_at < ? OR (o.created_at = ? AND o.order_uid < ?))")
        args += [after[0], after[0], after[1]]
    sql = _SELECT + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY o.created_at DESC, o.order_uid DESC LIMIT ?"
    with db.connection() as conn:
        rows = conn.execute(sql, [*args, limit + 1]).fetchall()
    return [_order(r) for r in rows[:limit]], len(rows) > limit


def count_orders(db, *, mode=None, status=None, deployment_id=None, date_from=None, date_to=None) -> dict[str, int]:
    """Exact order counts for a window: `count` (all matching) and `rejected` (of those). The page endpoint caps at
    200 rows, so gauges and KPIs must not be derived from it."""
    where, args = [], []
    for col, val in (("d.mode", mode), ("o.state", status), ("o.run_id", deployment_id)):
        if val:
            where.append(f"{col} = ?")
            args.append(val)
    lo_utc, hi_utc = _ist_bounds(date_from, date_to)
    if lo_utc:
        where.append("o.created_at >= ?")
        args.append(lo_utc)
    if hi_utc:
        where.append("o.created_at < ?")
        args.append(hi_utc)
    sql = ("SELECT COUNT(*) AS n, COALESCE(SUM(o.state = 'rejected'), 0) AS rej FROM orders o "  # nosec B608 - placeholders / constant identifiers only
           "LEFT JOIN deployments d ON d.deployment_id = o.run_id" + (" WHERE " + " AND ".join(where) if where else ""))
    with db.connection() as conn:
        r = conn.execute(sql, args).fetchone()
    return {"count": int(r["n"]), "rejected": int(r["rej"])}


def get_order(db, order_id: str) -> dict[str, Any]:
    with db.connection() as conn:
        r = conn.execute(_SELECT + " WHERE o.order_uid = ?", (order_id,)).fetchone()
        if r is None:
            raise AppError(f"Unknown order {order_id!r}", error_code="NOT_FOUND", http_status=404)
        trans = conn.execute(
            "SELECT from_state, to_state, reason, ts_utc FROM order_transitions WHERE order_uid = ? ORDER BY id", (order_id,)
        ).fetchall()
        fills = conn.execute(
            "SELECT fill_id, qty, price, costs_json, ts_utc FROM fills WHERE order_uid = ? ORDER BY ts_utc", (order_id,)
        ).fetchall()
    out = _order(r)
    out["transitions"] = [dict(t) for t in trans]
    out["fills"] = []
    for f in fills:
        costs, slip = split_fill_costs(f["price"], out["side"], f["costs_json"])
        out["fills"].append({"fill_id": f["fill_id"], "qty": f["qty"], "price": f"{f['price']:.4f}", "ts": f["ts_utc"], "costs": costs, **slip})
    return out
