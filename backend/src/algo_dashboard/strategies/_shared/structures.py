"""Multi-leg option structures for the option-selling strategies (L06, L07): leg-group intents, max loss per lot at
expiry (`execution/payoff.py`, the same math as the QS-RISK-05 gate), the cost to close, and strike lookups.

A structure is a list of `Leg(symbol, sign)` with sign -1 for a short leg and +1 for a long (wing) leg; quantities are
lots x lot size and the same for every leg.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise
from typing import Any

from ...data.fno_reference import parse_contract_symbol
from ...execution.payoff import summary
from ...types import OrderIntent, ProductType, Side


@dataclass(frozen=True)
class Leg:
    symbol: str
    sign: int  # -1 short, +1 long


def strike_step(book: Any, underlying: str, expiry: date) -> float | None:
    strikes = sorted({c.strike for c in book.chain(underlying, expiry)})
    diffs = sorted({round(b - a, 6) for a, b in pairwise(strikes) if b > a})
    return diffs[0] if diffs else None


def symbol_at(book: Any, underlying: str, expiry: date, option_type: str, strike: float) -> str | None:
    return next((c.symbol for c in book.chain(underlying, expiry, option_type) if abs(c.strike - strike) < 1e-6), None)


def last_price(ctx: Any, symbol: str) -> float | None:
    frame = ctx.history.get(symbol)
    if frame is None or not len(frame):
        return None
    return float(frame["close"].iloc[-1])


def max_loss_per_lot(ctx: Any, legs: list[Leg]) -> float | None:
    """Worst loss at expiry of one lot of the structure at the latest prices (None = unbounded or a price is missing)."""
    rows = []
    lot = 1
    for leg in legs:
        info = parse_contract_symbol(leg.symbol)
        px = last_price(ctx, leg.symbol)
        if info is None or px is None:
            return None
        lot = max(int(ctx.instrument(leg.symbol).lot_size or 1), 1)
        rows.append({"qty": leg.sign * lot, "price": px, "strike": float(info["strike"]), "option_type": info["option_type"]})
    _, loss, _ = summary(rows)
    return loss


def credit_per_unit(prices: dict[str, float], legs: list[Leg]) -> float:
    """Premium received (> 0) for a credit structure: shorts sold minus wings bought."""
    return sum(-leg.sign * prices[leg.symbol] for leg in legs)


def lots_for(budget: float, loss_per_lot: float | None) -> int:
    if loss_per_lot is None or loss_per_lot <= 0:
        return 0
    return max(math.floor(budget / loss_per_lot), 0)


def open_intents(legs: list[Leg], qty: int, group: str, product: ProductType, tag: str, reason: str) -> list[OrderIntent]:
    return [OrderIntent(leg.symbol, Side.SELL if leg.sign < 0 else Side.BUY, qty, product=product, tag=tag, reason=reason,
                        meta={"leg_group": group}) for leg in legs]


def close_intents(ctx: Any, legs: list[Leg], group: str, product: ProductType, tag: str, reason: str) -> list[OrderIntent]:
    """Orders that flatten every still-open leg as one group (the engine sends buy-backs first)."""
    out = []
    for leg in legs:
        pos = ctx.position(leg.symbol)
        if pos.is_open and not ctx.has_pending(leg.symbol):
            out.append(OrderIntent(leg.symbol, Side.BUY if pos.quantity < 0 else Side.SELL, abs(pos.quantity), product=product,
                                   tag=tag, reason=reason, meta={"leg_group": group}))
    return out


def is_last_expiry_of_month(expiry: date) -> bool:
    """True for a monthly-expiry date: the same weekday a week later is in the next month."""
    return (expiry + timedelta(days=7)).month != expiry.month
