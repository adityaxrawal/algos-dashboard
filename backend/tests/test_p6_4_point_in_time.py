"""Fix plan P6-4 — point-in-time properties. For many random simulated clocks, a backtest-facing read never returns a row
that was not yet available at that clock: NSE archive rows (`available_at`) and raw Dhan bars (`fetched_at`).
Seeded random trials (no extra dependency); each trial is an independent clock and an independent data history."""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from algo_dashboard.data import nse_archives as na
from algo_dashboard.data.raw_store import RawStore
from algo_dashboard.db import Database

TRIALS = 40
START = date(2026, 1, 1)


def _bars():
    idx = pd.DatetimeIndex(pd.to_datetime(["2026-01-02 03:45"], utc=True))
    return pd.DataFrame({"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10}, index=idx)


def test_nse_archive_never_returns_a_row_published_after_the_clock(tmp_path):
    rng = random.Random(20261210)
    arch = na.NSEArchive(tmp_path, Database(tmp_path / "algo.db"), delay_s=0)
    days = [START + timedelta(days=i) for i in range(60) if (START + timedelta(days=i)).weekday() < 5]
    for d in days:
        arch._write_parsed("participant_oi", d, pd.DataFrame({"client_type": ["TOTAL"]}))
    for _ in range(TRIALS):
        clock = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=rng.randrange(0, 60 * 24 * 90))
        rows = arch.load("participant_oi", START, START + timedelta(days=90), as_of=clock)
        assert (rows["available_at"] <= pd.Timestamp(clock)).all(), clock
        expect = sum(1 for d in days if na.available_at("participant_oi", d) <= clock)
        assert len(rows) == expect, clock  # and nothing that was available is withheld


def test_raw_bars_never_return_a_response_fetched_after_the_clock(tmp_path):
    rng = random.Random(7)
    raw = RawStore(tmp_path)
    base = datetime(2026, 3, 1, tzinfo=timezone.utc)
    fetched = []
    for i in range(30):
        at = base + timedelta(hours=rng.randrange(1, 24 * 60))
        raw.write_bars("daily", "AAA", _bars(), security_id="1", fetched_at=at, request_id=f"r{i}")
        fetched.append(at)
    for _ in range(TRIALS):
        clock = base + timedelta(hours=rng.randrange(0, 24 * 62))
        got = raw.read_bars("daily", "AAA", as_of=clock.isoformat().replace("+00:00", "Z"))
        assert len(got) == sum(1 for at in fetched if at <= clock), clock
        assert all(pd.Timestamp(t) <= pd.Timestamp(clock) for t in got["fetched_at"]), clock
