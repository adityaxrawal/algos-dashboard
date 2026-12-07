"""Expiry payoff of a group of F&O legs: max profit, max loss (``None`` = unbounded) and breakevens.

Pure math, shared by the risk gate (QS-RISK-05: a leg group's max loss is checked before any leg is sent) and the
STRUCTURES view. A leg is ``{"qty": signed units (+ long / − short), "price": premium or entry price, "strike":
float | None, "option_type": "CE" | "PE" | None}``; a leg without a strike is linear (a future).
"""

from __future__ import annotations

from typing import Any

_EPS = 1e-6


def payoff_at(legs: list[dict[str, Any]], spot: float) -> float:
    total = 0.0
    for leg in legs:
        qty, price, strike, opt = int(leg["qty"]), float(leg["price"]), leg.get("strike"), leg.get("option_type")
        if strike is None or not opt:
            total += qty * (spot - price)
        elif opt == "CE":
            total += qty * (max(spot - float(strike), 0.0) - price)
        else:
            total += qty * (max(float(strike) - spot, 0.0) - price)
    return total


def summary(legs: list[dict[str, Any]]) -> tuple[float | None, float | None, list[float]]:
    """(max_profit, max_loss, breakevens) at expiry. Payoff is piecewise linear with kinks at the strikes, so it is
    evaluated at 0, every strike and a point beyond the highest one, plus the slope past it to detect unbounded sides.
    Max loss is a positive number (0.0 when the group cannot lose); ``None`` when unbounded."""
    strikes = sorted({float(leg["strike"]) for leg in legs if leg.get("strike") is not None})
    if not legs:
        return None, None, []
    ref = strikes[-1] if strikes else max(float(leg["price"]) for leg in legs) or 1.0
    hi = ref * 2.0 + 100.0
    pts = [0.0, *strikes, hi]
    vals = [payoff_at(legs, s) for s in pts]
    right_slope = payoff_at(legs, hi + 100.0) - vals[-1]
    max_profit = max(vals) if right_slope <= _EPS else None
    max_loss = max(0.0, -min(vals)) if right_slope >= -_EPS else None

    breakevens: list[float] = []
    for i in range(len(pts) - 1):
        y1, y2 = vals[i], vals[i + 1]
        if y1 == 0.0 and pts[i] > 0:
            breakevens.append(round(pts[i], 2))
        elif (y1 < 0 < y2) or (y1 > 0 > y2):
            t = -y1 / (y2 - y1)
            breakevens.append(round(pts[i] + t * (pts[i + 1] - pts[i]), 2))
    return max_profit, max_loss, breakevens
