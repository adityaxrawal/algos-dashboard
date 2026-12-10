"""M25.2 — bulk option back-fill: every session x offset x type into the cache backtests read; resumable, capped, honest."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from algo_dashboard.clock import ReplayClock
from algo_dashboard.data.dhan_client import DhanAPIError, DhanAuthError
from algo_dashboard.data.fno_backfill import pending_requests, run_backfill
from algo_dashboard.data.fno_data import FnoDataService, MissingLedger, cache_key
from algo_dashboard.data.fno_reference import FnoReference
from algo_dashboard.db import Database

IST = timezone(timedelta(hours=5, minutes=30))
# Wed 4, Thu 5, Fri 6 Dec 2024: three NIFTY sessions (5 Dec is a weekly expiry); BANKNIFTY is monthly-only by then.
START, END = date(2024, 12, 4), date(2024, 12, 6)
OFFSETS = 1  # ATM-1..ATM+1 -> 3 offsets x 2 types = 6 requests per session


class FakeRolling:
    def __init__(self, empty=(), fail=(), auth_fail_after=None, auth_message="token expired"):
        self.calls: list[tuple] = []
        self.auth_message = auth_message
        self.empty, self.fail, self.auth_fail_after = set(empty), set(fail), auth_fail_after

    def rolling_option(self, security_id, exchange_segment, instrument, from_date, to_date, interval=5, expiry_flag="WEEK",
                       expiry_code=1, strike="ATM", drv_option_type="CALL", required_data=None):
        self.calls.append((from_date, expiry_flag, strike, drv_option_type, interval))
        if self.auth_fail_after is not None and len(self.calls) > self.auth_fail_after:
            raise DhanAuthError(self.auth_message)
        if (from_date, strike, drv_option_type) in self.fail:
            raise DhanAPIError("HTTP 500")
        key = "ce" if drv_option_type == "CALL" else "pe"
        if (from_date, strike, drv_option_type) in self.empty:
            return {"data": {"ce": None, "pe": None}}
        d = date.fromisoformat(from_date)
        t0 = datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST)
        leg = {"open": [100.0, 101.0], "high": [102.0, 103.0], "low": [99.0, 100.0], "close": [101.0, 102.0],
               "volume": [10.0, 20.0], "oi": [5.0, 5.0], "iv": [14.0, 14.0], "spot": [24_500.0, 24_510.0],
               "strike": [24_500.0, 24_500.0], "timestamp": [t0.timestamp(), (t0 + timedelta(minutes=1)).timestamp()]}
        return {"data": {key: leg}}


@pytest.fixture()
def env(tmp_path):
    ref = FnoReference(Database(tmp_path / "algo.db"))
    clock = ReplayClock(datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc))
    return tmp_path, ref, clock


def _run(env, client, **kw):
    data_dir, ref, clock = env
    args = {"underlying": "NIFTY", "security_id": "13", "start": START, "end": END, "offsets": OFFSETS, "interval": 1,
            "max_requests": 1_000, "clock": clock, "log": lambda *_: None}
    args.update(kw)
    return run_backfill(client, ref, data_dir, **args)


def test_fetches_every_session_offset_and_type_into_the_backtest_cache(env):
    data_dir, ref, _ = env
    client = FakeRolling()
    res = _run(env, client)
    assert len(client.calls) == 3 * 6 and res.written == 18 and res.stopped is None and res.resume_from is None
    assert {c[1] for c in client.calls} == {"WEEK"} and {c[4] for c in client.calls} == {1}
    assert {c[2] for c in client.calls} == {"ATM-1", "ATM", "ATM+1"}
    path = data_dir / "fno" / cache_key("NIFTY", "WEEK", 1, -1, "PE", date(2024, 12, 5), 1)
    assert path.exists() and len(pd.read_parquet(path)) == 2
    # the backtest service reads the same files and makes no call
    svc = FnoDataService(client, data_dir, ref)
    before = len(client.calls)
    data = svc.option_contracts(underlying="NIFTY", security_id="13", segment="NSE_FNO", instrument="OPTIDX", start=START,
                                end=END, expiry_flag="WEEK", expiry_code=1, offsets=[-1, 0, 1], types=["CE", "PE"], interval=1)
    assert len(client.calls) == before and data.frames


def test_resumes_after_an_interruption_without_refetching(env):
    client = FakeRolling(auth_fail_after=8)
    res = _run(env, client)
    assert res.stopped == "auth" and res.resume_from == date(2024, 12, 5)  # session 1 done (6), session 2 broke at call 9
    again = FakeRolling()
    res2 = _run(env, again)
    assert res2.stopped is None and len(again.calls) == 18 - res.written


def test_a_data_plan_rejection_says_check_the_plan_not_renew_the_token(env):
    """Seen 2026-12-08: DH-902 'requires a Data APIs Plan' for a few minutes mid-run, then requests worked again."""
    msg = 'HTTP 401: {"errorCode":"DH-902","errorMessage":"This API requires a Data APIs Plan. Current plan: Free Plan"}'
    res = _run(env, FakeRolling(auth_fail_after=0, auth_message=msg))
    assert res.stopped == "auth" and "Data API plan" in res.message and "renew it" not in res.message


def test_stops_before_the_request_cap_and_says_where_to_resume(env):
    data_dir, _, _ = env
    client = FakeRolling()
    res = _run(env, client, max_requests=10)  # 6 per session: the second session would cross the cap
    assert len(client.calls) == 6 and res.stopped == "budget" and res.resume_from == date(2024, 12, 5)
    # the day's usage persists: a second run the same IST day only has 4 left, so it fetches nothing
    second = FakeRolling()
    res2 = _run(env, second, max_requests=10)
    assert second.calls == [] and res2.stopped == "budget"
    assert json.loads((data_dir / "logs" / "fno-backfill-budget.json").read_text())["2026-12-08"] == 6


def test_never_writes_a_file_for_an_empty_series_and_records_it_as_missing(env):
    data_dir, ref, _ = env
    client = FakeRolling(empty={("2024-12-06", "ATM+1", "CALL")})
    res = _run(env, client)
    key = cache_key("NIFTY", "WEEK", 1, 1, "CE", date(2024, 12, 6), 1)
    assert res.empty == 1 and not (data_dir / "fno" / key).exists()
    assert MissingLedger(data_dir / "fno").has(key)
    # neither the next back-fill nor a backtest asks Dhan for it again
    again = FakeRolling()
    _run(env, again)
    assert again.calls == []
    svc = FnoDataService(again, data_dir, ref)
    svc.option_contracts(underlying="NIFTY", security_id="13", segment="NSE_FNO", instrument="OPTIDX", start=END, end=END,
                         expiry_flag="WEEK", expiry_code=1, offsets=[1], types=["CE"], interval=1)
    assert again.calls == []
    # unless asked to retry
    retry = FakeRolling()
    _run(env, retry, retry_missing=True)
    assert len(retry.calls) == 1 and (data_dir / "fno" / key).exists() and not MissingLedger(data_dir / "fno").has(key)


def test_api_errors_are_retried_next_run_not_recorded_as_empty(env):
    data_dir, _, _ = env
    client = FakeRolling(fail={("2024-12-04", "ATM", "PUT")})
    res = _run(env, client)
    assert res.failed == 1 and res.stopped is None
    key = cache_key("NIFTY", "WEEK", 1, 0, "PE", date(2024, 12, 4), 1)
    assert not MissingLedger(data_dir / "fno").has(key)
    again = FakeRolling()
    _run(env, again)
    assert again.calls == [("2024-12-04", "WEEK", "ATM", "PUT", 1)]


def test_banknifty_after_its_last_weekly_asks_for_the_monthly_series(env):
    client = FakeRolling()
    _run(env, client, underlying="BANKNIFTY", security_id="25")
    assert {c[1] for c in client.calls} == {"MONTH"}


def test_pending_requests_counts_the_work_left(env):
    data_dir, ref, _ = env
    assert len(pending_requests(ref, data_dir / "fno", "NIFTY", START, END, OFFSETS, 1)) == 18
    _run(env, FakeRolling(), max_requests=6)
    assert len(pending_requests(ref, data_dir / "fno", "NIFTY", START, END, OFFSETS, 1)) == 12


def test_writes_a_run_log(env):
    data_dir, _, _ = env
    _run(env, FakeRolling(empty={("2024-12-04", "ATM", "CALL")}))
    logs = sorted((data_dir / "logs").glob("fno-backfill-NIFTY-*.json"))
    assert len(logs) == 1
    body = json.loads(logs[0].read_text())
    assert body["written"] == 17 and body["empty"] == 1 and body["requests"] == 18 and body["stopped"] is None


def test_cli_runs_a_three_day_range_against_the_fake_dhan(tmp_path, monkeypatch, capsys):
    import argparse

    from algo_dashboard import cli
    from algo_dashboard.config import Settings
    from algo_dashboard.data.dhan_client import DhanClient
    from algo_dashboard.data.rate_limiter import DhanRateLimiter
    from algo_dashboard.testing import FakeDhanServer

    settings = Settings(dhan_client_id="1000000001", dhan_access_token="fake-jwt-token", data_dir=tmp_path)
    base = {"underlying": "nifty", "from_": "2024-12-04", "to": "2024-12-06", "offsets": 1, "interval": 1,
            "max_requests": 1_000, "retry_missing": False, "rate": None}
    cli.cmd_fno_backfill(argparse.Namespace(**base, dry_run=True), settings)
    est = json.loads(capsys.readouterr().out)
    assert est["requests"] == 18 and est["sessions"] == 3 and est["runs_needed"] == 1
    with pytest.raises(SystemExit, match="rate must be"):  # never faster than Dhan's 5 req/s
        cli.cmd_fno_backfill(argparse.Namespace(**{**base, "rate": 9.0}, dry_run=False), settings)
    with FakeDhanServer() as srv:
        monkeypatch.setattr(cli, "_client", lambda s: DhanClient("1000000001", "fake-jwt-token", base_url=srv.v2_url,
                                                                 rate_limiter=DhanRateLimiter(enabled=False)))
        cli.cmd_fno_backfill(argparse.Namespace(**base, dry_run=False), settings)
    assert "NIFTY done: 3 sessions, 18 requests, 18 written" in capsys.readouterr().out
    assert len(list((tmp_path / "fno").glob("NIFTY_WEEK1_*_1m.parquet"))) == 18
    cli.cmd_fno_backfill(argparse.Namespace(**base, dry_run=True), settings)
    assert json.loads(capsys.readouterr().out)["requests"] == 0


# ---- hardening (2026-12-09): rate limits, interrupted writes, the shared budget, one bulk fetch at a time ----------


def _rate_limited() -> DhanAPIError:
    """What DhanClient raises once its own short retries on a 429 (DH-904) are used up."""
    inner = DhanAPIError("HTTP 429: DH-904", error_code="DHAN_RATE_LIMIT", http_status=429, retryable=True)
    return DhanAPIError(f"request to /charts/rollingoption failed after retries: {inner}", error_code="DHAN_UNAVAILABLE",
                        http_status=502, retryable=True, cause=inner)


class RateLimitedRolling(FakeRolling):
    """Answers the first `n` calls with a 429, then serves normally."""

    def __init__(self, n: int) -> None:
        super().__init__()
        self.left = n

    def rolling_option(self, *a, **k):
        if self.left:
            self.left -= 1
            self.calls.append(("429",))
            raise _rate_limited()
        return super().rolling_option(*a, **k)


def _sleeping(clock):
    clock.slept = []
    clock.sleep = lambda s: (clock.slept.append(s), clock.advance(timedelta(seconds=s)))
    return clock


def test_a_rate_limit_waits_and_asks_for_the_same_series_again_instead_of_counting_a_failure(env):
    _, _, clock = env
    _sleeping(clock)
    res = _run(env, RateLimitedRolling(2))
    assert clock.slept == [60, 120]
    assert res.failed == 0 and res.written == 18 and res.stopped is None


def test_a_rate_limit_that_outlasts_every_wait_stops_the_run_and_says_where_to_resume(env):
    _, _, clock = env
    _sleeping(clock)
    res = _run(env, RateLimitedRolling(100))
    assert res.stopped == "rate-limit" and res.resume_from == START and res.written == 0 and res.empty == 0
    assert clock.slept == [60, 120, 240, 300, 300, 300]


def test_an_interrupted_write_leaves_no_file_so_the_series_is_fetched_again(env, monkeypatch):
    """A half-written parquet under the final name would count as fetched forever and crash the backtest reading it."""
    data_dir, _, _ = env
    real = pd.DataFrame.to_parquet

    def dies_mid_write(self, path, *a, **k):
        Path(path).write_bytes(b"PAR1 half a file")
        raise OSError("disk full")

    monkeypatch.setattr(pd.DataFrame, "to_parquet", dies_mid_write)
    with pytest.raises(OSError):
        _run(env, FakeRolling())
    monkeypatch.setattr(pd.DataFrame, "to_parquet", real)
    assert not list((data_dir / "fno").glob("NIFTY_*.parquet"))
    again = FakeRolling()
    assert _run(env, again).written == 18


def test_the_daily_budget_adds_up_requests_from_two_runs_open_at_once(env):
    """Two processes (fno-backfill and bars-backfill) each hold a RequestBudget: neither may overwrite the other's count."""
    from algo_dashboard.data.fno_backfill import RequestBudget

    data_dir, _, clock = env
    a, b = RequestBudget(data_dir / "logs", clock), RequestBudget(data_dir / "logs", clock)
    a.add(5)
    b.add(3)
    a.add(1)
    assert RequestBudget(data_dir / "logs", clock).used() == 9


def test_only_one_bulk_fetch_runs_at_a_time(env):
    """Two bulk fetches at once would add up to more than Dhan's 5 requests a second and trip its 429 cooldown."""
    from algo_dashboard.data.fno_backfill import BulkFetchBusy, bulk_fetch_lock
    from algo_dashboard.testing.fake_sources import held_elsewhere

    data_dir, _, _ = env
    with held_elsewhere(data_dir / "logs", "fno-backfill NIFTY"):  # another process (the lock is re-entrant per thread)
        with pytest.raises(BulkFetchBusy, match="fno-backfill NIFTY"), bulk_fetch_lock(data_dir / "logs", "bars-backfill"):
            pass
        with pytest.raises(BulkFetchBusy):
            _run(env, FakeRolling())
    assert _run(env, FakeRolling()).written == 18  # released when the first one ends
