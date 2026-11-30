"""Position sizing — risk-based, lot-floored, margin-capped.

qty = floor_lots( (risk_pct x equity) / per_unit_risk_incl_buffer ), capped by
what free cash can margin at the fill price. `per_unit_risk` is the distance
from the fill price to the effective stop (initial stop widened by the
two-sided `sizing_buffer_bps`), in instrument price units — for the options
vehicle the caller supplies the premium-space per-unit risk instead.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SizingResult:
    quantity: int
    risk_inr: float          # budgeted risk for the trade
    per_unit_risk: float     # stop distance incl. buffer
    reason: str = ""         # "" | "skipped_size"


def per_unit_risk(price: float, stop: float, side: str, sizing_buffer_bps: float) -> float:
    """Stop distance widened by a two-sided fill slippage buffer."""
    buffer = 2.0 * sizing_buffer_bps / 10_000.0 * price
    distance = abs(price - stop)
    return distance + buffer


def size_position(
    *,
    equity: float,
    risk_per_trade_pct: float,
    price: float,
    per_unit_risk_inr: float,
    lot_size: int,
    cash: float | None,
    margin_rate: float,
    fixed_qty: int | None = None,
) -> SizingResult:
    """Risk-budget sizing floored to whole lots; 0 (skip) when not even one lot fits.

    `fixed_qty` pins an explicit quantity (still lot-aligned, margin-capped and
    risk-checked). The margin cap keeps 1% cash headroom so entry costs cannot
    push the fill over free cash.
    """
    lot = max(int(lot_size or 1), 1)
    risk_inr = max(risk_per_trade_pct, 0.0) * equity
    if per_unit_risk_inr <= 0:
        return SizingResult(0, risk_inr, per_unit_risk_inr, "skipped_size")

    if fixed_qty is not None and fixed_qty > 0:
        qty = int(fixed_qty)
        if risk_inr > 0 and qty * per_unit_risk_inr > risk_inr:
            return SizingResult(0, risk_inr, per_unit_risk_inr, "skipped_size")
    else:
        qty = lot if risk_inr <= 0 else int(risk_inr / per_unit_risk_inr)

    if price > 0 and cash is not None:
        margin_rate = max(float(margin_rate or 1.0), 1e-9)
        qty = min(qty, int(float(cash) * 0.99 / (price * margin_rate)))
    qty = (qty // lot) * lot
    if qty <= 0:
        return SizingResult(0, risk_inr, per_unit_risk_inr, "skipped_size")
    return SizingResult(qty, risk_inr, per_unit_risk_inr)


def scale_out_qty(qty: int, lot_size: int, fraction: float) -> int:
    """B5: size of the partial reduce — largest lot multiple <= qty x fraction.

    Returns 0 when even one lot cannot be carved out (single-lot positions
    are never split); the caller then skips the scale-out.
    """
    lot = max(int(lot_size or 1), 1)
    target = int(qty * max(min(fraction, 1.0), 0.0))
    return (target // lot) * lot
