"""QS-RISK-06 stress replay for the §6.2 gate (check 9).

Three kinds of scenario, each judged against the sleeve stop (drawdown from the running equity peak, measured from the
scenario day to ``AFTER_BARS`` bars later):

- **named** — market days every NSE strategy must survive (``NAMED_DAYS``), read off the selected parameters'
  full-window run. Only days inside the research window can be replayed; with none the check is not testable.
- **gap** — the largest gap opens found in the data itself (cross-sectional median open vs previous close).
- **shock** — a ±5 % / ±10 % overnight gap injected into every series at the open of the day the selected run held
  the most open trades, then the selected parameters are run again. Linear series (equities, futures, indices) are
  shifted; option series are repriced with Black-Scholes off the shocked spot at each bar's own implied vol, so a
  short option loses what it would really lose.

The verdict: any breach fails; no breach passes when at least one named day was replayed; otherwise not testable.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from ..backtest.options_model import IV_HI, IV_LO
from ..data.fno_reference import parse_contract_symbol

NAMED_DAYS: tuple[tuple[str, date], ...] = (
    ("Global financial crisis sell-off", date(2008, 10, 24)),
    ("2009 election result (upper circuit)", date(2009, 5, 18)),
    ("China devaluation sell-off", date(2015, 8, 24)),
    ("Brexit referendum result", date(2016, 6, 24)),
    ("Demonetisation open", date(2016, 11, 9)),
    ("Union Budget 2020", date(2020, 2, 1)),
    ("Covid crash", date(2020, 3, 12)),
    ("Covid crash (worst day)", date(2020, 3, 23)),
    ("Union Budget 2021", date(2021, 2, 1)),
    ("Lok Sabha result day 2024", date(2024, 6, 4)),
    ("Union Budget 2024", date(2024, 7, 23)),
)
SHOCKS: tuple[float, ...] = (-0.10, -0.05, 0.05, 0.10)
AFTER_BARS = 10
GAP_COUNT = 3
RATE = 0.065
_PRICE_COLS = ("open", "high", "low", "close")

ShockRun = Callable[[dict[str, Any], tuple[pd.Timestamp, float]], Any]  # (params, (at, pct)) -> RunOutcome


@dataclass
class StressInputs:
    shock_run: ShockRun
    gaps: list[tuple[date, float]]
    sleeve_stop_pct: float


@dataclass
class Scenario:
    kind: str  # named | gap | shock
    label: str
    when: date
    day_return_pct: float
    max_dd_pct: float
    breach: bool


@dataclass
class StressReport:
    scenarios: list[Scenario]
    sleeve_stop_pct: float
    passed: bool | None
    note: str = ""
    worst_dd_pct: float = 0.0
    missing: list[str] = field(default_factory=list)

    def to_markdown(self) -> str:
        out = ["## Stress replay (QS-RISK-06)", "",
               (f"Sleeve stop {self.sleeve_stop_pct:.1f} % (drawdown from the equity peak, scenario day + {AFTER_BARS} "
                f"bars). {self.note}"), "", "| kind | scenario | day | day return % | max DD % | result |",
               "|---|---|---|---|---|---|"]
        for s in self.scenarios:
            out.append(f"| {s.kind} | {s.label} | {s.when} | {s.day_return_pct:.2f} | {s.max_dd_pct:.2f} | "
                       f"{'**BREACH**' if s.breach else 'ok'} |")
        if self.missing:
            out += ["", "Named days outside the research window (not replayed): " + ", ".join(self.missing)]
        return "\n".join(out) + "\n"


# ---- scenarios -------------------------------------------------------------------------------------------------------


def _measure(outcome, day: date, capital: float, stop: float) -> tuple[float, float, bool] | None:
    eq = outcome.equity.astype(float)
    if eq.empty:
        return None
    dates = np.array([ts.date() for ts in eq.index])
    hit = np.nonzero(dates >= day)[0]
    if not len(hit) or dates[hit[0]] != day:
        return None
    i = int(hit[0])
    full = pd.concat([pd.Series([capital]), eq.reset_index(drop=True)], ignore_index=True)  # peak includes capital
    peak = full.cummax()
    dd = ((peak - full) / peak).iloc[i + 1: i + 2 + AFTER_BARS]
    prev = float(full.iloc[i])
    day_ret = (float(full.iloc[i + 1]) / prev - 1.0) * 100 if prev else 0.0
    max_dd = float(dd.max()) * 100 if len(dd) else 0.0
    return day_ret, max_dd, max_dd > stop + 1e-9


def _busiest_day(trades: pd.DataFrame, timeline: pd.DatetimeIndex) -> pd.Timestamp:
    if trades is None or trades.empty:
        return timeline[len(timeline) // 2]
    ti = timeline.asi8
    tz = timeline.tz
    entry = pd.DatetimeIndex(pd.to_datetime(trades["entry_ts"]))
    exit_ = pd.DatetimeIndex(pd.to_datetime(trades["exit_ts"]))
    if tz is not None:
        entry, exit_ = entry.tz_convert(tz), exit_.tz_convert(tz)
    open_count = np.zeros(len(ti) + 1, dtype=int)
    np.add.at(open_count, np.searchsorted(ti, entry.asi8), 1)
    np.add.at(open_count, np.searchsorted(ti, exit_.asi8), -1)
    held = np.cumsum(open_count)[: len(ti)]
    return timeline[int(np.argmax(held))]


def stress_replay(shock_run: ShockRun, selected: dict[str, Any], sel_out, timeline: pd.DatetimeIndex, *,
                  capital: float, sleeve_stop_pct: float, gaps: list[tuple[date, float]]) -> StressReport:
    timeline = pd.DatetimeIndex(timeline)
    scenarios: list[Scenario] = []
    missing: list[str] = []
    for label, day in NAMED_DAYS:
        m = _measure(sel_out, day, capital, sleeve_stop_pct)
        if m is None:
            missing.append(f"{label} ({day})")
            continue
        scenarios.append(Scenario("named", label, day, *m))
    for day, gap in gaps:
        m = _measure(sel_out, day, capital, sleeve_stop_pct)
        if m is not None:
            scenarios.append(Scenario("gap", f"gap open {gap * 100:+.1f} %", day, *m))
    at = _busiest_day(sel_out.trades, timeline)
    for pct in SHOCKS:
        m = _measure(shock_run(selected, (at, pct)), at.date(), capital, sleeve_stop_pct)
        if m is not None:
            scenarios.append(Scenario("shock", f"gap {'−' if pct < 0 else '+'}{abs(pct) * 100:g} %", at.date(), *m))
    named = [s for s in scenarios if s.kind == "named"]
    worst = max((s.max_dd_pct for s in scenarios), default=0.0)
    if any(s.breach for s in scenarios):
        passed, note = False, "A scenario breached the sleeve stop."
    elif not named:
        passed, note = None, "No named stress day falls inside the research window: not testable."
    else:
        passed, note = True, f"{len(named)} named day(s) replayed; no breach."
    return StressReport(scenarios, sleeve_stop_pct, passed, note, worst, missing)


# ---- data ------------------------------------------------------------------------------------------------------------


def largest_gaps(data: dict[str, pd.DataFrame], n: int = GAP_COUNT) -> list[tuple[date, float]]:
    """The ``n`` days with the largest |cross-sectional median gap open| (open vs previous close)."""
    per: list[pd.Series] = []
    for df in data.values():
        if df.empty or not {"open", "close"} <= set(df.columns):
            continue
        day_open = df["open"].groupby(df.index.date).first()
        day_close = df["close"].groupby(df.index.date).last()
        per.append((day_open / day_close.shift(1) - 1.0).dropna())
    if not per:
        return []
    med = pd.concat(per, axis=1).median(axis=1, skipna=True).dropna()
    top = med.reindex(med.abs().sort_values(ascending=False).index)[:n]
    return [(d, float(g)) for d, g in top.items()]


def _ncdf(x: np.ndarray) -> np.ndarray:
    return 0.5 * (1.0 + np.vectorize(math.erf)(x / math.sqrt(2.0)))


def _bs(spot, strike, t, sigma, is_call):
    t = np.maximum(t, 1e-9)
    sq = sigma * np.sqrt(t)
    d1 = (np.log(spot / strike) + (RATE + 0.5 * sigma * sigma) * t) / sq
    d2 = d1 - sq
    disc = np.exp(-RATE * t)
    call = spot * _ncdf(d1) - strike * disc * _ncdf(d2)
    put = strike * disc * _ncdf(-d2) - spot * _ncdf(-d1)
    return np.maximum(np.where(is_call, call, put), 0.0)


def _reprice(price: np.ndarray, spot: np.ndarray, new_spot: np.ndarray, strike: float, t: np.ndarray,
             is_call: bool) -> np.ndarray:
    """Each bar's implied vol from (price, spot), then the price at the shocked spot. A bar whose vol cannot be
    solved (at/below intrinsic, at expiry) moves by its intrinsic change instead."""
    lo, hi = np.full(price.shape, IV_LO), np.full(price.shape, IV_HI)
    solvable = (t > 0) & (price > _bs(spot, strike, t, lo, is_call)) & (price < _bs(spot, strike, t, hi, is_call))
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        below = _bs(spot, strike, t, mid, is_call) < price
        lo, hi = np.where(below, mid, lo), np.where(below, hi, mid)
    iv = 0.5 * (lo + hi)
    intrinsic = (lambda s: np.maximum(s - strike, 0.0)) if is_call else (lambda s: np.maximum(strike - s, 0.0))
    fallback = np.maximum(price + intrinsic(new_spot) - intrinsic(spot), intrinsic(new_spot))
    return np.where(solvable, _bs(new_spot, strike, t, iv, is_call), fallback)


def shock_data(data: dict[str, pd.DataFrame], at: pd.Timestamp, pct: float) -> dict[str, pd.DataFrame]:
    """Every series from the first bar at/after ``at`` on, as if the market gapped by ``pct`` and stayed there."""
    out: dict[str, pd.DataFrame] = {}
    for sym, df in data.items():
        mask = df.index >= at
        if not mask.any():
            out[sym] = df
            continue
        new = df.copy()
        contract = parse_contract_symbol(sym)
        if contract and contract["kind"] == "OPT" and "spot" in new.columns:
            expiry = pd.Timestamp(contract["expiry"])
            days = np.array([(expiry.date() - ts.date()).days for ts in new.index[mask]], dtype=float)
            t = np.maximum(days, 0.0) / 365.0
            spot = new.loc[mask, "spot"].to_numpy(float)
            new_spot = spot * (1.0 + pct)
            for col in _PRICE_COLS:
                if col in new.columns:
                    new.loc[mask, col] = _reprice(new.loc[mask, col].to_numpy(float), spot, new_spot,
                                                  float(contract["strike"]), t, contract["option_type"] == "CE")
            new.loc[mask, "spot"] = new_spot
        else:
            cols = [c for c in (*_PRICE_COLS, "spot") if c in new.columns]
            new.loc[mask, cols] = new.loc[mask, cols].to_numpy(float) * (1.0 + pct)
        out[sym] = new
    return out
