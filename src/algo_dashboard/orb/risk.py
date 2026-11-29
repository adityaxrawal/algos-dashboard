"""ORB risk policy — per-trade budget and daily discipline (pure functions).

Daily trade discipline (approved spec Q7-A):
- at most ONE entry per direction per day, per symbol;
- after a stop-out / completed round turn, no re-entry in the same direction
  unless price fully crossed back inside the OR and broke out again;
- a risk-rejected armed entry re-arms the direction only after a full OR
  re-cross (see `TradeState.on_entry_rejected`).

The cross-symbol budget is shared: each entry risks `risk_per_trade_pct` of
TOTAL equity; max 1 open position per symbol and max 2 across the book (with
both symbols selected). The 2-position cap is enforced here and cross-checked
by the shared RiskManager (`max_positions`).
"""

from __future__ import annotations

from dataclasses import dataclass

from .lifecycle import TradeState


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reason: str = ""  # diagnostic key when not allowed


def risk_budget_inr(equity: float, risk_per_trade_pct: float) -> float:
    return max(float(risk_per_trade_pct), 0.0) * float(equity)


def entry_allowed(
    state: TradeState,
    side: str,
    *,
    open_positions_total: int,
    max_positions_total: int = 2,
) -> RiskDecision:
    """Daily discipline + portfolio cap gate for a fresh entry."""
    if side == "long" and state.long_done:
        return RiskDecision(False, "skipped_daily_limit")
    if side == "short" and state.short_done:
        return RiskDecision(False, "skipped_daily_limit")
    if state.armed or state.side is not None:
        return RiskDecision(False, "skipped_in_flight")
    if open_positions_total >= max_positions_total:
        return RiskDecision(False, "skipped_max_positions")
    return RiskDecision(True)
