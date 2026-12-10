"""Bulk intraday bar back-fill over the data-sync queue (fix plan P3-3): one manual `sync_tasks` row per 90-day request,
worked by the sync worker. Resumable (skips what is on disk, fetches only the missing tail or head), retries a retryable
error and stops when the worker's circuit opens, isolates a failing stock, resolves a point-in-time universe to Dhan
ids, and keeps a few requests in flight."""

from __future__ import annotations

import json
import threading
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from algo_dashboard.clock import ReplayClock
from algo_dashboard.data.bars_backfill import Target, run_bars_backfill
from algo_dashboard.data.dhan_client import DhanAPIError, DhanAuthError
from algo_dashboard.data.store import BarStore

IST = timezone(timedelta(hours=5, minutes=30))
START, END = date(2025, 1, 1), date(2025, 6, 30)  # 181 days -> chunks of 90 + 90 + 1


def _rate_limited() -> DhanAPIError:
    """What DhanClient raises once its own short retries on a 429 are used up."""
    inner = DhanAPIError("HTTP 429: DH-904", error_code="DHAN_RATE_LIMIT", http_status=429, retryable=True)
    return DhanAPIError(f"request to /charts/intraday failed after retries: {inner}", error_code="DHAN_UNAVAILABLE",
                        http_status=502, retryable=True, cause=inner)


class FakeIntraday:
    """Two 5-minute bars per weekday; `script` maps a security id to a list of exceptions raised on its next calls."""

    def __init__(self, script=None, auth_fail_after=None):
        self.calls: list[tuple[str, str, str]] = []
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.auth_fail_after = auth_fail_after
        self._lock = threading.Lock()

    def intraday_minute(self, security_id, exchange_segment, instrument, from_date, to_date, interval=5, oi=False):
        with self._lock:
            self.calls.append((security_id, from_date[:10], to_date[:10]))
            if self.auth_fail_after is not None and len(self.calls) > self.auth_fail_after:
                raise DhanAuthError("token expired")
            pending = self.script.get(security_id)
            if pending:
                raise pending.pop(0)
        assert (date.fromisoformat(to_date[:10]) - date.fromisoformat(from_date[:10])).days < 90
        rows, cur = [], date.fromisoformat(from_date[:10])
        while cur <= date.fromisoformat(to_date[:10]):
            if cur.weekday() < 5:
                for m in (0, 5):
                    rows.append(datetime(cur.year, cur.month, cur.day, 9, 15, tzinfo=IST) + timedelta(minutes=m))
            cur += timedelta(days=1)
        idx = pd.DatetimeIndex(rows, name="timestamp")
        return pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 10.0}, index=idx)


@pytest.fixture()
def env(tmp_path):
    clock = ReplayClock(datetime(2026, 12, 8, 13, 0, tzinfo=timezone.utc))
    clock.slept = []  # type: ignore[attr-defined]
    clock.sleep = lambda s: (clock.slept.append(s), clock.advance(timedelta(seconds=s)))  # type: ignore[method-assign]
    return tmp_path, BarStore(tmp_path), clock


def _run(env, client, targets, **kw):
    data_dir, store, clock = env
    args = {"timeframe": "5m", "start": START, "end": END, "clock": clock, "log": lambda *_: None}
    args.update(kw)
    return run_bars_backfill(client, store, data_dir, targets, **args)


def test_fetches_a_new_stock_over_the_whole_window_in_90_day_requests(env):
    _, store, _ = env
    client = FakeIntraday()
    res = _run(env, client, [Target("ABC", "101")])
    assert client.calls == [("101", "2025-01-01", "2025-03-31"), ("101", "2025-04-01", "2025-06-29"),
                            ("101", "2025-06-30", "2025-06-30")]
    bars = store.load("ABC", "5m")
    assert bars.index[0].date() == date(2025, 1, 1) and bars.index[-1].date() == date(2025, 6, 30)
    assert res.symbols == 1 and res.done == 1 and res.requests == 3 and res.stopped is None


def test_a_rerun_skips_covered_stocks_and_fetches_only_the_missing_tail(env):
    _, store, _ = env
    _run(env, FakeIntraday(), [Target("ABC", "101")])
    _run(env, FakeIntraday(), [Target("XYZ", "202")], end=date(2025, 3, 31))  # XYZ stopped part-way
    client = FakeIntraday()
    res = _run(env, client, [Target("ABC", "101"), Target("XYZ", "202")])
    assert client.calls == [("202", "2025-03-31", "2025-06-28"), ("202", "2025-06-29", "2025-06-30")]
    assert store.load("XYZ", "5m").index[-1].date() == date(2025, 6, 30)
    assert res.skipped == 1 and res.done == 2 and res.requests == 2


