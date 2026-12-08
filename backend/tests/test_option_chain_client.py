"""M16 — Dhan option chain: client parsing against the fake server, and the feed's cached background polling."""

from __future__ import annotations

import time

from algo_dashboard.data.dhan_client import DhanClient
from algo_dashboard.data.rate_limiter import DhanRateLimiter
from algo_dashboard.execution.feed import DhanQuoteFeed
from algo_dashboard.testing import FakeDhanServer

EXPIRY = "2026-12-08"
PAYLOAD = {  # the shape in docs/reference/dhan-api-docs.md (Get Option Chain)
    "last_price": 25812.4,
    "oc": {
        "25800.000000": {
            "ce": {"implied_volatility": 13.7, "last_price": 140.2, "oi": 6234500, "security_id": 42528, "top_ask_price": 140.3, "top_bid_price": 140.1, "volume": 112345000,
                   "greeks": {"delta": 0.52}},
            "pe": {"implied_volatility": 13.9, "last_price": 124.8, "oi": 5876250, "security_id": 42529, "top_ask_price": 124.9, "top_bid_price": 124.7, "volume": 104567000},
        },
        "25900.000000": {"ce": {"implied_volatility": None, "last_price": 90.0, "oi": 10, "security_id": 42530}},
    },
}


def _client(srv):
    return DhanClient("1000000001", "fake-jwt-token", base_url=srv.v2_url, rate_limiter=DhanRateLimiter(enabled=False))


def test_expiries_and_chain_are_parsed_into_plain_data():
    with FakeDhanServer() as srv:
        srv.state.option_expiries = [EXPIRY, "2026-12-15"]
        srv.state.option_chains[EXPIRY] = PAYLOAD
        c = _client(srv)
        assert c.option_chain_expiries("13", "IDX_I") == [EXPIRY, "2026-12-15"]
        chain = c.option_chain("13", "IDX_I", EXPIRY)
    assert chain["spot"] == 25812.4
    leg = chain["strikes"][25800.0]["CE"]
    assert leg == {"security_id": "42528", "last_price": 140.2, "oi": 6234500.0, "iv": 13.7, "volume": 112345000.0, "bid": 140.1, "ask": 140.3,
                   "delta": 0.52}  # M26.5: greeks.delta picks condor / put-spread shorts in `algod margin-sample`
    assert chain["strikes"][25800.0]["PE"]["delta"] is None  # no greeks sent -> None, not 0
    assert set(chain["strikes"][25800.0]) == {"CE", "PE"} and chain["strikes"][25900.0]["CE"]["iv"] is None  # missing numbers stay None


def test_the_feed_polls_chains_in_the_background_and_serves_a_cached_snapshot():
    with FakeDhanServer() as srv:
        srv.state.option_chains[EXPIRY] = PAYLOAD
        feed = DhanQuoteFeed(_client(srv), {})
        assert feed.option_chain_snapshot() == {}
        feed.watch_option_chains([("13", "IDX_I", EXPIRY)], interval_s=0.2)
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not feed.option_chain_snapshot():
                time.sleep(0.05)
            snap = feed.option_chain_snapshot()
        finally:
            feed.stop_option_chains()
    assert snap[f"13|{EXPIRY}"]["strikes"][25800.0]["PE"]["oi"] == 5876250.0 and "fetched_at" in snap[f"13|{EXPIRY}"]


def test_a_chain_failure_is_logged_and_never_breaks_the_feed():
    with FakeDhanServer() as srv:  # no chain registered for this expiry -> the server answers 400
        feed = DhanQuoteFeed(_client(srv), {})
        feed.watch_option_chains([("13", "IDX_I", "2030-01-01")], interval_s=0.2)
        time.sleep(0.6)
        feed.stop_option_chains()
        assert feed.option_chain_snapshot() == {}
