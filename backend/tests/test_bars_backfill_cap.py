"""Fix plan P2-9: with several workers, `--max-requests` is never exceeded (a worker reserves its request under the
lock before sending it; before, every worker checked the cap before any in-flight request was counted)."""

from __future__ import annotations

import time
from datetime import date, datetime, timezone

from algo_dashboard.clock import ReplayClock
from algo_dashboard.data.bars_backfill import Target, run_bars_backfill
from algo_dashboard.data.store import BarStore
from algo_dashboard.testing.fake_sources import FakeDhan


class Slow(FakeDhan):
    def intraday_minute(self, *a, **kw):
        out = super().intraday_minute(*a, **kw)
        time.sleep(0.05)
        return out


def test_three_workers_send_exactly_the_cap(tmp_path):
    client = Slow()
    res = run_bars_backfill(client, BarStore(tmp_path), tmp_path, [Target(s, str(i)) for i, s in enumerate("ABCDEF")],
                            timeframe="5m", start=date(2026, 11, 2), end=date(2026, 11, 27), workers=3, max_requests=2,
                            clock=ReplayClock(datetime(2026, 12, 8, 13, 0, tzinfo=timezone.utc)), log=lambda *_: None)
    assert len(client.calls) == 2 and res.requests == 2 and res.stopped == "budget"