def test_a_rate_limit_is_retried_on_the_same_request(env):
    _, store, _ = env
    client = FakeIntraday(script={"101": [_rate_limited(), _rate_limited()]})
    res = _run(env, client, [Target("ABC", "101")])
    assert client.calls[:3] == [("101", "2025-01-01", "2025-03-31")] * 3  # the same chunk, asked again
    assert store.load("ABC", "5m").index[-1].date() == date(2025, 6, 30)
    assert res.done == 1 and res.failures == [] and res.stopped is None


def test_a_rate_limit_that_persists_opens_the_circuit_and_stops_the_run(env):
    _, store, _ = env
    client = FakeIntraday(script={"101": [_rate_limited()] * 10})
    res = _run(env, client, [Target("ABC", "101"), Target("XYZ", "202")])
    assert len(client.calls) == 5  # the worker's CIRCUIT_FAILURES
    assert res.stopped == "upstream" and store.load("ABC", "5m") is None


def test_each_request_is_a_done_task_in_the_sync_queue(env):
    from algo_dashboard.db import Database

    data_dir, _, _ = env
    _run(env, FakeIntraday(), [Target("ABC", "101")])
    with Database(data_dir / "algo.db").connection() as conn:
        rows = [tuple(r) for r in conn.execute("SELECT window_start, window_end, state FROM sync_tasks ORDER BY id")]
    assert rows == [("2025-01-01", "2025-03-31", "done"), ("2025-04-01", "2025-06-29", "done"),
                    ("2025-06-30", "2025-06-30", "done")]


def test_an_earlier_from_fetches_the_missing_head(env):
    _run(env, FakeIntraday(), [Target("ABC", "101")], start=date(2025, 4, 1))
    client = FakeIntraday()
    res = _run(env, client, [Target("ABC", "101")])
    assert client.calls == [("101", "2025-01-01", "2025-03-31"), ("101", "2025-04-01", "2025-04-01")]
    assert env[1].load("ABC", "5m").index[0].date() == date(2025, 1, 1) and res.done == 1


def test_a_stock_that_errors_is_skipped_and_reported_the_rest_carry_on(env):
    data_dir, store, _ = env
    client = FakeIntraday(script={"101": [DhanAPIError("HTTP 400: DH-905", retryable=False)]})
    res = _run(env, client, [Target("ABC", "101"), Target("XYZ", "202")])
    assert store.load("XYZ", "5m") is not None and res.done == 1 and res.stopped is None
    report = json.loads(next((data_dir / "logs").glob("bars-backfill-5m-*.json")).read_text())
    assert report["failures"] == res.failures and "ABC" in report["failures"][0] and report["done"] == 1


def test_an_auth_error_stops_the_run_at_once(env):
    res = _run(env, FakeIntraday(auth_fail_after=1), [Target("ABC", "101"), Target("XYZ", "202")])
    assert res.stopped == "auth" and "token" in res.message and res.done == 0


def test_stops_at_the_daily_request_cap_shared_with_the_option_backfill(env):
    data_dir, _, _ = env
    (data_dir / "logs").mkdir()
    (data_dir / "logs" / "fno-backfill-budget.json").write_text(json.dumps({"2026-12-08": 997}))
    client = FakeIntraday()
    res = _run(env, client, [Target("ABC", "101"), Target("XYZ", "202")], max_requests=1_000)
    assert res.stopped == "budget" and res.done == 1 and len(client.calls) == 3
    assert json.loads((data_dir / "logs" / "fno-backfill-budget.json").read_text())["2026-12-08"] == 1_000


def _write_universe_and_instruments(data_dir):
    (data_dir / "universes").mkdir(exist_ok=True)
    (data_dir / "universes" / "u500.csv").write_text(
        "symbol,valid_from,valid_to\n"
        "ABC,2020-01-01,2026-12-04\n"      # member over the window, listed on EQ
        "TTT,2020-01-01,2026-12-04\n"      # trade-for-trade: only on BE
        "GONE,2020-01-01,2023-05-01\n"     # delisted: not in Dhan's list any more
        "DUP,2022-01-01,2026-12-04\n"      # two EQ ids: ambiguous, never guessed
        "OLD,2010-01-01,2019-12-31\n")     # left the index before the window: not wanted
    (data_dir / "instruments").mkdir(exist_ok=True)
    (data_dir / "instruments" / "NSE_EQ.csv").write_text(
        "EXCH_ID,SEGMENT,SECURITY_ID,UNDERLYING_SYMBOL,SERIES\n"
        "NSE,E,101,ABC,EQ\nNSE,E,909,ABC,BL\nNSE,E,303,TTT,BE\nNSE,E,401,DUP,EQ\nNSE,E,402,DUP,EQ\nNSE,D,555,ABC,EQ\n")


