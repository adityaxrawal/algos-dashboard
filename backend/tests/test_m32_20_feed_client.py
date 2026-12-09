"""M32.20 — the feed client against the fake feed: batches of 100, packets delivered, reconnect after a drop / silence /
a sleep jump, 805 cool-down with an alert, token expiry parks it until new credentials, ≤ 10 connects a minute."""

from __future__ import annotations

import threading

import pytest

from algo_dashboard.data.dhan_feed import ConnectGate, DhanFeed
from algo_dashboard.testing.fake_dhan_feed import FakeDhanFeed


class Rec:
    def __init__(self):
        self.packets, self.events = [], []
        self.lock = threading.Lock()

    def packet(self, p, rx):
        with self.lock:
            self.packets.append(p)

    def event(self, kind, detail):
        with self.lock:
            self.events.append((kind, detail))

    def kinds(self):
        with self.lock:
            return [k for k, _ in self.events]


def _feed(fake, rec, instruments, **kw):
    token = {"t": fake.token}
    kw.setdefault("backoff_start", 0.05)
    kw.setdefault("backoff_max", 0.2)
    f = DhanFeed(lambda: fake.url(token["t"]), instruments, on_packet=rec.packet, on_event=rec.event, **kw)
    f.token = token  # the test changes it like a stored credential
    return f


@pytest.fixture
def fake():
    with FakeDhanFeed(ping_every=None, max_connects_per_min=1000) as f:
        yield f


def test_subscribes_in_batches_and_delivers_packets(fake):
    rec = Rec()
    items = [("NSE_EQ", str(i)) for i in range(1, 251)] + [("IDX_I", "13")]
    feed = _feed(fake, rec, items)
    feed.start()
    try:
        assert fake.wait_for(lambda: len(fake.subscribed()) == 251)
        assert [r["InstrumentCount"] for r in fake.requests] == [100, 100, 51]
        assert all(r["RequestCode"] == 17 for r in fake.requests)
        fake.push_quote("7", ltp=10.5, ltt=1, volume=3)
        fake.push_index("13", ltp=26000, ltt=2)
        assert fake.wait_for(lambda: len(rec.packets) == 2)
        assert [p["type"] for p in rec.packets] == ["quote", "index"] and feed.state == "connected"
    finally:
        feed.stop()


def test_set_instruments_sends_the_difference(fake):
    rec = Rec()
    feed = _feed(fake, rec, [("NSE_EQ", "1"), ("NSE_EQ", "2")])
    feed.start()
    try:
        assert fake.wait_for(lambda: len(fake.subscribed()) == 2)
        assert feed.set_instruments([("NSE_EQ", "2"), ("NSE_EQ", "3")]) == {"subscribe": 1, "unsubscribe": 1}
        assert fake.wait_for(lambda: fake.subscribed() == {("NSE_EQ", "2"), ("NSE_EQ", "3")})
        assert [r["RequestCode"] for r in fake.requests[-2:]] == [17, 18]
    finally:
        feed.stop()


def test_reconnects_after_a_drop_and_resubscribes(fake):
    rec = Rec()
    feed = _feed(fake, rec, [("NSE_EQ", "1")])
    feed.start()
    try:
        assert fake.wait_for(lambda: fake.subscribed())
        fake.drop()
        assert fake.wait_for(lambda: feed.connects >= 2 and fake.subscribed(), timeout=5)
        assert "backoff" in rec.kinds()
    finally:
        feed.stop()


def test_silence_is_detected(fake):
    rec = Rec()
    feed = _feed(fake, rec, [("NSE_EQ", "1")], silence_s=0.3)
    feed.start()
    try:
        assert fake.wait_for(lambda: feed.state == "connected")
        fake.go_silent()
        assert fake.wait_for(lambda: feed.connects >= 2, timeout=5)
        assert any("no packet or ping" in str(d.get("reason")) for k, d in rec.events if k == "backoff")
    finally:
        feed.stop()


