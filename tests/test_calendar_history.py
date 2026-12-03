"""M17 / QS-DATA-06 — holidays 2021–2023 and special closures, derived from the NSE bhavcopy archive (2026-12-03)."""

from __future__ import annotations

from datetime import date

import pytest

from algo_dashboard.data.calendar import ALL_NSE_HOLIDAYS, NSECalendar


@pytest.mark.parametrize(
    "d",
    [
        date(2021, 11, 5),  # Diwali Balipratipada
        date(2022, 8, 9),  # Muharram (NSE answered 404, not a stale file)
        date(2023, 6, 29),  # Bakri Id
        date(2024, 1, 22),  # special closure missing from the hand-typed 2024 list
        date(2024, 5, 20),  # Mumbai Lok Sabha polling
        date(2024, 11, 20),  # Maharashtra assembly polling
        date(2026, 1, 15),  # special closure missing from the hand-typed 2026 list
    ],
)
def test_derived_closures_are_holidays(d):
    assert not NSECalendar().is_trading_day(d)


def test_yearly_weekday_holiday_counts_match_the_archive():
    counts = {y: sum(1 for d in ALL_NSE_HOLIDAYS if d.year == y and d.weekday() < 5) for y in (2021, 2022, 2023)}
    assert counts == {2021: 14, 2022: 12, 2023: 15}


def test_a_normal_trading_day_in_history_is_still_open():
    assert NSECalendar().is_trading_day(date(2022, 8, 8))
