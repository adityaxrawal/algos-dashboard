"""M32.21 — 1-minute bars from feed packets: hand-checked minutes, seeded random-stream properties, reconnect volume."""

from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta, timezone

import pytest

from algo_dashboard.clock import IST
from algo_dashboard.data.live_bars import LiveBarBuilder, ltt_to_ist

DAY = date(2026, 12, 9)


def _ltt(hh, mm, ss=0, day=DAY):
    """LTT as Dhan sends it under the default `ist_as_utc`: IST wall time written as a UTC epoch."""
    return int(datetime.combine(day, time(hh, mm, ss), tzinfo=timezone.utc).timestamp())


def _q(sid, ltt, ltp, vol):
    return {"type": "quote", "segment": "NSE_EQ", "security_id": sid, "ltt": ltt, "ltp": ltp, "volume": vol}


def _i(sid, ltt, ltp):
    return {"type": "index", "segment": "IDX_I", "security_id": sid, "ltt": ltt, "ltp": ltp}


def _builder():
    bars = []
    b = LiveBarBuilder(bars.append, day=DAY)
    b.on_connect()
    return b, bars


def _ist(hh, mm):
    return datetime.combine(DAY, time(hh, mm), tzinfo=IST)


def test_ltt_epoch_conventions():
    assert ltt_to_ist(_ltt(9, 15)) == _ist(9, 15)
    real_utc = int(_ist(9, 15).timestamp())
    assert ltt_to_ist(real_utc, "utc") == _ist(9, 15)
    with pytest.raises(ValueError):
        ltt_to_ist(1, "local")


def test_hand_checked_minutes():
    b, bars = _builder()
    b.on_packet(_q("1", _ltt(15, 29, 59, DAY - timedelta(days=1)), 100.0, 5_000_000))  # yesterday's snapshot
    b.on_packet(_q("1", _ltt(9, 7), 99.0, 4000))       # pre-open: ignored (and its volume becomes the baseline)
    b.on_packet(_q("1", _ltt(9, 15, 2), 101.0, 4100))  # +100
    b.on_packet(_q("1", _ltt(9, 15, 2), 101.0, 4100))  # a re-stated quote: no trade
    b.on_packet(_q("1", _ltt(9, 15, 40), 103.0, 4250)) # +150
    b.on_packet(_q("1", _ltt(9, 15, 50), 100.5, 4300)) # +50
    b.on_packet(_q("1", _ltt(9, 16, 2), 102.0, 4400))  # next minute
    assert bars == []  # 09:15 is final only at 09:16:03
    b.on_packet(_q("1", _ltt(9, 17, 8), 102.5, 4500))
    got = [(x.minute, x.open, x.high, x.low, x.close, x.volume, x.ticks, x.gap_before) for x in bars]
    assert got == [(_ist(9, 15), 101.0, 103.0, 100.5, 100.5, 300, 3, False),
                   (_ist(9, 16), 102.0, 102.0, 102.0, 102.0, 100, 1, False)]
    b.on_packet(_q("1", _ltt(9, 15, 55), 90.0, 4600))  # late tick for a final minute: counted, not applied
    assert b.stats["late"] == 1 and bars[0].low == 100.5
    b.on_packet(_q("1", _ltt(15, 30, 0), 104.0, 9000))  # post-close
    b.on_packet(_q("1", 0, 0.0, 0))                      # zero-filled reference packet
    assert b.stats["outside_session"] >= 2 and b.stats["zero"] == 1 and b.stats["no_trade"] == 1


def test_a_minute_without_trades_has_no_bar_and_indices_tick_on_value():
    b, bars = _builder()
    b.on_packet(_i("13", _ltt(9, 15, 1), 26000.0))
    b.on_packet(_i("13", _ltt(9, 15, 1), 26000.0))  # same value, same time: nothing
    b.on_packet(_i("13", _ltt(9, 15, 30), 26010.0))
    b.on_packet(_i("13", _ltt(9, 17, 10), 26005.0))  # nothing in 09:16
    b.advance(_ist(9, 19))
    assert [(x.minute, x.open, x.close, x.ticks, x.volume) for x in bars] == [
        (_ist(9, 15), 26000.0, 26010.0, 2, 0), (_ist(9, 17), 26005.0, 26005.0, 1, 0)]


def test_reconnect_mid_session_flags_the_first_bar():
    b, bars = _builder()
    b.on_packet(_q("1", _ltt(9, 14, 0), 100.0, 0))
    b.on_packet(_q("1", _ltt(9, 20, 5), 101.0, 1000))
    b.on_connect()  # dropped 09:20 -> 10:00
    b.on_packet(_q("1", _ltt(10, 0, 10), 110.0, 9000))  # baseline: no volume, but its price counts
    b.on_packet(_q("1", _ltt(10, 0, 20), 111.0, 9050))
    b.advance(_ist(10, 3))
    later = next(x for x in bars if x.minute == _ist(10, 0))
    assert later.gap_before is True and later.volume == 50 and later.open == 110.0 and later.close == 111.0
    assert next(x for x in bars if x.minute == _ist(9, 20)).gap_before is False


