"""M32.23 — capture (fake feed -> builder -> live.db) and the gap fill: start at 11:00 fills 09:15 -> 11:00; a drop
10:30 -> 10:40 fills that window; with `intraday_gap_fill` off nothing is fetched and the gap stays visible."""

from __future__ import annotations

from datetime import date, datetime, time, timezone

import pandas as pd
import pytest

from algo_dashboard.clock import IST, ReplayClock
from algo_dashboard.data.dhan_feed import DhanFeed
from algo_dashboard.data.live_store import LiveStore
from algo_dashboard.db import Database
from algo_dashboard.services import data_sync_config
from algo_dashboard.services.live_capture import LiveCapture, instruments_for
from algo_dashboard.testing.fake_dhan_feed import FakeDhanFeed

DAY = date(2026, 12, 9)


def _ist(hh, mm, ss=0):
    return datetime.combine(DAY, time(hh, mm, ss), tzinfo=IST)


def _ltt(hh, mm, ss=0):
    return int(datetime.combine(DAY, time(hh, mm, ss), tzinfo=timezone.utc).timestamp())


class Intraday:
    def __init__(self):
        self.calls = []

    def intraday_minute(self, sid, seg, inst, frm, to, interval=1):
        self.calls.append((sid, seg, inst, frm, to, interval))
        start, end = pd.Timestamp(frm), pd.Timestamp(to)
        idx = pd.date_range(start, end, freq="1min")  # naive IST, like the client
        return pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 7}, index=idx)


def _capture(tmp_path, fake, now, *, gap_fill, instruments=(("NSE_EQ", "1"),), client=None):
    db = Database(tmp_path / "algo.db")
    cfg = {**data_sync_config.defaults(), "intraday_gap_fill": gap_fill}

    def feed_factory(items, on_packet, on_event):
        return DhanFeed(fake.url, items, on_packet=on_packet, on_event=on_event, backoff_start=0.05, backoff_max=0.1)

    clock = ReplayClock(now)
    cap = LiveCapture(db, tmp_path, cfg, feed_factory=feed_factory, day=DAY, instruments=list(instruments),
                      client_factory=(lambda: client) if client else None, clock=clock)
    return cap, clock


@pytest.fixture
def fake():
    with FakeDhanFeed(ping_every=None, max_connects_per_min=1000) as f:
        yield f


def test_feed_to_live_db(fake, tmp_path):
    cap, _ = _capture(tmp_path, fake, _ist(9, 0), gap_fill=False)
    cap.start()
    try:
        assert fake.wait_for(lambda: fake.subscribed())
        fake.push_quote("1", ltp=100.0, ltt=_ltt(9, 10), volume=0)       # pre-open snapshot: baseline
        fake.push_quote("1", ltp=101.0, ltt=_ltt(9, 15, 5), volume=40)
        fake.push_quote("1", ltp=102.0, ltt=_ltt(9, 15, 30), volume=90)
        fake.push_quote("1", ltp=101.5, ltt=_ltt(9, 16, 4), volume=100)  # finalises 09:15 (>= 09:16:03)
        store = LiveStore(tmp_path / "state" / "live.db")
        assert fake.wait_for(lambda: len(store.read("1", _ist(9, 0), _ist(10, 0))) == 1)
        bar = store.read("1", _ist(9, 0), _ist(10, 0)).iloc[0]
        assert (bar["open"], bar["high"], bar["close"], bar["volume"], bar["source"]) == (101.0, 102.0, 102.0, 90, "ws")
        assert not cap.live_flushed(DAY)
        cap.tick(_ist(15, 31, 5))
        assert len(store.read("1", _ist(9, 0), _ist(16, 0))) == 2 and cap.live_flushed(DAY)
        assert cap.live_flushed(date(2026, 12, 8))  # not this capture's day: nothing to wait for
    finally:
        cap.stop()


def test_start_mid_session_fills_from_the_open(fake, tmp_path):
    client = Intraday()
    cap, _ = _capture(tmp_path, fake, _ist(11, 0, 20), gap_fill=True, client=client,
                      instruments=(("NSE_EQ", "1"), ("IDX_I", "13")))
    cap.start()
    try:
        assert fake.wait_for(lambda: cap.fills and "bars" in cap.fills[-1], timeout=5)
        assert [(c[0], c[2], c[3], c[4]) for c in client.calls] == [
            ("1", "EQUITY", "2026-12-09 09:15:00", "2026-12-09 11:00:00"),
            ("13", "INDEX", "2026-12-09 09:15:00", "2026-12-09 11:00:00")]
        live = LiveStore(tmp_path / "state" / "live.db").read("1", _ist(9, 0), _ist(12, 0))
        assert len(live) == 105 and set(live["source"]) == {"intraday_fetch"}  # 09:15..10:59, completed minutes only
        assert live.index.max() == pd.Timestamp(_ist(10, 59)).tz_convert("UTC")
    finally:
        cap.stop()


def test_a_drop_fills_the_dropped_window(fake, tmp_path):
    client = Intraday()
    cap, clock = _capture(tmp_path, fake, _ist(9, 0), gap_fill=True, client=client)
    cap.start()
    try:
        assert fake.wait_for(lambda: cap.connected_once and fake.subscribed())
        fake.push_quote("1", ltp=100.0, ltt=_ltt(9, 10), volume=0)
        clock.set_time(_ist(10, 31, 10))
        fake.push_quote("1", ltp=100.0, ltt=_ltt(10, 29, 50), volume=10)
        fake.push_quote("1", ltp=100.0, ltt=_ltt(10, 31, 10), volume=20)  # finalises 10:29
        assert fake.wait_for(lambda: cap.last_bar_minute == _ist(10, 29))
        fake.drop()
        assert fake.wait_for(lambda: cap.down_since is not None)
        clock.set_time(_ist(10, 40, 30))
        assert fake.wait_for(lambda: any(f["why"] == "reconnect" and "bars" in f for f in cap.fills), timeout=5)
        call = [c for c in client.calls][-1]
        assert (call[3], call[4]) == ("2026-12-09 10:30:00", "2026-12-09 10:40:00")
    finally:
        cap.stop()


def test_gap_fill_off_fetches_nothing(fake, tmp_path):
    client = Intraday()
    cap, _ = _capture(tmp_path, fake, _ist(11, 0), gap_fill=False, client=client)
    cap.start()
    try:
        assert fake.wait_for(lambda: cap.fills)
        assert client.calls == [] and cap.fills[0]["skipped"] == "intraday_gap_fill is off"
    finally:
        cap.stop()


def test_instruments_come_from_the_sync_targets(tmp_path):
    (tmp_path / "instruments").mkdir()
    (tmp_path / "instruments" / "NSE_EQ.csv").write_text(
        "exch_id,segment,security_id,underlying_symbol,series\nNSE,E,2885,RELIANCE,EQ\n")
    (tmp_path / "universes").mkdir()
    (tmp_path / "universes" / "u.csv").write_text("symbol,valid_from,valid_to\nRELIANCE,2020-01-01,9999-12-31\n")
    got = instruments_for(Database(tmp_path / "algo.db"), tmp_path, {**data_sync_config.defaults(), "live_universe": "u"}, DAY)
    assert ("NSE_EQ", "2885") in got and ("IDX_I", "13") in got and ("IDX_I", "21") in got
