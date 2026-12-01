"""FNO-* endpoints: editable lot-size history and expiry rules (docs/api/reference.md)."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Query

from ..data.fno_reference import FnoReference
from ..errors import AppError
from .common import db
from .schemas import ExpiryRuleBody, LotSizeBody

router = APIRouter(prefix="/api/v1")


@router.get("/fno/lot-sizes")
def list_lot_sizes(symbol: str | None = None) -> dict[str, Any]:
    """FNO-01 — lot-size history (`verified` marks entries you have checked against an NSE circular)."""
    return {"items": FnoReference(db()).lot_sizes(symbol)}


@router.put("/fno/lot-sizes")
def put_lot_size(body: LotSizeBody) -> dict[str, Any]:
    """FNO-02 — create/replace one entry (key: symbol + effective_from)."""
    return FnoReference(db()).set_lot_size(body.symbol, body.effective_from, body.lot_size, body.verified, body.note)


@router.delete("/fno/lot-sizes", status_code=204)
def delete_lot_size(symbol: str, effective_from: str) -> None:
    """FNO-03 — delete one entry."""
    FnoReference(db()).delete_lot_size(symbol, effective_from)


@router.get("/fno/expiry-rules")
def list_expiry_rules(underlying: str | None = None) -> dict[str, Any]:
    """FNO-04 — weekday rules by underlying and kind (`*` = stock default)."""
    return {"items": FnoReference(db()).expiry_rules(underlying)}


@router.put("/fno/expiry-rules")
def put_expiry_rule(body: ExpiryRuleBody) -> dict[str, Any]:
    """FNO-05 — create/replace one rule (key: underlying + kind + effective_from)."""
    return FnoReference(db()).set_expiry_rule(body.underlying, body.kind, body.effective_from, body.weekday, body.verified)


@router.delete("/fno/expiry-rules", status_code=204)
def delete_expiry_rule(underlying: str, kind: str, effective_from: str) -> None:
    """FNO-06 — delete one rule."""
    FnoReference(db()).delete_expiry_rule(underlying, kind, effective_from)


@router.get("/fno/expiries")
def list_expiries(underlying: str, kind: str = Query("weekly"), start: str = Query(...), end: str = Query(...)) -> dict[str, Any]:
    """FNO-07 — the expiry dates the rules generate for a range (check them against the NSE calendar)."""
    try:
        a, b = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError as exc:
        raise AppError("start/end must be YYYY-MM-DD", error_code="INVALID_PARAMS", http_status=400) from exc
    if kind not in ("weekly", "monthly") or b < a or (b - a).days > 800:
        raise AppError("kind weekly|monthly and a range of at most 800 days", error_code="INVALID_PARAMS", http_status=400)
    return {"underlying": underlying.upper(), "kind": kind, "items": [d.isoformat() for d in FnoReference(db()).expiries(underlying.upper(), kind, a, b)]}
