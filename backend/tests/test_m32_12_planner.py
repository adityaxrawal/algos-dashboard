"""M32.12 — the sync planner: a deterministic task list from the catalog and the calendar.

Per series the gap is (last official bar, last official session]; the fetch window re-reads the last stored session
(overlap). Last official session = today once the EOD-ready time has passed, else the previous trading day. Priority:
deployed symbols -> indices -> live-universe 1-min/5-min -> daily -> rest. NSE-built series are skipped; new
full-history backfills are capped per day; planning twice queues nothing twice."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from algo_dashboard.clock import IST, utc_iso
from algo_dashboard.data.calendar import NSECalendar
from algo_dashboard.db import Database
from algo_dashboard.services import data_sync as ds
from algo_dashboard.services import data_sync_config

CAL = NSECalendar()


def _ts(d: str, hhmm: str = "00:00") -> str:
    """A bar stamp in UTC text: daily bars sit at IST midnight, intraday at the bar's IST time."""
    return utc_iso(datetime.fromisoformat(f"{d}T{hhmm}").replace(tzinfo=IST))


def _series(sid, sym, tf, last, seg="NSE_EQ", source="dhan"):
    return ds.Series(security_id=sid, symbol=sym, segment=seg, tf=tf, source=source, last_ts=last)


def _plan(now, series, targets=None, started=0, **cfg):
    conf = {**data_sync_config.defaults(), **cfg}
    return ds.plan(now=now.replace(tzinfo=IST), calendar=CAL, config=conf, series=series, targets=targets or {},
                   backfills_started_today=started)


@pytest.mark.parametrize(("now", "last", "window"), [
    (datetime(2026, 12, 9, 8, 0), "2026-12-07", ("2026-12-07", "2026-12-08")),   # before the open: through Tue
    (datetime(2026, 12, 9, 11, 0), "2026-12-08", None),                          # mid-session, Tue stored: current
    (datetime(2026, 12, 9, 15, 45), "2026-12-08", None),                         # after the close, before EOD-ready
    (datetime(2026, 12, 9, 20, 0), "2026-12-08", ("2026-12-08", "2026-12-09")),  # evening: today is official
    (datetime(2026, 12, 28, 9, 0), "2026-12-24", None),                          # Mon after Christmas + weekend
    (datetime(2026, 12, 28, 20, 0), "2026-12-24", ("2026-12-24", "2026-12-28")),
    (datetime(2026, 12, 9, 20, 0), "2026-09-01", ("2026-09-01", "2026-12-09")),  # 100 days away: one window
    (datetime(2026, 12, 25, 20, 0), "2026-12-23", ("2026-12-23", "2026-12-24")), # on a holiday
])
def test_window_from_the_last_stored_session_to_the_last_official_one(now, last, window):
    tasks = _plan(now, [_series("2885", "RELIANCE", "daily", _ts(last))])
    got = [(t.window_start, t.window_end) for t in tasks]
    assert got == ([window] if window else [])
    if window:
        assert tasks[0].kind == "increment"


def test_intraday_last_bar_counts_by_its_ist_session():
    now = datetime(2026, 12, 9, 20, 0)
    tasks = _plan(now, [_series("2885", "RELIANCE", "5m", _ts("2026-12-08", "15:25"))])
    assert [(t.window_start, t.window_end) for t in tasks] == [("2026-12-08", "2026-12-09")]


def test_priority_order_and_nse_built_series_skipped():
    now = datetime(2026, 12, 9, 20, 0)
    last = _ts("2026-12-08")
    series = [
        _series("1", "AAA", "daily", last), _series("1", "AAA", "5m", last), _series("1", "AAA", "1m", last),
        _series("2", "BBB", "daily", last), _series("2", "BBB", "1m", last),
        _series("13", "NIFTY", "daily", last, seg="IDX_I"),
        _series("3", "OLD", "daily", last),                       # catalogued but not in any target: rest
        _series("NSE:GONE", "GONE", "daily", last, source="nse"),  # NSE-built delisted name: never from Dhan
        _series("4", "ODD", "15m", last),                          # a timeframe the sync does not keep current
    ]
    targets = {"1": ds.Target("AAA", "NSE_EQ", "live"), "2": ds.Target("BBB", "NSE_EQ", "deployed"),
               "13": ds.Target("NIFTY", "IDX_I", "index")}
    order = [(t.symbol, t.tf) for t in _plan(now, series, targets, backfill_cap=0)]  # increments only
    assert order == [("BBB", "daily"), ("BBB", "1m"), ("NIFTY", "daily"), ("AAA", "5m"), ("AAA", "1m"),
                     ("AAA", "daily"), ("OLD", "daily")]


