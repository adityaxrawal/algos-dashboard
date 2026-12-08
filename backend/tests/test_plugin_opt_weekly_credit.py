"""L07 opt-weekly-credit golden run (plan M28 step d): a quiet week (half the credit captured) and a falling week (stop)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
from plugin_fixtures import day_bars, run, trade_rows

from algo_dashboard.strategies.opt_weekly_credit import OptWeeklyCredit

FIX = Path(__file__).parent / "fixtures" / "golden_opt_weekly_credit_expected.json"
F = (22000, 22005, 21995, 22000)
QUIET = [day_bars(date(2025, 3, d), [F]) for d in (17, 18, 19, 20)]
DROP = [(22000 - 60 * i, 22005 - 60 * i, 21935 - 60 * i, 21940 - 60 * i) for i in range(12)]  # -60 a bar from 09:15
FALLING = [day_bars(date(2025, 3, 24), [F]), day_bars(date(2025, 3, 25), DROP),
           day_bars(date(2025, 3, 26), [(21280, 21285, 21275, 21280)])]


def _strategy(events=(), **params):
    s = OptWeeklyCredit(**params)
    s.event_dates = set(events)
    return s


def test_golden_trades():
    got = trade_rows(run(_strategy(), pd.concat(QUIET + FALLING), offsets=20))
    assert got == json.loads(FIX.read_text())["trades"]


def test_an_event_before_expiry_blocks_the_entry():
    assert trade_rows(run(_strategy(events=[date(2025, 3, 19)]), pd.concat(QUIET), offsets=20)) == []
    assert trade_rows(run(_strategy(events=[date(2025, 3, 17)]), pd.concat(QUIET), offsets=20))  # entry day itself: allowed


def test_put_spread_has_only_put_legs_and_exits_the_session_before_expiry_at_1515():
    # a lone put spread has a small credit: one lot risks ~ (150 - 10) x 75 > 1 % of 10 L, so give it 20 L
    t = trade_rows(run(_strategy(structure="put_spread", short_delta=0.15), pd.concat(QUIET), capital=2_000_000.0, offsets=20))
    assert t and all(x["symbol"].endswith("-PE") for x in t)
    assert {x["exit_ts"] for x in t} <= {"2025-03-19 09:20:00+05:30", "2025-03-19 15:15:00+05:30"}


def test_no_entry_on_other_days():
    tue_only = [day_bars(date(2025, 3, 18), [F])]  # 2 sessions before Thursday's expiry
    assert trade_rows(run(_strategy(), pd.concat(tue_only), offsets=20)) == []