def test_pings_keep_a_quiet_connection_alive():
    with FakeDhanFeed(ping_every=0.1, max_connects_per_min=1000) as fake:
        rec = Rec()
        feed = _feed(fake, rec, [("NSE_EQ", "1")], silence_s=0.5)
        feed.start()
        try:
            assert fake.wait_for(lambda: feed.state == "connected")
            assert not fake.wait_for(lambda: feed.connects >= 2, timeout=1.5)
        finally:
            feed.stop()


def test_a_wall_clock_jump_reconnects(fake):
    rec = Rec()
    wall = {"offset": 0.0}
    import time

    feed = _feed(fake, rec, [("NSE_EQ", "1")], wall=lambda: time.time() + wall["offset"])
    feed.start()
    try:
        assert fake.wait_for(lambda: feed.state == "connected")
        wall["offset"] = 3600.0  # the Mac slept an hour
        assert fake.wait_for(lambda: feed.connects >= 2, timeout=5)
        assert any("clock jump" in str(d.get("reason")) for k, d in rec.events if k == "backoff")
    finally:
        feed.stop()


def test_805_cools_down_with_an_alert(fake):
    rec = Rec()
    feed = _feed(fake, rec, [("NSE_EQ", "1")], cooldown_805=0.4)
    feed.start()
    try:
        assert fake.wait_for(lambda: feed.state == "connected")
        fake.disconnect(805)
        assert fake.wait_for(lambda: "cooldown" in rec.kinds())
        detail = next(d for k, d in rec.events if k == "cooldown")
        assert detail["alert"] is True and detail["reason"] == 805
        assert feed.connects == 1
        assert fake.wait_for(lambda: feed.connects == 2, timeout=3)
    finally:
        feed.stop()


def test_token_expiry_waits_for_new_credentials(fake):
    rec = Rec()
    gen = {"n": 1}
    feed = _feed(fake, rec, [("NSE_EQ", "1")], credentials_generation=lambda: gen["n"])
    feed.start()
    try:
        assert fake.wait_for(lambda: feed.state == "connected")
        fake.expire_token("fresh")
        assert fake.wait_for(lambda: feed.state == "waiting_token")
        n = feed.connects
        assert not fake.wait_for(lambda: feed.connects > n, timeout=0.5)  # no retry storm
        feed.token["t"] = "fresh"
        gen["n"] = 2
        assert fake.wait_for(lambda: feed.state == "connected" and feed.connects == n + 1, timeout=5)
    finally:
        feed.stop()


def test_connect_gate_allows_ten_a_minute():
    now = {"t": 0.0}
    g = ConnectGate(clock=lambda: now["t"])
    for _ in range(10):
        assert g.wait_s() == 0
        g.note()
        now["t"] += 1
    assert g.wait_s() == pytest.approx(50.0)
    now["t"] = 60.0
    assert g.wait_s() == 0


def test_the_client_never_trips_the_servers_429():
    with FakeDhanFeed(ping_every=None, max_connects_per_min=3) as fake:
        rec = Rec()
        now = {"t": 0.0}
        feed = _feed(fake, rec, [("NSE_EQ", "1")], gate=ConnectGate(limit=3, clock=lambda: now["t"]))
        feed.start()
        try:
            for _ in range(3):
                assert fake.wait_for(lambda: feed.state == "connected")
                fake.drop()
                assert fake.wait_for(lambda: feed.state != "connected")
            assert fake.wait_for(lambda: any(d.get("reason") == "connect limit" for k, d in rec.events))
            assert fake.rejected == 0 and feed.connects == 3
        finally:
            feed.stop()


def test_a_failed_close_on_stop_is_logged_redacted_not_swallowed(caplog):
    class _BadWs:
        def close(self):
            raise OSError("close failed for wss://api-feed.dhan.co?version=2&token=SECRET123&clientId=1")

    rec = Rec()
    feed = DhanFeed(lambda: "wss://unused", [], on_packet=rec.packet, on_event=rec.event)
    feed._ws = _BadWs()
    with caplog.at_level("DEBUG", logger="algo_dashboard.data.dhan_feed"):
        feed.stop()
    assert feed.state == "stopped"
    msgs = [r.getMessage() for r in caplog.records]
    assert any("OSError" in m and "[REDACTED]" in m for m in msgs), msgs
    assert not any("SECRET123" in m for m in msgs)
