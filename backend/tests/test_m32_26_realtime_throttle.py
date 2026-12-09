"""M32.26 — summary streams (sync progress on `system`, live feed / capture on `market`) are throttled to <= 1 delta/s
per stream and keep one frame in the ring, so an hour of market traffic leaves order deltas resumable."""

from __future__ import annotations

from algo_dashboard.api_v1.realtime import StreamHub


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _hub():
    clock, timers = Clock(), []
    hub = StreamHub(ring_size=2000, monotonic=clock, schedule=lambda delay, fn: timers.append((clock.t + delay, fn)))
    return hub, clock, timers


def _run_timers(clock, timers):
    for due, fn in sorted(timers, key=lambda x: x[0]):
        if due <= clock.t:
            fn()
    timers[:] = [t for t in timers if t[0] > clock.t]


def test_an_hour_of_market_traffic_leaves_order_deltas_resumable():
    hub, clock, timers = _hub()
    hub.on_telemetry({"type": "orders", "data": {"id": 1}})
    order_seq = hub.current_seq()
    for step in range(3600 * 10):  # 10 messages/s per stream for an hour
        clock.t = step / 10
        hub.on_telemetry({"type": "live_capture", "data": {"n": step}})
        hub.on_telemetry({"type": "live_feed", "data": {"n": step}})
        hub.on_telemetry({"type": "data_sync", "data": {"n": step}})
        _run_timers(clock, timers)
    mode, frames = hub.replay(order_seq - 1, {"orders", "market", "system"})
    assert mode == "frames"
    assert [f["data"]["data"] for f in frames if f["channel"] == "orders"] == [{"id": 1}]
    assert len(hub.ring_frames()) == 4  # the order + one frame per summary stream
    assert hub.current_seq() <= 1 + 3 * 3601  # <= 1 delta/s per stream


def test_throttle_is_latest_wins_with_a_trailing_frame():
    hub, clock, timers = _hub()
    sent = []
    hub._publish = lambda channel, msg, stream: sent.append((channel, msg["data"]["n"]))
    for n in range(5):
        clock.t = n * 0.1
        hub.on_telemetry({"type": "data_sync", "data": {"n": n}})
    assert sent == [("system", 0)] and len(timers) == 1  # first at once, the rest wait for one timer
    assert hub.latest("data_sync")["data"]["n"] == 4
    clock.t = 1.0
    _run_timers(clock, timers)
    assert sent == [("system", 0), ("system", 4)]
    clock.t = 5.0
    hub.on_telemetry({"type": "live_feed", "data": {"n": 9}})
    assert sent[-1] == ("market", 9)


def test_other_channels_are_never_throttled():
    hub, _, _ = _hub()
    for i in range(50):
        hub.on_telemetry({"type": "orders", "data": {"id": i}})
    assert hub.current_seq() == 50 and len(hub.ring_frames()) == 50


def test_pause_and_retry_emit_sync_progress(tmp_path):
    from algo_dashboard.clock import utc_iso
    from algo_dashboard.data.ws_feed import TELEMETRY_BUS
    from algo_dashboard.db import Database
    from algo_dashboard.services import data_sync

    db = Database(tmp_path / "algo.db")
    now = utc_iso()
    with db.transaction() as conn:
        tid = conn.execute("INSERT INTO sync_tasks (security_id, symbol, segment, tf, window_start, window_end, state, "
                           "created_at, updated_at) VALUES ('1', 'AAA', 'NSE_EQ', 'daily', '2026-12-01', '2026-12-09', "
                           "'failed', ?, ?)", (now, now)).lastrowid
    got = []
    listener = got.append
    TELEMETRY_BUS.add_listener(listener)
    try:
        data_sync.set_paused(db, True)
        data_sync.retry_task(db, tid)
    finally:
        TELEMETRY_BUS.remove_listener(listener)
    sync = [m["data"] for m in got if m["type"] == "data_sync"]
    assert sync[0]["paused"] is True and sync[1]["last"] == {"id": tid, "state": "queued"}
    assert sync[1]["tasks"]["queued"] == 1 and sync[1]["open"] == 1
