"""L01 idx-orb golden run (plan M28 step d): two hand-built sessions, trades checked by hand in the fixture."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
from plugin_fixtures import day_bars, run, trade_rows

from algo_dashboard.strategies.idx_orb import IdxOrb

FIX = Path(__file__).parent / "fixtures" / "golden_idx_orb_expected.json"

DAY1 = day_bars(date(2025, 3, 18), [
    (22000, 22040, 21980, 22020), (22020, 22050, 22000, 22030), (22030, 22045, 22010, 22035),  # opening range
    (22035, 22075, 22030, 22070),                                                              # 09:30 breakout
    (22070, 22120, 22060, 22110), (22110, 22180, 22100, 22170), (22170, 22200, 22150, 22190),
    (22190, 22230, 22180, 22220), (22220, 22270, 22210, 22260)])                               # 09:55 target
DAY2 = day_bars(date(2025, 3, 19), [
    (22260, 22280, 22240, 22250), (22250, 22260, 22220, 22230), (22230, 22250, 22210, 22240),
    (22240, 22240, 22180, 22190),                                                              # 09:30 breakdown
    (22190, 22200, 22150, 22160)])                                                             # then flat: time exit


def test_golden_trades():
    got = trade_rows(run(IdxOrb(), pd.concat([DAY1, DAY2]), offsets=10))
    assert got == json.loads(FIX.read_text())["trades"]


def test_only_the_first_breakout_of_the_day_trades():
    again = day_bars(date(2025, 3, 18), [
        (22000, 22040, 21980, 22020), (22020, 22050, 22000, 22030), (22030, 22045, 22010, 22035),
        (22035, 22075, 22030, 22070), (22070, 22070, 21960, 21970),  # stopped out, then a breakdown the same day
        (21970, 21970, 21900, 21910)])
    trades = trade_rows(run(IdxOrb(), again, offsets=10))
    assert len(trades) == 1 and trades[0]["symbol"].endswith("-CE")


def test_no_entry_after_the_last_entry_time():
    late = day_bars(date(2025, 3, 18), [(22000, 22010, 21990, 22000)] * 52 + [(22000, 22100, 22000, 22090)])  # 13:35 bar
    assert trade_rows(run(IdxOrb(), late, offsets=10)) == []


def test_expiry_day_has_no_entries():
    expiry = day_bars(date(2025, 3, 20), DAY1[["open", "high", "low", "close"]].iloc[:9].itertuples(index=False, name=None))
    assert trade_rows(run(IdxOrb(), expiry, offsets=10)) == []
