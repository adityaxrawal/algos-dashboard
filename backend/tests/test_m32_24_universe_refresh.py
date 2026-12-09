"""M32.24 — the 08:45 universe refresh: rebalance day (join -> subscribe + backfill, leave -> unsubscribe), a rename
keeps history (files, catalog generation, raw rows of the old name), the capture window and the off switch."""

from __future__ import annotations

from datetime import date, datetime, time

import pandas as pd
import pytest

from algo_dashboard.clock import IST, ReplayClock
from algo_dashboard.data import curate, renames
from algo_dashboard.data.catalog import refresh
from algo_dashboard.data.raw_store import RawStore
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import Database
from algo_dashboard.services import data_sync_config
from algo_dashboard.services.live_capture import CaptureSupervisor

DAY = date(2026, 12, 9)


def _ist(hh, mm, day=DAY):
    return datetime.combine(day, time(hh, mm), tzinfo=IST)


class StubFeed:
    def __init__(self, items, on_packet, on_event):
        self.items, self.started, self.stopped, self.diffs = list(items), False, False, []

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def set_instruments(self, items):
        old, new = set(self.items), list(items)
        d = {"subscribe": len([i for i in new if i not in old]), "unsubscribe": len([i for i in self.items if i not in set(new)])}
        self.items = new
        self.diffs.append(d)
        return d


def _master(tmp, rows):
    (tmp / "instruments").mkdir(exist_ok=True)
    (tmp / "instruments" / "NSE_EQ.csv").write_text(
        "exch_id,segment,security_id,underlying_symbol,series\n" + "".join(f"NSE,E,{sid},{sym},EQ\n" for sym, sid in rows))


def _bars(days):
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in days]).tz_localize("Asia/Kolkata")
    return pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1}, index=idx)


@pytest.fixture
def env(tmp_path):
    _master(tmp_path, [("AAA", "1"), ("BBB", "2"), ("CCC", "3")])
    (tmp_path / "universes").mkdir()
    (tmp_path / "universes" / "u.csv").write_text(
        "symbol,valid_from,valid_to\nAAA,2020-01-01,9999-12-31\nBBB,2020-01-01,2026-12-08\nCCC,2026-12-09,9999-12-31\n")
    db = Database(tmp_path / "algo.db")
    data_sync_config.put(db, {"live_capture": True, "live_universe": "u", "timeframes": ["daily"]})
    clock = ReplayClock(_ist(8, 0))
    feeds = []

    def factory(items, on_packet, on_event):
        f = StubFeed(items, on_packet, on_event)
        feeds.append(f)
        return f

    sup = CaptureSupervisor(db, tmp_path, feed_factory=factory, clock=clock)
    return tmp_path, db, clock, sup, feeds


def test_capture_window_and_switch(env):
    _, db, clock, sup, feeds = env
    assert sup.tick() == "waiting"
    clock.set_time(_ist(8, 45))
    assert sup.tick() == "running" and feeds[0].started
    assert ("NSE_EQ", "3") in feeds[0].items and ("NSE_EQ", "2") not in feeds[0].items  # CCC joined, BBB left
    assert sup.tick() == "running" and len(feeds) == 1  # idempotent
    clock.set_time(_ist(15, 36))
    assert sup.tick() == "after_close" and feeds[0].stopped and sup.capture is None
    data_sync_config.put(db, {"live_capture": False})
    clock.set_time(_ist(9, 30, date(2026, 12, 10)))
    assert sup.tick() == "off" and len(feeds) == 1
    data_sync_config.put(db, {"live_capture": True})
    clock.set_time(_ist(10, 0, date(2026, 12, 12)))  # a Saturday
    assert sup.tick() == "closed"


def test_rebalance_day_resubscribes_and_queues_a_backfill_for_the_new_member(env):
    _, db, clock, sup, feeds = env
    clock.set_time(_ist(8, 45, date(2026, 12, 8)))  # BBB still a member, CCC not yet
    assert sup.tick() == "running"
    assert ("NSE_EQ", "2") in feeds[0].items and ("NSE_EQ", "3") not in feeds[0].items
    clock.set_time(_ist(15, 40, date(2026, 12, 8)))
    sup.tick()
    clock.set_time(_ist(8, 46))  # rebalance day
    assert sup.tick() == "running"
    assert ("NSE_EQ", "3") in feeds[1].items and ("NSE_EQ", "2") not in feeds[1].items
    with db.connection() as conn:
        rows = {(r["symbol"], r["kind"]) for r in conn.execute("SELECT symbol, kind FROM sync_tasks")}
    assert ("CCC", "backfill") in rows
    assert sup.last_refresh["day"] == "2026-12-09"


def test_refresh_mid_day_sends_a_diff_to_the_running_feed(env):
    tmp, db, clock, sup, feeds = env
    clock.set_time(_ist(9, 0))
    sup.tick()
    (tmp / "universes" / "u.csv").write_text("symbol,valid_from,valid_to\nAAA,2020-01-01,9999-12-31\n")
    rep = sup.daily_refresh(DAY, data_sync_config.get(db))
    assert rep["unsubscribe"] == 1 and feeds[0].diffs == [{"subscribe": 0, "unsubscribe": 1}]


def test_a_rename_keeps_history(env):
    tmp, db, clock, sup, feeds = env
    BarStore(tmp).save("AAA", _bars(["2026-12-01", "2026-12-02"]), "daily", raw=False)
    RawStore(tmp).write_bars("daily", "AAA", _bars(["2026-12-03"]), security_id="1", kind="increment")
    legacy = tmp / "raw" / "legacy" / "bars_daily"
    legacy.mkdir(parents=True)
    BarStore(tmp).load("AAA", "daily").to_parquet(legacy / "AAA.parquet")
    refresh(db, tmp)
    with db.connection() as conn:
        gen = conn.execute("SELECT generation FROM bar_series WHERE security_id = '1'").fetchone()[0]

    def new_master():
        _master(tmp, [("AAANEW", "1"), ("BBB", "2"), ("CCC", "3")])

    sup.refresh_master = new_master
    (tmp / "universes" / "u.csv").write_text("symbol,valid_from,valid_to\nAAANEW,2020-01-01,9999-12-31\n")
    clock.set_time(_ist(8, 45))
    sup.tick()
    assert sup.last_refresh["renames"][0]["moved"] == ["daily"]
    assert not (tmp / "daily" / "AAA.parquet").exists() and (tmp / "daily" / "AAANEW.parquet").exists()
    with db.connection() as conn:
        row = conn.execute("SELECT symbol, generation FROM bar_series WHERE security_id = '1'").fetchone()
    assert tuple(row) == ("AAANEW", gen)
    assert renames.aliases(tmp, "AAANEW") == ["AAA"]
    frame, rep = curate.build(tmp, "AAANEW", "daily")
    assert rep["base"] == "legacy" and len(frame) == 3  # legacy + the raw row written under the old name
    assert ("NSE_EQ", "1") in feeds[0].items


def test_rename_chain_and_detect():
    assert renames.detect({"A": ("1", "NSE_EQ"), "X": ("9", "IDX_I")}, {"B": ("1", "NSE_EQ"), "Y": ("9", "IDX_I")}) == [
        ("1", "A", "B")]


def test_feed_errors_never_carry_the_token():
    from algo_dashboard.data.dhan_feed import redact

    assert "s3cret" not in redact("InvalidURI: wss://x/?version=2&token=s3cret&clientId=1")
    assert "eyJ" not in redact("bad eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop")