def test_resolves_a_point_in_time_universe_to_dhan_ids_and_lists_what_it_cannot(tmp_path):
    from algo_dashboard.data.bars_backfill import universe_targets

    _write_universe_and_instruments(tmp_path)
    targets, unresolved = universe_targets(tmp_path, "u500", date(2021, 12, 1), date(2025, 11, 30))
    assert targets == [Target("ABC", "101"), Target("TTT", "303")]
    assert unresolved == {"DUP": "2 Dhan ids (401, 402)", "GONE": "not in Dhan's NSE_EQ list"}


class SlowIntraday(FakeIntraday):
    """Answers after a short real delay and records how many requests were in flight at once."""

    def __init__(self, delay=0.02, **kw):
        super().__init__(**kw)
        self.delay, self.in_flight, self.max_in_flight = delay, 0, 0

    def intraday_minute(self, *a, **kw):
        import time

        with self._lock:
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            time.sleep(self.delay)
            return super().intraday_minute(*a, **kw)
        finally:
            with self._lock:
                self.in_flight -= 1


def test_workers_keep_several_requests_in_flight_and_every_stock_completes(env):
    _, store, _ = env
    client = SlowIntraday(script={"3": [_rate_limited()]})
    targets = [Target(f"S{i}", str(i)) for i in range(6)]
    res = _run(env, client, targets, workers=3)
    assert client.max_in_flight == 3
    assert res.done == 6 and res.requests == 6 * 3 + 1 and res.failures == []
    for t in targets:
        bars = store.load(t.symbol, "5m")
        assert bars.index[0].date() == date(2025, 1, 1) and bars.index[-1].date() == date(2025, 6, 30)


def test_cli_fetches_a_universe_with_workers_under_the_rate_cap_against_the_fake_dhan(tmp_path, monkeypatch, capsys):
    import argparse

    from algo_dashboard import cli
    from algo_dashboard.config import Settings
    from algo_dashboard.data.dhan_client import DhanClient
    from algo_dashboard.data.rate_limiter import DhanRateLimiter
    from algo_dashboard.testing import FakeDhanServer

    _write_universe_and_instruments(tmp_path)
    settings = Settings(dhan_client_id="1000000001", dhan_access_token="fake-jwt-token", data_dir=tmp_path)
    base = {"universe": "u500", "timeframe": "5m", "from_": "2025-01-01", "to": "2025-04-15", "workers": 3, "rate": 4.0,
            "max_requests": 1_000}
    cli.cmd_bars_backfill(argparse.Namespace(**base, dry_run=True), settings)
    est = json.loads(capsys.readouterr().out)
    assert est["stocks_to_fetch"] == 2 and est["requests"] == 4 and est["already_on_disk"] == 0
    assert est["unresolved"] == {"DUP": "2 Dhan ids (401, 402)"}  # GONE left the index in 2023, before this window
    with pytest.raises(SystemExit, match="rate must be"):  # never faster than Dhan's 5 req/s
        cli.cmd_bars_backfill(argparse.Namespace(**{**base, "rate": 9.0}, dry_run=False), settings)
    with FakeDhanServer() as srv:
        srv.state.faults.enforce_rate_limits = True  # the fake answers 429 above Dhan's 5 req/s
        monkeypatch.setattr(cli, "_client", lambda s: DhanClient("1000000001", "fake-jwt-token", base_url=srv.v2_url,
                                                                 rate_limiter=DhanRateLimiter()))
        cli.cmd_bars_backfill(argparse.Namespace(**base, dry_run=False), settings)
        assert srv.state.rate_limited_responses == 0
    out = capsys.readouterr().out
    assert "5m done: 2/2 stocks (0 already on disk), 4 requests" in out
    assert BarStore(tmp_path).load("TTT", "5m").index[-1].date() == date(2025, 4, 15)
    cli.cmd_bars_backfill(argparse.Namespace(**base, dry_run=True), settings)
    assert json.loads(capsys.readouterr().out)["stocks_to_fetch"] == 0
