"""M32.16 — the sync extends the 1-min index-option cache (NIFTY + BANKNIFTY ATM±N x CE/PE) with the same layout and
`_missing.json` as `algod fno-backfill`: after the near expiry by default, the same day when `fno_same_day` is on. It only
extends an existing cache (the first fill is the owner's M25 command) and stops cleanly when the budget runs out."""

from __future__ import annotations

from datetime import date, datetime

from algo_dashboard.clock import IST, ReplayClock
from algo_dashboard.data.dhan_budget import BudgetExhausted
from algo_dashboard.data.fno_data import MissingLedger, cache_key
from algo_dashboard.data.fno_reference import FnoReference
from algo_dashboard.data.layout import DataLayout
from algo_dashboard.db import Database
from algo_dashboard.services import data_sync as ds
from algo_dashboard.services import data_sync_config


class FakeRolling:
    def __init__(self, error=None):
        self.calls, self.error = [], error

    def rolling_option(self, **kw):
        self.calls.append(kw)
        if self.error is not None:
            raise self.error
        return {"data": {}}  # empty: recorded in the ledger


def _seed(tmp, und, day):
    cache = DataLayout(tmp).fno()
    cache.mkdir(parents=True, exist_ok=True)
    (cache / cache_key(und, "WEEK", 1, 0, "CE", day, 1)).write_bytes(b"x")


def _run(tmp, now, client, **cfg):
    db = Database(tmp / "algo.db")
    conf = {**data_sync_config.defaults(), **cfg}
    return ds.fno_extend(tmp, FnoReference(db), client, ReplayClock(now), conf, offsets=1)


def test_extends_after_the_near_expiry_only(tmp_path):
    _seed(tmp_path, "NIFTY", date(2026, 12, 1))
    client = FakeRolling()
    rep = _run(tmp_path, datetime(2026, 12, 10, 9, 0, tzinfo=IST), client)
    days = sorted({c["from_date"] for c in client.calls})
    assert days == ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"]  # expiry 12-08
    assert len(client.calls) == 6 * 6 - 1  # 3 strikes x CE/PE per session, minus the one file already there
    assert rep["NIFTY"]["end"] == "2026-12-08" and rep["BANKNIFTY"]["skipped"] == "no_cache"
    assert MissingLedger(DataLayout(tmp_path).fno()).has(cache_key("NIFTY", "WEEK", 1, 1, "PE", date(2026, 12, 8), 1))


def test_same_day_when_switched_on(tmp_path):
    _seed(tmp_path, "NIFTY", date(2026, 12, 8))
    client = FakeRolling()
    rep = _run(tmp_path, datetime(2026, 12, 9, 20, 0, tzinfo=IST), client, fno_same_day=True)
    assert rep["NIFTY"]["end"] == "2026-12-09"
    assert sorted({c["from_date"] for c in client.calls}) == ["2026-12-08", "2026-12-09"]


def test_nothing_due_asks_nothing(tmp_path):
    _seed(tmp_path, "NIFTY", date(2026, 12, 8))
    client2 = FakeRolling()
    for d in ("2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"):
        for off in (-1, 0, 1):
            for t in ("CE", "PE"):
                p = DataLayout(tmp_path).fno() / cache_key("NIFTY", "WEEK", 1, off, t, date.fromisoformat(d), 1)
                p.write_bytes(b"x")
    rep = _run(tmp_path, datetime(2026, 12, 10, 9, 0, tzinfo=IST), client2)
    assert client2.calls == [] and rep["NIFTY"]["requests"] == 0


def test_budget_exhaustion_stops_cleanly(tmp_path):
    _seed(tmp_path, "NIFTY", date(2026, 12, 1))
    client = FakeRolling(error=BudgetExhausted("sync", 15000, 15000))
    rep = _run(tmp_path, datetime(2026, 12, 10, 9, 0, tzinfo=IST), client)
    assert rep["NIFTY"]["stopped"] == "daily-cap" and len(client.calls) == 1
