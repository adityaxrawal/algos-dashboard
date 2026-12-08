"""M27.3 — session levels on a hand-built 5-minute fixture (numbers worked out by hand in the comments).

Days: Mon 2024-06-03 and Tue 2024-06-04 have six bars each (09:15..09:40); Wed 2024-06-05 is "today". Bars are stamped
with their open time; at `now` the strategy has the bars up to and including `now` (each closed at stamp + 5 min)."""

from __future__ import annotations

import pandas as pd
import pytest

from algo_dashboard.strategies._shared.session_levels import (
    first_bar_direction,
    gap_pct,
    opening_range,
    prev_day_levels,
    relative_opening_volume,
)

IST = "Asia/Kolkata"


def _day(day: str, rows: list[tuple[float, float, float, float, float]]) -> pd.DataFrame:
    idx = pd.date_range(f"{day} 09:15", periods=len(rows), freq="5min", tz=IST)
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=idx)


MON = _day("2024-06-03", [(100, 102, 99, 101, 1000), (101, 103, 100, 102, 500), (102, 104, 101, 103, 400),
                          (103, 105, 102, 104, 300), (104, 104, 98, 99, 300), (99, 100, 97, 98, 200)])
TUE = _day("2024-06-04", [(98, 99, 96, 97, 3000), (97, 98, 95, 96, 800), (96, 110, 95, 108, 700),
                          (108, 109, 107, 108, 600), (108, 108, 106, 107, 500), (107, 108, 105, 106, 400)])
WED = _day("2024-06-05", [(110, 112, 109, 111, 4000), (111, 113, 110, 112, 900), (112, 112, 108, 109, 800),
                          (109, 110, 107, 108, 700)])
FRAME = pd.concat([MON, TUE, WED])


def _at(hhmm: str, day: str = "2024-06-05") -> tuple[pd.DataFrame, pd.Timestamp]:
    now = pd.Timestamp(f"{day} {hhmm}", tz=IST)
    return FRAME[FRAME.index <= now], now


def test_opening_range_appears_once_its_last_bar_has_closed():
    seen, now = _at("09:15")
    assert opening_range(seen, now, minutes=15) is None             # only the 09:15 bar; OR needs 09:15-09:30
    seen, now = _at("09:25")
    assert opening_range(seen, now, minutes=15) == (113.0, 108.0)  # bars 09:15, 09:20, 09:25: high max 113, low min 108
    seen, now = _at("09:20")
    assert opening_range(seen, now, minutes=10) == (113.0, 109.0)  # bars 09:15, 09:20 only
    seen, now = _at("09:30")
    assert opening_range(seen, now, minutes=15) == (113.0, 108.0)  # the 09:30 bar (low 107) is outside the window


def test_previous_day_high_low_close_are_tuesdays_not_all_history():
    seen, now = _at("09:30")
    assert prev_day_levels(seen, now) == (110.0, 95.0, 106.0)  # Mon's 97 low is not Tuesday's


def test_gap_is_todays_open_against_yesterdays_close():
    seen, now = _at("09:15")
    assert gap_pct(seen, now) == pytest.approx((110 - 106) / 106 * 100)  # +3.7736 %


def test_first_bar_direction():
    seen, now = _at("09:20")
    assert first_bar_direction(seen, now) == 1             # 110 -> 111
    tue, tnow = _at("09:20", "2024-06-04")
    assert first_bar_direction(tue, tnow) == -1            # 98 -> 97


def test_relative_opening_volume_against_the_previous_sessions_first_bar():
    seen, now = _at("09:15")
    # today's first bar 4,000 vs mean of Mon 1,000 and Tue 3,000 = 2,000
    assert relative_opening_volume(seen, now, days=14) == pytest.approx(2.0)
    assert relative_opening_volume(seen, now, days=1) == pytest.approx(4000 / 3000)


def test_nothing_before_the_first_session():
    seen, now = _at("09:15", "2024-06-03")
    assert prev_day_levels(seen, now) is None and gap_pct(seen, now) is None and relative_opening_volume(seen, now) is None
