"""Index signal -> option leg (M27.2), shared by the library's index-option strategies (L01-L05).

A strategy reads its signal from the index's bars and trades a contract picked here from `ctx.contracts` (the option chain
at `ctx.now`). Nothing here sends orders: it names the contract, or says why there is none (recorded as a skip reason).

- `pick_leg`: long call for an "up" signal, long put for "down"; `moneyness` counts strike steps in-the-money from the
  strike nearest spot (1 = one strike ITM, 0 = ATM, -1 = one strike OTM); `expiry` "near" or "next".
- `exit_on_index_level`: exit when the INDEX crosses the stop or target (levels live on the signal, not the premium).
- `near_expiry_kind`: "weekly" / "monthly" near expiry for an underlying on a day (BANKNIFTY weeklies ended Nov 2024).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from itertools import pairwise
from typing import Any

DIRECTIONS = {"up": "CE", "down": "PE"}


@dataclass(frozen=True)
class LegPick:
    symbol: str | None
    reason: str = ""
    expiry: date | None = None
    strike: float | None = None


def _skip(ctx: Any, reason: str) -> LegPick:
    rec = getattr(ctx, "record_skip", None)
    if callable(rec):
        rec(reason)
    return LegPick(None, reason)


def pick_leg(ctx: Any, underlying: str, direction: str, moneyness: int = 1, expiry: str = "near",
             skip_expiry_day: bool = False) -> LegPick:
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {sorted(DIRECTIONS)}, got {direction!r}")
    if expiry not in ("near", "next"):
        raise ValueError(f"expiry must be 'near' or 'next', got {expiry!r}")
    book = getattr(ctx, "contracts", None)
    u = underlying.upper()
    opt = DIRECTIONS[direction]
    exps = sorted({c.expiry for c in book.chain(u)}) if book is not None else []
    if not exps:
        return _skip(ctx, f"{u}: no option chain at {ctx.now}")
    if skip_expiry_day and exps[0] == book.today:
        return _skip(ctx, f"{u}: expiry day {exps[0]} - no new option entries")
    if expiry == "next" and len(exps) < 2:
        return _skip(ctx, f"{u}: no next expiry after {exps[0]} in the chain")
    exp = exps[0] if expiry == "near" else exps[1]
    spot = book.spot(u)
    chain = book.chain(u, exp, opt)
    if spot is None or not chain:
        return _skip(ctx, f"{u}: no {opt} chain or spot for {exp}")
    strikes = sorted({c.strike for c in chain})
    steps = sorted({round(b - a, 6) for a, b in pairwise(strikes) if b > a})
    step = steps[0] if steps else None
    atm = min(strikes, key=lambda k: (abs(k - spot), k))
    if moneyness and step is None:
        return _skip(ctx, f"{u}: one strike only, cannot move {moneyness} strike(s) from ATM {atm:g}")
    # ITM call = lower strike; ITM put = higher strike
    want = atm + (-moneyness if opt == "CE" else moneyness) * (step or 0)
    hit = next((c for c in chain if abs(c.strike - want) < 1e-6), None)
    if hit is None:
        return _skip(ctx, f"{u}: no {opt} {want:g} for {exp} (spot {spot:,.2f}, ATM {atm:g}, {moneyness:+d} strike(s) ITM)")
    return LegPick(hit.symbol, "", exp, hit.strike)


def exit_on_index_level(ctx: Any, index_symbol: str, direction: str, stop: float | None = None,
                        target: float | None = None) -> bool:
    """True when the index's last close is through `stop` or `target` for a position taken on an `direction` signal."""
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {sorted(DIRECTIONS)}, got {direction!r}")
    frame = ctx.history.get(index_symbol)
    if frame is None or len(frame) == 0:
        return False
    close = float(frame["close"].iloc[-1])
    if direction == "up":
        return (stop is not None and close <= stop) or (target is not None and close >= target)
    return (stop is not None and close >= stop) or (target is not None and close <= target)


def near_expiry_kind(ref: Any, underlying: str, day: date) -> str:
    """'weekly' or 'monthly': the near expiry an index has on `day` (FnoReference.near_expiry_flag)."""
    return "weekly" if ref.near_expiry_flag(underlying.upper(), day) == "WEEK" else "monthly"
