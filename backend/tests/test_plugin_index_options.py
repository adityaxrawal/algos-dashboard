"""Golden runs of L02-L05 (plan M28 step d): hand-built index sessions; each fixture JSON explains every trade (signal
bar, strike, stop/target, size from delta x stop distance, fill bar). Premiums: synthetic BS chain, IV 14 %, ATM+-10."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from plugin_fixtures import day_bars, run, trade_rows

from algo_dashboard.strategies.idx_bb_rsi import IdxBbRsi
from algo_dashboard.strategies.idx_gap import IdxGap
from algo_dashboard.strategies.idx_pdhl import IdxPdhl
from algo_dashboard.strategies.idx_supertrend import IdxSupertrend

FIX = Path(__file__).parent / "fixtures"
B = (22000, 22020, 21980, 22000)


def _expected(stem: str, key: str = "trades"):
    return json.loads((FIX / f"golden_{stem}_expected.json").read_text())[key]


def pdhl_bars() -> pd.DataFrame:
    return pd.concat([
        day_bars(date(2025, 3, 17), [B] * 75),  # every bar has a 40-point range: ATR(14) = 40
        day_bars(date(2025, 3, 18), [B] * 3 + [(22000, 22045, 21995, 22040),   # 09:30 close above PDH 22020
                                               (22040, 22100, 22030, 22090), (22090, 22170, 22080, 22165)]),  # 09:40 target
        day_bars(date(2025, 3, 19), [(22165, 22180, 22150, 22160), (22160, 22170, 22100, 22110),
                                     (22110, 22120, 22040, 22050), (22050, 22060, 21960, 21970),   # 09:30 below PDL 21980
                                     (21970, 22060, 21960, 22050)]),                               # 09:35 through the stop
    ])


def supertrend_bars() -> pd.DataFrame:
    up = [(22000 + 10 * i, 22015 + 10 * i, 21995 + 10 * i, 22010 + 10 * i) for i in range(6)]
    down = [(22060, 22062, 22000, 22005), (22005, 22010, 21940, 21950), (21950, 21955, 21900, 21910)]
    back = [(21910, 21990, 21905, 21985), (21985, 22060, 21980, 22055)]
    return day_bars(date(2025, 3, 18), up + down + back)


def bb_rsi_bars() -> pd.DataFrame:
    chop, c = [], 22000
    for i in range(22):
        o, c = c, 22000 + (5 if i % 2 else -5)
        chop.append((o, max(o, c) + 5, min(o, c) - 5, c))
    drop = [(22005, 22005, 21950, 21955), (21955, 21960, 21900, 21905), (21905, 21910, 21860, 21865)]
    rec = [(21865, 21930, 21860, 21925), (21925, 21975, 21920, 21970)]
    return day_bars(date(2025, 3, 18), chop + drop + rec)


def gap_bars(first_bar, rest) -> pd.DataFrame:
    return pd.concat([day_bars(date(2025, 3, 17), [(21990, 22010, 21980, 22000)]),
                      day_bars(date(2025, 3, 18), [first_bar, *rest])])


FADE = gap_bars((22200, 22230, 22150, 22160), [(22160, 22170, 22100, 22110), (22110, 22120, 22040, 22050),
                                               (22050, 22060, 21990, 21995)])
FOLLOW = gap_bars((22200, 22230, 22150, 22220), [(22220, 22280, 22210, 22270), (22270, 22340, 22260, 22330),
                                                 (22330, 22370, 22320, 22365)])


@pytest.mark.parametrize(("stem", "strategy", "bars", "key"), [
    ("idx_pdhl", lambda: IdxPdhl(), pdhl_bars, "trades"),
    ("idx_supertrend", lambda: IdxSupertrend(st_period=3, st_mult=1.0), supertrend_bars, "trades"),
    ("idx_bb_rsi", lambda: IdxBbRsi(), bb_rsi_bars, "trades"),
    ("idx_gap", lambda: IdxGap(mode="fade"), lambda: FADE, "trades"),
    ("idx_gap", lambda: IdxGap(mode="follow"), lambda: FOLLOW, "follow_trades"),
])
def test_golden_trades(stem, strategy, bars, key):
    assert trade_rows(run(strategy(), bars(), offsets=10)) == _expected(stem, key)


def test_gap_below_the_minimum_does_not_trade():
    small = gap_bars((22050, 22070, 22030, 22040), [(22040, 22050, 21990, 21995)])  # +0.23 % < 0.5 %
    assert trade_rows(run(IdxGap(), small, offsets=10)) == []
    assert len(trade_rows(run(IdxGap(gap_min=0.2), small, offsets=10))) == 1


def test_gap_exit_time_eleven():
    flat = gap_bars((22200, 22230, 22150, 22160), [(22160, 22170, 22140, 22150)])  # never reaches 22000
    t = trade_rows(run(IdxGap(exit_time="11:00"), flat, offsets=10))
    assert len(t) == 1 and t[0]["exit_ts"] == "2025-03-18 11:00:00+05:30"


def test_pdhl_takes_only_the_first_signal_of_the_day():
    bars = pdhl_bars()
    day2 = bars[bars.index.date == date(2025, 3, 18)]
    t = trade_rows(run(IdxPdhl(), pd.concat([bars[bars.index.date == date(2025, 3, 17)], day2]), offsets=10))
    assert len(t) == 1


def test_gap_min_stop_atr_widens_a_tiny_first_bar_stop_and_shrinks_the_size():
    tiny = gap_bars((22200, 22201, 22199, 22200), [(22200, 22205, 22195, 22200)])  # +0.91 % gap, 2-point first bar
    sig = {}

    class Spy(IdxGap):
        def entry_signal(self, ctx, underlying, idx, day):
            s = super().entry_signal(ctx, underlying, idx, day)
            if s is not None:
                sig[self.p.min_stop_atr] = s
            return s

    off = run(Spy(), tiny, offsets=10)
    on = trade_rows(run(Spy(min_stop_atr=1.0), tiny, offsets=10))
    assert abs(sig[1.0].stop - 22200) > abs(sig[0.0].stop - 22200) == 1  # fade (short) stop: first bar high 22201
    assert trade_rows(off) == [] and off.skipped_trades["rejected_margin"] == 1  # 2-point stop -> size beyond the cash
    assert len(on) == 1
