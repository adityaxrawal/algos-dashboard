"""Shared position, margin, cash, and equity accounting helpers.

Used uniformly by BacktestEngine, PaperBroker, and PortfolioState so backtest,
paper, and live portfolio state obey identical cash/margin/weighted-average rules.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FillAccounting:
    """Result of applying a fill to an existing signed position."""

    cash_delta: float
    new_qty: int
    new_avg_price: float
    closed_qty: int
    gross_pnl: float
    opened_or_scaled: bool
    reversed_side: bool


def apply_fill_accounting(
    prev_qty: int,
    prev_avg: float,
    fill_qty: int,
    side_sign: int,
    price: float,
    total_cost: float,
    margin_rate: float,
) -> FillAccounting:
    """Compute cash change, new signed quantity, weighted average entry, and gross PnL."""
    signed = fill_qty * side_sign
    new_qty = prev_qty + signed

    if prev_qty == 0 or prev_qty * signed > 0:
        cash_delta = -(price * fill_qty * margin_rate + total_cost)
        if prev_qty == 0:
            new_avg = price
        else:
            new_avg = (prev_avg * abs(prev_qty) + price * fill_qty) / (abs(prev_qty) + fill_qty)
        return FillAccounting(
            cash_delta=cash_delta,
            new_qty=new_qty,
            new_avg_price=new_avg,
            closed_qty=0,
            gross_pnl=0.0,
            opened_or_scaled=True,
            reversed_side=False,
        )

    closed = min(abs(prev_qty), fill_qty)
    direction = 1 if prev_qty > 0 else -1
    gross = (price - prev_avg) * closed * direction
    released_margin = closed * prev_avg * margin_rate
    reverses = new_qty * prev_qty < 0
    leftover = abs(new_qty) if reverses else 0

    cash_delta = released_margin + gross - total_cost
    if reverses:
        cash_delta -= price * leftover * margin_rate
        new_avg = price
    elif new_qty == 0:
        new_avg = 0.0
    else:
        new_avg = prev_avg

    return FillAccounting(
        cash_delta=cash_delta,
        new_qty=new_qty,
        new_avg_price=new_avg,
        closed_qty=closed,
        gross_pnl=gross,
        opened_or_scaled=False,
        reversed_side=reverses,
    )


def mark_to_market_equity(
    cash: float,
    positions: dict,
    prices: dict[str, float],
    margin_rates: dict[str, float],
) -> float:
    """Compute total equity = cash + tied margin + unrealized PnL across open positions."""
    value = cash
    for sym, pos in positions.items():
        qty = getattr(pos, "quantity", 0)
        if not qty or sym not in prices:
            continue
        avg = float(getattr(pos, "avg_price", 0.0))
        rate = margin_rates.get(sym, 1.0)
        value += abs(qty) * avg * rate + (prices[sym] - avg) * qty
    return value
