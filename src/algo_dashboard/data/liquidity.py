"""Point-in-time, liquidity-filtered tradable universe for backtests.

Engine contract: `members_at(date) -> list[str]` (called on every bar). Membership is the optional point-in-time index
file intersected with liquidity rules, evaluated from PAST data only:

* ADV (₹)   = mean of close x volume over the `window` trading days ending the day BEFORE the evaluation date
* price     = previous day's close
* a symbol with fewer than `window` prior days is not yet eligible
* eligibility is refreshed once per ISO week (as of that week's Monday) and held, so a symbol hovering around a
  threshold does not trigger a forced exit every few days (the engine closes positions that leave the universe)

Daily volume must already be on a consistent share basis — `services.backtest.load_run_data` re-bases it for recorded
corporate actions before this class sees it.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pandas as pd


def _daily(frame: pd.DataFrame) -> pd.DataFrame:
    idx = pd.DatetimeIndex(frame.index)
    naive = idx.tz_localize(None) if idx.tz is not None else idx
    f = frame[["close", "volume"]].copy()
    f.index = naive.normalize()
    if f.index.duplicated().any():  # intraday bars -> one row per day
        f = f.groupby(level=0).agg(close=("close", "last"), volume=("volume", "sum"))
    return f


class LiquidUniverse:
    def __init__(self, data: dict[str, pd.DataFrame], base: Any | None, min_adv_inr: float = 0.0, min_price: float = 0.0, window: int = 20) -> None:
        self.base = base
        self.min_adv_inr, self.min_price, self.window = float(min_adv_inr), float(min_price), int(window)
        self._symbols = sorted(data)
        self._stats: dict[str, pd.DataFrame] = {}
        for sym, frame in data.items():
            d = _daily(frame)
            self._stats[sym] = pd.DataFrame({
                "adv": (d["close"] * d["volume"]).rolling(self.window, min_periods=self.window).mean().shift(1),
                "price": d["close"].shift(1),
            })
        self._cache: dict[date, list[str]] = {}

    @property
    def filtering(self) -> bool:
        return self.min_adv_inr > 0 or self.min_price > 0

    @staticmethod
    def _week_start(d: date) -> date:
        return d - timedelta(days=d.weekday())

    def _row(self, sym: str, as_of: date) -> tuple[float | None, float | None]:
        stats = self._stats[sym]
        pos = stats.index.searchsorted(pd.Timestamp(as_of), side="right") - 1
        if pos < 0:
            return None, None
        r = stats.iloc[pos]
        adv = None if pd.isna(r["adv"]) else float(r["adv"])
        price = None if pd.isna(r["price"]) else float(r["price"])
        return adv, price

    def _candidates(self, when: date) -> list[str]:
        if self.base is None:
            return self._symbols
        members = set(self.base.members_at(when))
        return [s for s in self._symbols if s in members]

    def _eligible(self, sym: str, as_of: date) -> tuple[bool, str]:
        if not self.filtering:
            return True, ""
        adv, price = self._row(sym, as_of)
        if adv is None or price is None:
            return False, f"fewer than {self.window} prior trading days"
        if self.min_adv_inr > 0 and adv < self.min_adv_inr:
            return False, f"turnover ₹{adv:,.0f} < ₹{self.min_adv_inr:,.0f}"
        if self.min_price > 0 and price < self.min_price:
            return False, f"price {price:.2f} < {self.min_price:.2f}"
        return True, ""

    def members_at(self, when: date) -> list[str]:
        if when in self._cache:
            return self._cache[when]
        as_of = self._week_start(when)
        out = [s for s in self._candidates(when) if self._eligible(s, as_of)[0]]
        self._cache[when] = out
        return out

    def diagnostics(self, when: date) -> list[dict[str, Any]]:
        """Per-symbol explanation for the scanner: why each candidate is in or out on `when`."""
        as_of = self._week_start(when)
        in_index = set(self._candidates(when))
        rows = []
        for sym in self._symbols:
            adv, price = self._row(sym, as_of)
            ok, why = self._eligible(sym, as_of) if sym in in_index else (False, "not in the point-in-time index on this date")
            rows.append({"symbol": sym, "eligible": ok, "reason": why, "adv_inr": adv, "last_close": price})
        return rows
