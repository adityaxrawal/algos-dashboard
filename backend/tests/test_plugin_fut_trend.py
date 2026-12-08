"""L08 fut-trend golden run (plan M28 step d): long, roll, trailing stop, fresh-cross short, roll, reversal."""

from __future__ import annotations

import json
from pathlib import Path

from plugin_fixtures import ZERO, trade_rows

from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies._shared.synthetic import (
    daily_index,
    futures_chain,
    index_instrument,
)
from algo_dashboard.strategies.fut_trend import FutTrend

FIX = Path(__file__).parent / "fixtures" / "golden_fut_trend_expected.json"
CLOSES = ([22000.0] * 6 + [22100.0 + 100 * i for i in range(14)]
          + [23300, 23200, 23150, 23100, 23050, 23000, 22950, 22900, 22850, 22800, 22700, 22600, 22500, 22400, 22300,
             22200, 22300, 22500, 22700, 22800, 22900])
PARAMS = {"ema_n": 10, "atr_n": 3, "atr_mult": 1.5}


def _run(closes=CLOSES, **params):
    idx = daily_index(closes, start="2025-01-01")
    insts, frames = futures_chain(idx, premium=50.0)
    eng = BacktestEngine({"NIFTY": index_instrument(), **insts}, ZERO, starting_capital=1_000_000, allow_overnight=True)
    return eng.run(FutTrend(**{**PARAMS, **params}), {"NIFTY": idx, **frames})


def test_golden_trades():
    assert trade_rows(_run()) == json.loads(FIX.read_text())["trades"]


def test_flat_index_never_trades():
    assert trade_rows(_run([22000.0] * 40)) == []


def test_reversal_is_one_order_in_the_same_contract():
    rows = trade_rows(_run())
    # the last two rows: the short closed and the long opened at the same fill (one 150-unit order)
    assert rows[-2]["exit_ts"] == rows[-1]["entry_ts"] and rows[-2]["side"] == "SELL" and rows[-1]["side"] == "BUY"
    assert rows[-2]["symbol"] == rows[-1]["symbol"]


def test_after_a_stop_it_stays_flat_until_a_fresh_cross():
    # rise, a dip that hits the 1 x ATR stop but stays above the EMA (no cross), then a new rise: no re-entry
    closes = [22000.0] * 6 + [22100.0 + 100 * i for i in range(10)] + [22750.0, 23100.0, 23300.0, 23500.0, 23700.0]
    rows = trade_rows(_run(closes, atr_mult=1.0))
    assert len(rows) == 1 and rows[0]["side"] == "BUY"
    assert rows[0]["exit_ts"] < "2025-01-27"  # stopped after the dip, not held to the end of data
