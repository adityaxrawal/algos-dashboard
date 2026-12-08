"""L09 stk-orb golden run (plan M28 step d): 14 flat sessions, then a day when STKA is in play (3x opening volume)."""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pandas as pd
from plugin_fixtures import ZERO, trade_rows

from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies.stk_orb import StkOrb
from algo_dashboard.types import Instrument, Segment

FIX = Path(__file__).parent / "fixtures" / "golden_stk_orb_expected.json"
IST = "Asia/Kolkata"
FLAT = (100.0, 101.0, 99.0, 100.0)
PRIOR = [d.date() for d in pd.bdate_range("2025-01-01", periods=14)]  # 1 Jan .. 20 Jan 2025
DAY = date(2025, 1, 21)


def _day(d: date, bars: list[tuple[float, float, float, float, float]], fill=FLAT, vol=1000.0):
    rows = bars + [(*fill, vol)] * (75 - len(bars))
    idx = [pd.Timestamp(datetime.combine(d, time(9, 15)) + timedelta(minutes=5 * j), tz=IST) for j in range(75)]
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=pd.DatetimeIndex(idx, name="timestamp"))


def _stock(today: list, fill, vol_today=1000.0):
    return pd.concat([_day(d, []) for d in PRIOR] + [_day(DAY, today, fill=fill, vol=vol_today)])


# STKA: up opening bar on 3x volume, closes above the OR high at 09:20, back to the stop at 09:40
A_TODAY = [(100.0, 100.5, 99.9, 100.4, 3000.0), (100.4, 100.8, 100.3, 100.7, 1000.0), (100.7, 100.9, 100.6, 100.8, 1000.0),
           (100.8, 100.9, 100.6, 100.7, 1000.0), (100.7, 100.7, 100.4, 100.6, 1000.0), (100.6, 100.6, 100.3, 100.45, 1000.0)]
A_FILL = (100.4, 100.4, 100.4, 100.4)
# STKB: down opening bar on 2x volume, breaks the OR low at 09:20 and drifts lower all day
B_TODAY = [(100.0, 100.1, 99.5, 99.6, 2000.0), (99.6, 99.6, 99.2, 99.3, 1000.0)]
B_FILL = (99.0, 99.0, 99.0, 99.0)


def _run(**params):
    insts = {s: Instrument(str(i), s, Segment.NSE_EQ, "EQUITY") for i, s in enumerate(("STKA", "STKB"))}
    data = {"STKA": _stock(A_TODAY, A_FILL), "STKB": _stock(B_TODAY, B_FILL)}
    return BacktestEngine(insts, ZERO, starting_capital=1_000_000).run(StkOrb(**params), data)


def test_golden_trades():
    assert trade_rows(_run(top_n=1)) == json.loads(FIX.read_text())["trades"]


def test_second_stock_in_play_trades_short_when_top_n_allows():
    rows = trade_rows(_run(top_n=2))
    b = [r for r in rows if r["symbol"] == "STKB"]
    assert len(b) == 1 and b[0]["side"] == "SELL" and b[0]["exit_ts"] == "2025-01-21 15:15:00+05:30"


def test_needs_fourteen_prior_sessions():
    insts = {"STKA": Instrument("1", "STKA", Segment.NSE_EQ, "EQUITY")}
    short = pd.concat([_day(d, []) for d in PRIOR[1:]] + [_day(DAY, A_TODAY, fill=A_FILL)])
    assert trade_rows(BacktestEngine(insts, ZERO, starting_capital=1_000_000).run(StkOrb(top_n=1), {"STKA": short})) == []


def test_needs_fourteen_prior_opening_ranges_even_with_fourteen_daily_bars():
    # the first prior session has no 09:15 bar: 14 daily bars (ATR ok) but only 13 opening ranges -> no candidate
    insts = {"STKA": Instrument("1", "STKA", Segment.NSE_EQ, "EQUITY")}
    first = _day(PRIOR[0], []).iloc[1:]
    frame = pd.concat([first] + [_day(d, []) for d in PRIOR[1:]] + [_day(DAY, A_TODAY, fill=A_FILL)])
    assert trade_rows(BacktestEngine(insts, ZERO, starting_capital=1_000_000).run(StkOrb(top_n=1), {"STKA": frame})) == []