def test_closed_day_and_special_session():
    class Cal:
        def session_window(self, d):
            return (time(18, 0), time(19, 0)) if d == DAY else None  # e.g. a Muhurat session

    bars = []
    b = LiveBarBuilder(bars.append, day=DAY, calendar=Cal())
    b.on_connect()
    b.on_packet(_q("1", _ltt(17, 59), 100.0, 0))
    b.on_packet(_q("1", _ltt(18, 0, 1), 101.0, 10))
    b.on_packet(_q("1", _ltt(9, 30), 99.0, 20))  # normal hours are outside this session
    b.advance(datetime.combine(DAY, time(18, 5), tzinfo=IST))
    assert [(x.minute.time(), x.volume) for x in bars] == [(time(18, 0), 10)]
    b2, bars2 = _builder()
    b2.market_closed(DAY)
    b2.on_packet(_q("1", _ltt(9, 14), 100.0, 0))
    b2.on_packet(_q("1", _ltt(9, 30), 100.0, 10))
    b2.advance(_ist(10, 0))
    assert bars2 == [] and b2.session_flushed(DAY)


def test_flushed_after_the_close():
    b, _ = _builder()
    b.on_packet(_q("1", _ltt(9, 14), 100.0, 0))
    b.on_packet(_q("1", _ltt(15, 29, 30), 100.0, 10))
    assert not b.session_flushed(DAY)
    b.advance(_ist(15, 31) + timedelta(seconds=3))
    assert b.session_flushed(DAY)


# ---- seeded random streams (property tests) -------------------------------------------------------------------------


def _stream(rng, n_inst=4, n_trades=300):
    """Per instrument: a pre-open snapshot (cum 0) then trades with increasing LTT and cumulative volume, with re-stated
    quotes mixed in; merged by LTT with random tie-breaks."""
    open_s = _ltt(9, 15)
    pkts = []
    truth = {}
    seq = iter(range(10**9))
    for k in range(n_inst):
        sid = str(k + 1)
        rank = rng.random()  # cross-instrument order at equal times varies by seed; one instrument's order never does
        pkts.append((open_s - 60, rank, next(seq), _q(sid, open_s - 60, 100.0, 0)))
        t, cum, trades = open_s, 0, []
        for _ in range(n_trades):
            t += rng.choice([0, 0, 1, 2, 5, 30, 90])
            if t >= _ltt(15, 30):
                break
            qty = rng.randint(1, 500)
            cum += qty
            px = round(100 + rng.uniform(-5, 5), 2)
            trades.append((t, px, qty))
            pkts.append((t, rank, next(seq), _q(sid, t, px, cum)))
            if rng.random() < 0.2:
                pkts.append((t, rank, next(seq), _q(sid, t, px, cum)))  # re-stated
        truth[sid] = trades
    pkts.sort(key=lambda x: (x[0], x[1], x[2]))
    return [p for *_, p in pkts], truth


def _expected(trades):
    out = {}
    for t, px, qty in trades:
        m = ltt_to_ist(t).replace(second=0)
        o = out.setdefault(m, [px, px, px, px, 0, 0])
        o[1], o[2], o[3], o[4], o[5] = max(o[1], px), min(o[2], px), px, o[4] + qty, o[5] + 1
    return out


@pytest.mark.parametrize("seed", range(200))
def test_random_streams_match_the_trades_exactly(seed):
    rng = random.Random(seed)  # nosec B311 - seeded test data, not security
    pkts, truth = _stream(rng)
    b, bars = _builder()
    for p in pkts:
        b.on_packet(p)
    b.advance(_ist(15, 40))
    assert b.stats["late"] == 0
    for sid, trades in truth.items():
        got = {x.minute: [x.open, x.high, x.low, x.close, x.volume, x.ticks] for x in bars if x.security_id == sid}
        exp = {m: v for m, v in _expected(trades).items()}
        # equal-time trades merge into one packet-visible change only when LTT and volume both repeat; ours never do
        assert {m: v[:5] for m, v in got.items()} == {m: v[:5] for m, v in exp.items()}
        assert all(not x.gap_before for x in bars if x.security_id == sid)
        mins = [x.minute for x in bars if x.security_id == sid]
        assert mins == sorted(mins) and len(mins) == len(set(mins))


@pytest.mark.parametrize("seed", range(100))
def test_reconnect_loses_exactly_the_unseen_volume(seed):
    rng = random.Random(1000 + seed)  # nosec B311 - seeded test data, not security
    pkts, _ = _stream(rng, n_inst=1)
    trades = [p for p in pkts if p["ltt"] >= _ltt(9, 15)]
    if len(trades) < 10:
        pytest.skip("short stream")
    cut0 = rng.randint(2, len(trades) - 5)
    cut1 = rng.randint(cut0 + 1, len(trades) - 2)
    b, bars = _builder()
    b.on_packet(pkts[0])
    for p in trades[:cut0]:
        b.on_packet(p)
    b.on_connect()  # trades[cut0:cut1] never arrive
    for p in trades[cut1:]:
        b.on_packet(p)
    b.advance(_ist(15, 40))
    total = sum(x.volume for x in bars)
    assert total == trades[cut0 - 1]["volume"] + (trades[-1]["volume"] - trades[cut1]["volume"])
    first_after = ltt_to_ist(trades[cut1]["ltt"]).replace(second=0)
    assert any(x.gap_before and x.minute == first_after for x in bars) or b.stats["late"] > 0
    assert sum(x.gap_before for x in bars) <= 1
