"""L10 stk-vwap-rev golden run (plan M28 step d) and the incremental z-score against `indicators.vwap_z`."""

from __future__ import annotations

import json
import math
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pandas as pd
import pytest
from plugin_fixtures import ZERO, trade_rows

from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.backtest.indicators import vwap_z
from algo_dashboard.strategies._shared.synthetic import stock_bars
from algo_dashboard.strategies.stk_vwap_rev import StkVwapRev
from algo_dashboard.strategies.stk_vwap_rev.strategy import VwapZ
from algo_dashboard.types import Instrument, Segment

FIX = Path(__file__).parent / "fixtures" / "golden_stk_vwap_rev_expected.json"
IST = "Asia/Kolkata"
ALT = [100.2 if j % 2 == 0 else 99.8 for j in range(75)]


def _day(d: date, closes: list[float], vol: float = 1000.0) -> pd.DataFrame:
    rows, prev = [], closes[0]
    for c in closes:
        rows.append((prev, max(prev, c), min(prev, c), c, vol))
        prev = c
    idx = [pd.Timestamp(datetime.combine(d, time(9, 15)) + timedelta(minutes=5 * j), tz=IST) for j in range(len(closes))]
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=pd.DatetimeIndex(idx, name="timestamp"))


def _run(today: list[float], **params):
    frame = pd.concat([_day(date(2025, 1, 6), ALT), _day(date(2025, 1, 7), today)])
    eng = BacktestEngine({"STKA": Instrument("1", "STKA", Segment.NSE_EQ, "EQUITY")}, ZERO, starting_capital=1_000_000)
    return eng.run(StkVwapRev(**params), {"STKA": frame})


REVERT = ALT[:18] + [99.0, 98.9, 99.3, 99.7, 100.1] + [100.0] * 52
CRASH = ALT[:18] + [99.0, 98.0, 97.0, 96.0] + [96.0] * 53


def test_golden_trades():
    assert trade_rows(_run(REVERT)) == json.loads(FIX.read_text())["trades"]


def test_a_move_that_keeps_going_is_stopped():
    t = _run(CRASH).trades  # z: 10:45 -3.46 (entry), 10:50 -3.94 <= -(2 + 1.5) -> stop, out at the 10:55 open
    assert t["reason"].tolist() == ["stop: z -3.94"] and str(t["exit_ts"].iloc[0]) == "2025-01-07 10:55:00+05:30"


@pytest.mark.parametrize("start", [3, 90, 140])
def test_incremental_z_matches_the_indicator(start):
    _, frames = stock_bars(["X"], days=3, seed=4)
    f = frames["X"]
    want = vwap_z(f, 20)
    zz = VwapZ(20)
    zz.seed(f.iloc[:start])
    got = {f.index[start - 1]: zz.z}
    for ts, r in f.iloc[start:].iterrows():
        zz.update(ts, r["open"], r["high"], r["low"], r["close"], r["volume"])
        got[ts] = zz.z
    for ts, z in got.items():
        w = want.loc[ts]
        assert (math.isnan(z) and math.isnan(w)) or z == pytest.approx(w, abs=1e-9), ts
