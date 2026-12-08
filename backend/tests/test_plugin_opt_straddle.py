"""L06 opt-straddle golden run (plan M28 step d): a quiet Monday, then a Tuesday rally that stops the call side."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
from plugin_fixtures import day_bars, run, trade_rows

from algo_dashboard.strategies.opt_straddle import OptStraddle

FIX = Path(__file__).parent / "fixtures" / "golden_opt_straddle_expected.json"
FLAT = (22000, 22005, 21995, 22000)
MON = day_bars(date(2025, 3, 17), [FLAT])
TUE = day_bars(date(2025, 3, 18), [FLAT] * 6 + [(22000, 22060, 21995, 22050), (22050, 22110, 22045, 22100),
                                                (22100, 22160, 22095, 22150)])


def test_golden_trades():
    got = trade_rows(run(OptStraddle(), pd.concat([MON, TUE]), offsets=12))
    assert got == json.loads(FIX.read_text())["trades"]


def test_monthly_expiry_day_is_skipped_and_weekly_zero_dte_is_traded():
    # 27 Mar 2025 is the last Thursday of March (monthly); 20 Mar is a weekly expiry
    monthly = day_bars(date(2025, 3, 27), [FLAT])
    assert trade_rows(run(OptStraddle(), monthly, offsets=12)) == []
    # 0-DTE credit is small, so one lot's max loss is near the full 300-point wing: give it a budget that fits
    assert trade_rows(run(OptStraddle(skip_monthly_expiry_day=False), monthly, capital=3_000_000.0, offsets=12))
    weekly = day_bars(date(2025, 3, 20), [FLAT])
    assert trade_rows(run(OptStraddle(), weekly, capital=3_000_000.0, offsets=12))


def test_a_budget_below_one_lots_max_loss_does_not_trade():
    assert trade_rows(run(OptStraddle(), pd.concat([MON, TUE]), capital=500_000.0, offsets=12)) == []  # 1 % = 5,000 < 9,881
