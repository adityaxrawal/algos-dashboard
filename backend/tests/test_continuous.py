"""M25.5 — continuous near-month index future from NSE F&O bhavcopy rows (roll 3 sessions before expiry), gap check."""

from __future__ import annotations

from datetime import date

import pandas as pd

from algo_dashboard.data.calendar import NSECalendar
from algo_dashboard.data.continuous import (
    build_continuous_futures,
    continuous_gaps,
    contracts_from_fo_bhavcopy,
)

CAL = NSECalendar()
EXPIRIES = [date(2019, 1, 31), date(2019, 2, 28), date(2019, 3, 28)]  # NIFTY monthlies (last Thursday)


def _chain(drop_day: date | None = None) -> pd.DataFrame:
    """Every session in Jan-Mar 2019 lists the next three monthly futures; the third month is untraded (zeros)."""
    rows = []
    for d in CAL.trading_days_between(date(2019, 1, 1), date(2019, 3, 28)):
        if d == drop_day:
            continue
        live = [e for e in EXPIRIES if e >= d]
        for i, e in enumerate(live[:3]):
            traded = i < 2
            px = 10_800.0 + 10 * i + d.toordinal() % 7
            rows.append({"trade_date": pd.Timestamp(d), "instrument": "FUTIDX", "symbol": "NIFTY", "expiry": pd.Timestamp(e),
                         "strike": float("nan"), "option_type": "",
                         "open": px if traded else 0.0, "high": px + 20 if traded else 0.0, "low": px - 20 if traded else 0.0,
                         "close": px + 5 if traded else 0.0, "settle": px + 5, "oi": 1e6, "contracts": 1000.0 if traded else 0.0})
        rows.append({"trade_date": pd.Timestamp(d), "instrument": "FUTIDX", "symbol": "BANKNIFTY", "expiry": pd.Timestamp(live[0]),
                     "strike": float("nan"), "option_type": "", "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0,
                     "settle": 1.0, "oi": 1.0, "contracts": 1.0})
    return pd.DataFrame(rows)


def test_contracts_are_one_series_per_expiry_without_untraded_rows():
    contracts = contracts_from_fo_bhavcopy(_chain(), "NIFTY")
    assert [c.expiry for c in contracts] == EXPIRIES
    assert [c.contract_symbol for c in contracts] == ["NIFTY-FUT-31JAN2019", "NIFTY-FUT-28FEB2019", "NIFTY-FUT-28MAR2019"]
    mar = contracts[2].bars
    assert mar.index.min().date() == date(2019, 2, 1)  # untraded (third-month) rows before that are dropped
    assert {"open", "high", "low", "close", "volume", "oi", "settle"} <= set(mar.columns)
    assert str(mar.index.tz) == "Asia/Kolkata"


def test_rolls_three_sessions_before_each_expiry():
    res = build_continuous_futures(contracts_from_fo_bhavcopy(_chain(), "NIFTY"), roll_days_before_expiry=3)
    # 3 trading days before Thu 31 Jan 2019 = Mon 28 Jan; before Thu 28 Feb = Mon 25 Feb (no holidays in between)
    assert [r.roll_date for r in res.rolls] == [date(2019, 1, 28), date(2019, 2, 25)]
    active = {ts.date(): c for ts, c in res.bars["active_contract"].items()}
    assert active[date(2019, 1, 25)] == "NIFTY-FUT-31JAN2019" and active[date(2019, 1, 28)] == "NIFTY-FUT-28FEB2019"
    assert continuous_gaps(res.bars, date(2019, 1, 1), date(2019, 3, 22), CAL) == {"sessions": 57, "missing": [], "max_gap": 0}


def test_gap_check_lists_missing_sessions():
    res = build_continuous_futures(contracts_from_fo_bhavcopy(_chain(drop_day=date(2019, 2, 12)), "NIFTY"))
    gaps = continuous_gaps(res.bars, date(2019, 1, 1), date(2019, 3, 22), CAL)
    assert gaps["missing"] == ["2019-02-12"] and gaps["max_gap"] == 1


def test_udiff_rows_use_their_traded_volume_as_the_contract_count():
    """UDiFF files (2024-07-08 on) leave `contracts` blank; TtlTradgVol is the contract count (value / (vol x close) = lot)."""
    frame = _chain()
    frame["ttl_trading_vol"] = frame["contracts"]
    frame["contracts"] = float("nan")
    contracts = contracts_from_fo_bhavcopy(frame, "NIFTY")
    assert [c.expiry for c in contracts] == EXPIRIES
    assert contracts[0].bars["volume"].iloc[0] == 1000.0
    assert contracts[2].bars.index.min().date() == date(2019, 2, 1)
