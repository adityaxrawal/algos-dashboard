"""M6 AC: at Dhan's published limits the client sends zero 429s; injected DH-904 triggers backoff + recovery."""

from __future__ import annotations

import time

import pytest

from algo_dashboard.clock import SimulatedClock
from algo_dashboard.data.dhan_client import DhanAPIError, DhanClient
from algo_dashboard.data.rate_limiter import DhanRateLimiter
from algo_dashboard.testing.fake_dhan import FakeDhanServer


def _client(srv, *, limiter_enabled: bool, clock=None):
    return DhanClient(
        "1000000001", "fake-jwt-token", base_url=srv.v2_url,
        rate_limiter=DhanRateLimiter(enabled=limiter_enabled), clock=clock,
    )


def test_replay_at_the_limit_yields_zero_429s_with_the_limiter_and_proves_the_server_enforces_them():
    with FakeDhanServer() as srv:
        srv.state.faults.enforce_rate_limits = True

        # control: without the client-side limiter a burst of order-list-class calls trips the server's limits
        raw = _client(srv, limiter_enabled=False, clock=SimulatedClock())
        failures = 0
        for _ in range(60):
            try:
                raw.cancel_order("none")  # DELETE /v2/orders/... counts against the 10/s orders bucket
            except DhanAPIError:
                failures += 1
        assert srv.state.rate_limited_responses > 0 and failures > 0

        # with the shared limiter the same traffic (replayed above the burst size) never gets a 429
        srv.state.rate_limited_responses = 0
        srv.state._buckets.clear()
        time.sleep(1.1)  # let the server-side buckets refill
        limited = _client(srv, limiter_enabled=True)
        t0 = time.monotonic()
        for _ in range(25):
            try:
                limited.cancel_order("none")
            except DhanAPIError as exc:
                assert exc.http_status != 429, "client leaked a request past the limiter"
        assert srv.state.rate_limited_responses == 0
        assert time.monotonic() - t0 >= 1.0  # 25 calls at 10/s with a burst of 10 must have waited


def test_dh904_triggers_backoff_and_recovers():
    clock = SimulatedClock()
    sleeps: list[float] = []
    clock.sleep = lambda s: sleeps.append(s)  # type: ignore[method-assign]
    with FakeDhanServer() as srv:
        client = _client(srv, limiter_enabled=False, clock=clock)
        srv.state.faults.force_dh904_remaining = 2
        assert client.profile().dhanClientId == "1000000001"  # third attempt succeeds
        assert srv.state.rate_limited_responses == 2
        assert len(sleeps) == 2 and sleeps[1] > sleeps[0]  # backoff grows with each attempt

        # persistent DH-904 surfaces as a retryable upstream failure after the retry budget
        srv.state.faults.force_dh904_remaining = 99
        with pytest.raises(DhanAPIError) as ei:
            client.profile()
        assert ei.value.retryable is True


def test_throttle_slows_one_category_below_dhans_rate():
    """fno-backfill --rate: share the 5 req/s data limit with a running dashboard (429s seen at 09:15 on 2026-12-08)."""
    lim = DhanRateLimiter()
    lim.throttle("data", 4.0)  # burst of 1, then 4/s: 3 calls need about 0.5 s
    t0 = time.monotonic()
    for _ in range(3):
        lim.acquire("data")
    assert time.monotonic() - t0 >= 0.45
    with pytest.raises(ValueError):
        lim.throttle("data", 0)
    with pytest.raises(ValueError):
        lim.throttle("data", 6.0)  # never above Dhan's published rate


def test_throttle_holds_across_threads_sharing_one_limiter():
    """bars-backfill --workers: several threads share one limiter; together they never beat the throttled rate."""
    import itertools
    import threading

    lim = DhanRateLimiter()
    lim.throttle("data", 5.0)  # burst of 1, then 5/s: 12 calls need at least 11 / 5 = 2.2 s
    stamps: list[float] = []
    stamps_lock = threading.Lock()

    def worker():
        for _ in range(3):
            lim.acquire("data")
            with stamps_lock:
                stamps.append(time.monotonic())

    t0 = time.monotonic()
    threads = [threading.Thread(target=worker) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert len(stamps) == 12 and time.monotonic() - t0 >= 2.1
    stamps.sort()
    assert all(b - a >= 0.15 for a, b in itertools.pairwise(stamps))  # never two at once (5/s = 0.2 s apart, less jitter)


def test_intraday_history_limit_is_measured_from_the_clients_ist_clock():
    """Dhan serves 5 years of minute bars: the clamp must use the injected clock (IST), not the host's date.today()."""
    from datetime import UTC, datetime

    from algo_dashboard.clock import ReplayClock
    from algo_dashboard.data.dhan_client import DhanClient

    client = DhanClient("1", "t", clock=ReplayClock(datetime(2030, 1, 14, 20, 0, tzinfo=UTC)))  # 15 Jan 01:30 IST
    sent = []

    class Resp:
        status_code, text = 200, "{}"

        @staticmethod
        def json():
            return {"open": [], "high": [], "low": [], "close": [], "volume": [], "timestamp": []}

    client.session.request = lambda method, url, json=None, timeout=None: (sent.append(json), Resp())[1]
    client.intraday_minute("13", "IDX_I", "INDEX", "2000-01-01", "2025-02-01", interval=5)
    assert sent[0]["fromDate"] == "2025-01-15 09:00:00"


def test_background_lane_outlasts_a_minutes_long_429_episode():
    """data-dhan 2026-12-10: Dhan answered 429 for ~3 min; three tries (~60 s of cooldown) dropped TECHNOE (5m).
    Bulk/sync jobs keep retrying 429s; any other retryable error still gets the normal three tries."""
    from algo_dashboard.data import dhan_budget

    clock = SimulatedClock()
    sleeps: list[float] = []
    clock.sleep = lambda s: sleeps.append(s)  # type: ignore[method-assign]
    with FakeDhanServer() as srv:
        client = _client(srv, limiter_enabled=False, clock=clock)
        srv.state.faults.force_dh904_remaining = 6
        with dhan_budget.lane("bulk"):
            assert client.profile().dhanClientId == "1000000001"  # seventh attempt succeeds
        assert srv.state.rate_limited_responses == 6
        assert len(sleeps) == 6 and max(sleeps) <= 15.5  # backoff grows but stays capped

        # an interactive caller (the dashboard) still gives up after the normal three tries
        srv.state.faults.force_dh904_remaining = 6
        srv.state.rate_limited_responses = 0
        with dhan_budget.lane("interactive"), pytest.raises(DhanAPIError) as ei:
            client.profile()
        assert ei.value.retryable is True and srv.state.rate_limited_responses == 3


def test_background_lane_429_retries_are_still_bounded():
    from algo_dashboard.data import dhan_budget

    clock = SimulatedClock()
    clock.sleep = lambda s: None  # type: ignore[method-assign]
    with FakeDhanServer() as srv:
        client = _client(srv, limiter_enabled=False, clock=clock)
        srv.state.faults.force_dh904_remaining = 99
        with dhan_budget.lane("bulk"), pytest.raises(DhanAPIError):
            client.profile()
        assert srv.state.rate_limited_responses == DhanClient.BACKGROUND_RATE_LIMIT_ATTEMPTS
