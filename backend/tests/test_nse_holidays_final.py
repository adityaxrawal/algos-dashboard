"""Fix plan P1-5 (audit A7): a 404 on a weekday the NSE calendar lists as a holiday is final (`no_session`), so a
full-range rerun does not ask for it again; any other 404 stays `not_published` and is retried."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from algo_dashboard import cli
from algo_dashboard.clock import SimulatedClock
from algo_dashboard.data import nse_archives as na
from algo_dashboard.db import Database

HOLIDAY = date(2026, 1, 26)  # Republic Day, a Monday
REGULAR = date(2026, 1, 27)
OLD = date(2005, 8, 15)  # Independence Day 2005: before the calendar's holiday table


class NotFound:
    def __init__(self):
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        return 404, b"<html>not found</html>"


@pytest.fixture()
def arc(tmp_path):
    site = NotFound()
    archive = na.NSEArchive(tmp_path, Database(tmp_path / "algo.db"), fetcher=site,
                            clock=SimulatedClock(datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc)), delay_s=0)
    return archive, site


def test_a_404_on_a_calendar_holiday_is_final(arc):
    archive, site = arc
    assert archive.ingest("bhavcopy", HOLIDAY).status == "no_session"
    assert archive.ingest_range("bhavcopy", HOLIDAY, HOLIDAY)[0].status == "no_session"
    assert len(site.calls) == 1


def test_a_404_on_a_regular_weekday_is_retried(arc):
    archive, site = arc
    assert archive.ingest("bhavcopy", REGULAR).status == "not_published"
    archive.ingest("bhavcopy", REGULAR)
    assert len(site.calls) == 2


def test_a_404_before_the_calendar_range_is_not_final(arc):
    archive, _ = arc
    assert archive.ingest("bhavcopy", OLD).status == "not_published"


def test_recheck_missing_asks_for_a_holiday_again(arc):
    archive, site = arc
    archive.ingest("bhavcopy", HOLIDAY)
    archive.ingest_range("bhavcopy", HOLIDAY, HOLIDAY, recheck_missing=True)
    assert len(site.calls) == 2


def test_nse_fetch_has_recheck_missing(tmp_path, monkeypatch):
    seen = {}

    class Arc:
        def ingest_range(self, dataset, start, end, force=False, recheck_missing=False):
            seen["recheck"] = recheck_missing
            return []

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_nse_archive", lambda s: Arc())
    cli.main(["nse-fetch", "bhavcopy", "--from", "2026-01-26", "--to", "2026-01-26", "--recheck-missing"])
    assert seen == {"recheck": True}
