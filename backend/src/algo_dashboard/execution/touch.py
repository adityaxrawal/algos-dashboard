"""M31.4 (owner 2026-12-09) — paper fills at the quote touch: Dhan's `/marketfeed/quote` depth (5 levels a side).

A BUY takes the asks and a SELL the bids, level by level, for the order's size; past the 5 levels shown, the rest is
priced at the last level (optimistic for an order bigger than the visible book — such an order should not be sent).
`None` = no usable depth: the paper broker then prices the fill with the cost model and marks it unmeasured.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def depth_price(depth: dict[str, Any], side: str, qty: int) -> float | None:
    """Average price of taking `qty` from the book side an order of `side` trades against."""
    levels = []
    for lvl in depth.get("sell" if side.upper() == "BUY" else "buy") or []:
        try:
            price, size = float(lvl.get("price") or 0), int(lvl.get("quantity") or 0)
        except (TypeError, ValueError, AttributeError):
            continue
        if price > 0 and size > 0:
            levels.append((price, size))
    if not levels or qty <= 0:
        return None
    left, spent = qty, 0.0
    for price, size in levels:
        take = min(size, left)
        spent += take * price
        left -= take
        if not left:
            break
    spent += left * levels[-1][0]
    return spent / qty


class DhanTouch:
    """`touch(instrument, side, qty)` from one Dhan quote request (the client's shared rate limiter paces it)."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def __call__(self, instrument: Any, side: str, qty: int) -> float | None:
        seg = str(getattr(instrument.segment, "value", instrument.segment))
        sid = str(instrument.security_id)
        try:
            body = self.client.quote({seg: [sid]})
            entry = ((body.get("data") or {}).get(seg) or {}).get(sid) or {}
        except Exception as exc:  # noqa: BLE001 - a failed quote falls back to the model; the fill is marked unmeasured
            logger.warning("paper touch: no quote for %s (%s); using the cost model", instrument.symbol, type(exc).__name__)
            return None
        return depth_price(entry.get("depth") or {}, side, qty)