def test_new_series_backfill_is_capped_per_day():
    now = datetime(2026, 12, 9, 20, 0)
    targets = {str(i): ds.Target(f"S{i:02d}", "NSE_EQ", "live") for i in range(10)}
    tasks = _plan(now, [], targets, started=2, backfill_cap=5, timeframes=["daily"])
    assert [t.symbol for t in tasks] == ["S00", "S01", "S02"]  # 5 per day, 2 already started today
    assert all(t.kind == "backfill" and t.window_end == "2026-12-09" for t in tasks)
    assert tasks[0].window_start == ds.DAILY_HISTORY_START.isoformat()
    intraday = _plan(now, [], {"1": ds.Target("X", "NSE_EQ", "live")}, timeframes=["1m"])
    assert intraday[0].window_start == "2021-12-10"  # Dhan serves 5 years of minute bars


def test_the_plan_is_deterministic():
    now = datetime(2026, 12, 9, 20, 0)
    series = [_series(str(i), f"S{i}", tf, _ts("2026-12-01")) for i in range(30) for tf in ("daily", "5m", "1m")]
    targets = {str(i): ds.Target(f"S{i}", "NSE_EQ", "live" if i % 2 else "index") for i in range(30)}
    assert _plan(now, series, targets) == _plan(now, list(reversed(series)), dict(reversed(list(targets.items()))))


def test_enqueue_twice_queues_nothing_twice_and_widens_an_older_queued_task(tmp_path):
    db = Database(tmp_path / "algo.db")
    t1 = ds.PlannedTask(priority=40, tf_rank=0, symbol="A", security_id="1", segment="NSE_EQ", tf="daily",
                        window_start="2026-12-07", window_end="2026-12-08", kind="increment")
    assert ds.enqueue(db, [t1]) == 1
    assert ds.enqueue(db, [t1]) == 0
    t2 = ds.PlannedTask(priority=40, tf_rank=0, symbol="A", security_id="1", segment="NSE_EQ", tf="daily",
                        window_start="2026-12-08", window_end="2026-12-09", kind="increment")
    assert ds.enqueue(db, [t2]) == 1
    with db.connection() as conn:
        rows = [dict(r) for r in conn.execute("SELECT window_start, window_end, state FROM sync_tasks ORDER BY id")]
    assert rows == [{"window_start": "2026-12-07", "window_end": "2026-12-08", "state": "cancelled"},
                    {"window_start": "2026-12-07", "window_end": "2026-12-09", "state": "queued"}]


def test_a_leased_task_is_left_alone(tmp_path):
    db = Database(tmp_path / "algo.db")
    t1 = ds.PlannedTask(priority=40, tf_rank=0, symbol="A", security_id="1", segment="NSE_EQ", tf="daily",
                        window_start="2026-12-07", window_end="2026-12-08", kind="increment")
    ds.enqueue(db, [t1])
    with db.transaction() as conn:
        conn.execute("UPDATE sync_tasks SET state = 'leased'")
    t2 = ds.PlannedTask(**{**t1.__dict__, "window_end": "2026-12-09"})
    assert ds.enqueue(db, [t2]) == 0


def test_targets_from_universe_indices_and_deployments(tmp_path):
    (tmp_path / "instruments").mkdir()
    (tmp_path / "instruments" / "NSE_EQ.csv").write_text(
        "exch_id,segment,security_id,underlying_symbol,series\nNSE,E,2885,RELIANCE,EQ\nNSE,E,11536,TCS,EQ\nNSE,E,1594,INFY,EQ\n")
    (tmp_path / "universes").mkdir()
    (tmp_path / "universes" / "u-pit.csv").write_text("symbol,valid_from,valid_to\nRELIANCE,2020-01-01,9999-12-31\nTCS,2020-01-01,2026-06-30\n")
    db = Database(tmp_path / "algo.db")
    with db.transaction() as conn:
        conn.execute("INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, "
                     "created_at, updated_at) VALUES ('d1', 's', 'paper', 'running', ?, '{}', '1', 'x', 'x')",
                     ('{"instrument_ids": ["NSE_EQ|INFY|EQUITY|1594|||"]}',))
    tg = ds.targets(db, tmp_path, {**data_sync_config.defaults(), "live_universe": "u-pit"}, date(2026, 12, 9))
    assert tg["2885"] == ds.Target("RELIANCE", "NSE_EQ", "live")
    assert "11536" not in tg  # left the universe before today
    assert tg["1594"] == ds.Target("INFY", "NSE_EQ", "deployed")
    assert tg["13"] == ds.Target("NIFTY", "IDX_I", "index")
