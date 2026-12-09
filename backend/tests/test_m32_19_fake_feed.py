"""M32.19 — the fake Dhan feed speaks the packet layout `dhan_probe.parse_packets` decodes and scripts the failures
Phase 3 must survive: 805/807, drops, silence, pings and HTTP 429 on too many connects."""

from __future__ import annotations

import json

import pytest
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

from algo_dashboard.data.dhan_probe import parse_packets
from algo_dashboard.testing.fake_dhan_feed import FakeDhanFeed, quote_packet


def _sub(ws, items, code=17):
    ws.send(json.dumps({"RequestCode": code, "InstrumentCount": len(items),
                        "InstrumentList": [{"ExchangeSegment": s, "SecurityId": i} for s, i in items]}))


def _packets(ws, n, timeout=3.0):
    out = []
    while len(out) < n:
        out += parse_packets(ws.recv(timeout=timeout))
    return out


@pytest.fixture
def feed():
    with FakeDhanFeed(ping_every=None) as f:
        yield f


def test_quote_round_trip_through_the_probe_parser():
    raw = quote_packet("2885", ltp=1234.5, ltq=7, ltt=1765272600, volume=1_000_000, open=1200, high=1240, low=1199)
    [p] = parse_packets(raw)
    assert p["type"] == "quote" and p["security_id"] == "2885" and p["segment"] == "NSE_EQ"
    assert p["ltp"] == pytest.approx(1234.5) and p["ltq"] == 7 and p["ltt"] == 1765272600 and p["volume"] == 1_000_000


def test_subscribe_snapshot_and_pushes(feed):
    feed.prev_close[("NSE_EQ", "2885")] = 1190.0
    feed.snapshots[("NSE_EQ", "2885")] = quote_packet("2885", ltp=1191, ltt=1765200000, volume=0)
    with connect(feed.url()) as ws:
        _sub(ws, [("NSE_EQ", "2885"), ("IDX_I", "13")])
        first = _packets(ws, 2)
        assert [p["type"] for p in first] == ["prev_close", "quote"] and first[0]["prev_close"] == pytest.approx(1190)
        assert feed.wait_for(lambda: ("IDX_I", "13") in feed.subscribed())
        assert feed.push_quote("2885", ltp=1200, ltt=1765272600, volume=10) == 1
        assert feed.push_index("13", ltp=26000.5, ltt=1765272601) == 1
        assert feed.push_quote("999", ltp=1, ltt=1, volume=1) == 0  # not subscribed
        assert [p["type"] for p in _packets(ws, 2)] == ["quote", "index"]


def test_batches_over_100_are_refused(feed):
    with connect(feed.url()) as ws:
        _sub(ws, [("NSE_EQ", str(i)) for i in range(101)])
        assert feed.wait_for(lambda: feed.errors)
    assert feed.subscribed() == set()


@pytest.mark.parametrize("reason", [805, 807])
def test_disconnect_packets_then_close(feed, reason):
    with connect(feed.url()) as ws:
        assert feed.wait_for(lambda: feed.connections())
        (feed.expire_token() if reason == 807 else feed.disconnect(reason))
        got = _packets(ws, 1)[0]
        assert got["type"] == "disconnect" and got["reason"] == reason
        with pytest.raises(ConnectionClosed):
            ws.recv(timeout=3)


def test_an_expired_token_is_refused_until_a_new_one(feed):
    feed.expire_token("new-token")
    with connect(feed.url("fake-jwt-token")) as ws:
        assert parse_packets(ws.recv(timeout=3))[0]["reason"] == 807
    with connect(feed.url("new-token")) as ws:
        assert feed.wait_for(lambda: feed.connections())


def test_too_many_connects_get_429():
    with FakeDhanFeed(ping_every=None, max_connects_per_min=3) as f:
        for _ in range(3):
            with connect(f.url()):
                pass
        with pytest.raises(InvalidStatus) as e:
            connect(f.url())
        assert e.value.response.status_code == 429 and f.rejected == 1


def test_drop_and_silence(feed):
    with connect(feed.url()) as ws:
        _sub(ws, [("NSE_EQ", "1")])
        assert feed.wait_for(lambda: feed.subscribed())
        feed.go_silent()
        assert feed.push_quote("1", ltp=1, ltt=1, volume=1) == 0
        with pytest.raises(TimeoutError):
            ws.recv(timeout=0.3)
        feed.wake()
        feed.drop()
        with pytest.raises(ConnectionClosed):
            ws.recv(timeout=3)


def test_pings_arrive_and_stop_when_silent():
    with FakeDhanFeed(ping_every=0.05) as f, connect(f.url()):
        assert f.wait_for(lambda: f.pings_sent >= 2)
        f.go_silent()
        n = f.pings_sent
        assert not f.wait_for(lambda: f.pings_sent > n + 1, timeout=0.3)
