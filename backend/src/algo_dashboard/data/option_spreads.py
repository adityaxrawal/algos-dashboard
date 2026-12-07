"""M19 / QS-STR-08 — measure index-option bid-ask spreads from Dhan's option chain, to set `option_spread_ticks`.

The backtest charges half the bid-ask spread (in ticks) on every option fill; its default of 2 ticks is a guess until
measured. This samples the live chain (top bid / top ask per strike) during market hours and reports the spread in
ticks by moneyness. Moneyness is the number of strike steps from the ATM strike, signed so that OTM is positive for both
calls and puts (a 25,100 CE and a 24,900 PE are both +2 with NIFTY at 25,000 and a 50-point step).

Only two-sided quotes count (bid > 0, ask > bid); a one-sided or crossed book is counted as skipped, never as a spread.
"""

from __future__ import annotations

import itertools
import statistics
from datetime import datetime

TICK = 0.05  # NSE index-option tick size


def chain_rows(underlying: str, chain: dict, *, steps_each_side: int = 5, tick: float = TICK, at: datetime | None = None) -> tuple[list[dict], int]:
    """(spread rows within ATM ± `steps_each_side` strike steps, count of quotes skipped as one-sided or crossed)."""
    spot = chain.get("spot") or 0.0
    strikes = sorted(float(k) for k in (chain.get("strikes") or {}))
    if spot <= 0 or len(strikes) < 2:
        return [], 0
    step = min(b - a for a, b in itertools.pairwise(strikes) if b > a)
    atm = min(strikes, key=lambda k: abs(k - spot))
    rows, skipped = [], 0
    for k in strikes:
        offset = round((k - atm) / step)
        if abs(offset) > steps_each_side:
            continue
        for typ, leg in (chain["strikes"].get(k) or chain["strikes"].get(str(k)) or {}).items():
            bid, ask = leg.get("bid") or 0.0, leg.get("ask") or 0.0
            if bid <= 0 or ask <= bid:
                skipped += 1
                continue
            rows.append({
                "underlying": underlying, "at": at.isoformat() if at else None, "strike": k, "type": typ,
                "moneyness": offset if typ == "CE" else -offset, "bid": bid, "ask": ask,
                "spread_ticks": round((ask - bid) / tick), "mid": round((bid + ask) / 2, 2),
            })
    return rows, skipped


def summarise(rows: list[dict]) -> dict:
    """{underlying: {moneyness: {n, median_ticks, p75_ticks, max_ticks}}, plus an "all" bucket per underlying}."""
    out: dict[str, dict[str, dict]] = {}
    groups: dict[tuple[str, str], list[int]] = {}
    for r in rows:
        groups.setdefault((r["underlying"], str(r["moneyness"])), []).append(r["spread_ticks"])
        groups.setdefault((r["underlying"], "all"), []).append(r["spread_ticks"])
    for (u, m), vals in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1] == "all", int(kv[0][1]) if kv[0][1] != "all" else 0)):
        vals = sorted(vals)
        out.setdefault(u, {})[m] = {"n": len(vals), "median_ticks": statistics.median(vals),
                                     "p75_ticks": vals[min(len(vals) - 1, int(0.75 * len(vals)))], "max_ticks": vals[-1]}
    return out
