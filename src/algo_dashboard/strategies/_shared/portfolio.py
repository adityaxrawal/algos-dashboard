"""Equity-sleeve portfolio construction (QS-STR-01..04): pure functions, no context, no state.

- :func:`combine` — fixed equal-weight blend of signal scores, capped (QS-STR-01).
- :func:`select_with_buffer` — top *n* with a rank buffer for holdings: the cost-hurdle gate (QS-STR-02/04).
- :func:`capped_weights` / :func:`target_values` — inverse-volatility weights with name and industry caps and a
  minimum position (QS-STR-03).
- :func:`apply_band` — no-trade band for existing holdings (QS-STR-04).
- :func:`is_rebalance_day` — last trading day of the week or month (QS-STR-04).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date

import numpy as np
import pandas as pd

EPS = 1e-12
FREQUENCIES = ("monthly", "weekly")


def combine(scores: Mapping[str, pd.Series], cap: float = 1.0) -> pd.Series:
    """Equal-weight mean of the signals' scores per name; a name missing any signal has no view. Clipped to ±cap."""
    if not scores:
        return pd.Series(dtype=float)
    frame = pd.concat(scores, axis=1).dropna(how="any")
    return frame.mean(axis=1).clip(-cap, cap)


def _ranked(forecast: pd.Series) -> list[str]:
    f = forecast.dropna()
    return sorted(f.index, key=lambda s: (-float(f[s]), str(s)))  # ties by name: deterministic


def select_with_buffer(forecast: pd.Series, held: set[str], n: int, buffer: float) -> list[str]:
    """Names to hold: holdings ranked within ``ceil(buffer × n)`` stay; free slots are filled from the top.
    Returned in rank order."""
    order = _ranked(forecast)
    rank = {s: i + 1 for i, s in enumerate(order)}
    limit = math.ceil(buffer * n - 1e-9)
    keep = sorted((s for s in held if rank.get(s, limit + 1) <= limit), key=rank.__getitem__)[:n]
    fill = [s for s in order if s not in keep][: n - len(keep)]
    return sorted(keep + fill, key=rank.__getitem__)


def capped_weights(vols: pd.Series, name_cap: float, industries: Mapping[str, str] | None = None,
                   industry_cap: float = 1.0) -> pd.Series:
    """Weights ∝ 1 / volatility, at most ``name_cap`` per name and ``industry_cap`` per industry (water-filling:
    a capped name or industry is fixed and its excess goes to the rest). Names without an industry are each their own.
    When the caps cannot hold 100 %, the remainder is left in cash; weights never exceed a cap."""
    v = vols[np.isfinite(vols.astype(float)) & (vols > 0)].astype(float)
    raw = 1.0 / v.sort_index()
    industries = industries or {}
    group = pd.Series({s: industries.get(s) or f"_own:{s}" for s in raw.index}, dtype=object)
    w = pd.Series(0.0, index=raw.index)
    room = {g: industry_cap for g in group.unique()}
    free = list(raw.index)
    while free:
        budget = 1.0 - float(w.sum())
        if budget <= EPS:
            break
        alloc = raw[free] / raw[free].sum() * budget
        over_name = [s for s in free if alloc[s] > name_cap + EPS]
        if over_name:
            for s in over_name:
                w[s] = min(name_cap, max(room[group[s]], 0.0))
                room[group[s]] -= w[s]
            free = [s for s in free if s not in over_name]
            continue
        by_group = alloc.groupby(group[free]).sum()
        over_group = [g for g, total in by_group.items() if total > room[g] + EPS]
        if over_group:
            for g in over_group:
                names = [s for s in free if group[s] == g]
                w[names] = raw[names] / raw[names].sum() * max(room[g], 0.0)
                room[g] = 0.0
            free = [s for s in free if group[s] not in over_group]
            continue
        w[free] = alloc
        break
    return w


def target_values(vols: pd.Series, capital: float, name_cap: float, min_position: float,
                  industries: Mapping[str, str] | None = None, industry_cap: float = 1.0) -> dict[str, float]:
    """Rupee targets: capped inverse-volatility weights × capital; the smallest name below ``min_position`` is dropped
    and the rest re-weighted, until every target clears the minimum."""
    names = list(vols.index)
    while names:
        values = capped_weights(vols[names], name_cap, industries, industry_cap) * capital
        small = values[values < min_position - EPS]
        if small.empty:
            return {s: float(x) for s, x in values.items() if x > 0}
        drop = min(small.index, key=lambda s: (float(small[s]), str(s)))
        names.remove(drop)
    return {}


def apply_band(targets: Mapping[str, float], current: Mapping[str, float], band: float) -> dict[str, float]:
    """Final rupee targets: a holding within ``band`` (fraction of its target) keeps its current value; new names
    and larger drifts go to target; holdings not in ``targets`` go to 0."""
    out: dict[str, float] = {}
    for s, t in targets.items():
        cur = float(current.get(s, 0.0))
        out[s] = cur if cur > 0 and t > 0 and abs(cur - t) / t <= band else t
    for s, cur in current.items():
        if s not in targets and cur:
            out[s] = 0.0
    return out


def is_rebalance_day(today: date, next_trading_day: date, frequency: str) -> bool:
    """True on the last trading day of the period (signal at today's close, orders fill at the next open)."""
    if frequency == "monthly":
        return (next_trading_day.year, next_trading_day.month) != (today.year, today.month)
    if frequency == "weekly":
        return next_trading_day.isocalendar()[:2] != today.isocalendar()[:2]
    raise ValueError(f"frequency must be one of {FREQUENCIES}")
