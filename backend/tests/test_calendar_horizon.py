"""M32.10 (pulled forward 2026-12-09): the NSE holiday list ends on a known date; data health warns 30 days before.

Owner decision 2026-12-09: no 2027 holidays until NSE publishes its circular; until then data health shows the
calendar's end (amber within 30 days, red once passed) so nobody trusts weekday-only sessions silently.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from algo_dashboard.data.calendar import OFFICIAL_THROUGH, NSECalendar
from algo_dashboard.db import Database
from algo_dashboard.services import data_health as dh


def _row(tmp_path, cal: NSECalendar, now: datetime) -> tuple[dict, dict]:
    h = dh.compute(tmp_path, Database(tmp_path / "algo.db"), cal, now, home=tmp_path / "home")
    return next(d for d in h["datasets"] if d["id"] == "calendar"), h["summary"]


def test_official_list_ends_on_the_last_circular_year():
    assert OFFICIAL_THROUGH == date(2026, 12, 31)
    assert NSECalendar().official_through == OFFICIAL_THROUGH
    assert NSECalendar(official_through=date(2027, 12, 31)).official_through == date(2027, 12, 31)


def test_more_than_30_days_left_is_green(tmp_path):
    row, summary = _row(tmp_path, NSECalendar(), datetime(2026, 11, 20, 5, 0, tzinfo=timezone.utc))
    assert row["status"] == "green" and row["monitored"] is True
    assert row["last_date"] == "2026-12-31" and row["days_left"] == 41
    assert "calendar" not in summary["amber"]


def test_within_30_days_is_amber(tmp_path):
    row, summary = _row(tmp_path, NSECalendar(), datetime(2026, 12, 9, 5, 0, tzinfo=timezone.utc))
    assert row["status"] == "amber" and row["days_left"] == 22
    assert "calendar" in summary["amber"]


def test_past_the_end_is_red(tmp_path):
    row, summary = _row(tmp_path, NSECalendar(), datetime(2027, 1, 2, 5, 0, tzinfo=timezone.utc))
    assert row["status"] == "red" and row["days_left"] == -2
    assert "calendar" in summary["red"]


def test_from_json_can_extend_the_official_end(tmp_path):
    p = tmp_path / "cal.json"
    p.write_text('{"official_through": "2027-12-31", "holidays": {"2027-01-26": "Republic Day"}}')
    cal = NSECalendar.from_json(p)
    assert cal.official_through == date(2027, 12, 31) and not cal.is_trading_day(date(2027, 1, 26))
