"""Market data validation and option-vehicle construction.

`validate_bars` is the pre-flight gate for every ORB run: sorted unique
timestamps, sane OHLC, non-negative volume, and a session-coverage summary.
`build_option_vehicle` derives the modelled ATM CE/PE series the options
vehicle trades (strictly labelled MODELLED via `backtest.options_model`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd

from ..backtest.options_model import build_modelled_option_bars


@dataclass
class DataReport:
    symbol: str
    ok: bool
    n_bars: int = 0
    n_sessions: int = 0
    first_ts: str = ""
    last_ts: str = ""
    issues: list[str] = field(default_factory=list)
    sessions_short: int = 0          # sessions with < 50% of the median bar count
    duplicate_ts: int = 0

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "ok": self.ok,
            "n_bars": self.n_bars,
            "n_sessions": self.n_sessions,
            "first_ts": self.first_ts,
            "last_ts": self.last_ts,
            "issues": self.issues,
            "sessions_short": self.sessions_short,
            "duplicate_ts": self.duplicate_ts,
        }


def validate_bars(frame: pd.DataFrame, symbol: str) -> DataReport:
    """Validate an OHLCV frame for ORB use; never mutates the input."""
    issues: list[str] = []
    if frame is None or frame.empty:
        return DataReport(symbol, ok=False, issues=["no bars"])
    for col in ("open", "high", "low", "close", "volume"):
        if col not in frame.columns:
            issues.append(f"missing column {col}")
    if issues:
        return DataReport(symbol, ok=False, n_bars=len(frame), issues=issues)

    dup = int(frame.index.duplicated().sum())
    if dup:
        issues.append(f"{dup} duplicate timestamps")
    if not frame.index.is_monotonic_increasing:
        issues.append("index not sorted")
    h, l, c = frame["high"], frame["low"], frame["close"]
    if bool((h < l).any()):
        issues.append("high < low on some bars")
    if bool(((c > h) | (c < l)).any()):
        issues.append("close outside [low, high] on some bars")
    if bool((frame["volume"] < 0).any()):
        issues.append("negative volume")

    sessions = frame.groupby(frame.index.normalize()).size()
    short = int((sessions < max(sessions.median() * 0.5, 1)).sum())
    return DataReport(
        symbol,
        ok=len(issues) == 0,
        n_bars=len(frame),
        n_sessions=int(len(sessions)),
        first_ts=str(frame.index[0]),
        last_ts=str(frame.index[-1]),
        issues=issues,
        sessions_short=short,
        duplicate_ts=dup,
    )


@dataclass(frozen=True)
class OptionVehicle:
    long_symbol: str      # modelled CE series
    short_symbol: str     # modelled PE series
    long_bars: pd.DataFrame
    short_bars: pd.DataFrame
    is_modelled: bool = True


def expected_roll_dates(
    symbol: str,
    sessions: list[date],
    roll_days_before: int = 3,
) -> set[date]:
    """Expected futures contract-roll sessions per the `continuous.py` policy
    (roll `roll_days_before` trading sessions before each weekly expiry).

    Used to keep roll-discontinuity gaps out of the overnight-gap filter.
    Callers holding actual `continuous.py` RollEvents should pass those dates
    explicitly instead of this expectation.
    """
    from ..backtest.options_model import next_expiry_date

    sessions_sorted = sorted(s for s in sessions)
    if not sessions_sorted:
        return set()
    first, last = sessions_sorted[0], sessions_sorted[-1]
    expiries: set[date] = set()
    d = first
    while d <= last:
        e = next_expiry_date(d, symbol)
        expiries.add(e)
        d = e + timedelta(days=1)
    position = {s: i for i, s in enumerate(sessions_sorted)}
    out: set[date] = set()
    for e in expiries:
        prior = [s for s in sessions_sorted if s <= e]
        if not prior:
            continue
        j = position[prior[-1]] - max(int(roll_days_before), 0)
        if j >= 0:
            out.add(sessions_sorted[j])
    return out


def build_option_vehicle(
    underlying_bars: pd.DataFrame,
    symbol: str,
    iv: float,
) -> OptionVehicle:
    """Modelled ATM CE/PE premium series for the options vehicle.

    Daily ATM rolling strikes struck at each session's open (causal), weekly
    expiry, constant IV — the honest Black-Scholes fallback per approved Q11-E.
    """
    ce = build_modelled_option_bars(underlying_bars, symbol, option_type="CE", iv=iv)
    pe = build_modelled_option_bars(underlying_bars, symbol, option_type="PE", iv=iv)
    return OptionVehicle(
        long_symbol=ce.symbol,
        short_symbol=pe.symbol,
        long_bars=ce.bars,
        short_bars=pe.bars,
    )
