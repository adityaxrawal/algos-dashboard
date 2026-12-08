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
