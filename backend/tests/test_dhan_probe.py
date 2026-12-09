"""M32.0 — the Dhan probe: packet parser on binary fixtures built to Dhan's documented layout (little endian, 8-byte
header), the LTT / volume / lag / diff judgements, the request cap, a token-free report, and the WebSocket and REST
steps against a local server and a stub client."""

from __future__ import annotations

import json
import struct
import threading
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from algo_dashboard.data import dhan_probe as dp

IST = timezone(timedelta(hours=5, minutes=30))


def _hdr(code, size, seg, sid):
    return struct.pack("<BhBi", code, size, seg, sid)


def quote(sid, ltp, ltq, ltt, vol, seg=1):
    return _hdr(4, 50, seg, sid) + struct.pack("<fhifiiiffff", ltp, ltq, ltt, ltp, vol, 10, 20, ltp, 0.0, ltp + 1, ltp - 1)


def index(sid, ltp, ltt):
    return _hdr(1, 16, 0, sid) + struct.pack("<fi", ltp, ltt)


def prev_close(sid, px):
    return _hdr(6, 16, 1, sid) + struct.pack("<fi", px, 0)


def disconnect(reason):
    return _hdr(50, 10, 1, 0) + struct.pack("<h", reason)


def test_concatenated_packets_parse_by_type():
    buf = quote(2885, 1250.5, 3, 1_765_272_600, 1000) + prev_close(2885, 1240.0) + index(13, 26000.25, 1_765_272_601)
    q, pc, ix = dp.parse_packets(buf)
    assert q["type"] == "quote" and q["security_id"] == "2885" and q["segment"] == "NSE_EQ"
    assert q["ltp"] == pytest.approx(1250.5) and q["ltq"] == 3 and q["ltt"] == 1_765_272_600 and q["volume"] == 1000
    assert pc["type"] == "prev_close" and pc["prev_close"] == pytest.approx(1240.0)
    assert ix["type"] == "index" and ix["segment"] == "IDX_I" and ix["ltp"] == pytest.approx(26000.25)
    [d] = dp.parse_packets(disconnect(805))
    assert d["type"] == "disconnect" and d["reason"] == 805


def test_an_unknown_packet_stops_the_walk_without_guessing():
    out = dp.parse_packets(prev_close(1, 1.0) + _hdr(99, 0, 1, 7) + b"\x00" * 5)
    assert out[0]["type"] == "prev_close" and out[1]["unknown"] and out[1]["bytes_left"] == 13


def test_ltt_convention_tells_ist_as_utc_from_utc():
    rx = 1_765_272_600.0  # a real UTC instant
    assert dp.ltt_convention([(int(rx + 19_800 - 2), rx)] * 5)["convention"] == "ist_as_utc"
    utc = dp.ltt_convention([(int(rx - 1), rx)] * 5)
    assert utc["convention"] == "utc" and utc["median_lag_s"] == pytest.approx(1.0)
    assert dp.ltt_convention([(int(rx + 7_000), rx)])["convention"] == "unclear"
    assert dp.ltt_convention([])["convention"] == "unclear"


def test_trade_coverage_spots_snapshots():
    every = [dp.parse_packets(quote(1, 10.0, 5, 1, v))[0] for v in (100, 105, 110, 115)]
    assert dp.trade_coverage(every)["verdict"] == "every_trade"
    snaps = [dp.parse_packets(quote(1, 10.0, 5, 1, v))[0] for v in (100, 140, 190, 260)]
    assert dp.trade_coverage(snaps)["verdict"] == "snapshots"


def test_minute_lag_and_bars_diff():
    idx = pd.date_range("2026-12-09 09:15", periods=60, freq="min", tz="Asia/Kolkata")
    frame = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 5}, index=idx)
    lag = dp.minute_lag(frame, datetime(2026, 12, 9, 10, 17, 30, tzinfo=IST))
    assert lag["served"] and lag["lag_min"] == pytest.approx(3.0)
    assert dp.minute_lag(frame.iloc[0:0], datetime(2026, 12, 9, 10, 17, tzinfo=IST)) == {"served": False}
    newer = frame.copy()
    newer.iloc[-1, newer.columns.get_loc("volume")] = 9
    newer.loc[idx[-1] + pd.Timedelta(minutes=1)] = [1.0, 1.0, 1.0, 1.0, 5]
    assert dp.bars_diff(frame, newer) == {"added": 1, "removed": 0, "changed": 1}


def test_the_request_cap_and_a_token_free_report(tmp_path):
    b = dp.Budget(cap=2)
    b.take("a")
    b.take("b")
    with pytest.raises(RuntimeError):
        b.take("c")
    path = dp.merge_report(tmp_path, date(2026, 12, 9), "session", {"url": "wss://x?token=SECRET123&clientId=1"}, ["SECRET123"])
    dp.merge_report(tmp_path, date(2026, 12, 9), "eod-1535", {"ok": True}, ["SECRET123"])
    text = path.read_text()
    assert "SECRET123" not in text and set(json.loads(text)) == {"day", "session", "eod-1535"}


def test_ws_probe_subscribes_in_batches_and_records_packets_and_805():
    from websockets.sync.client import connect
    from websockets.sync.server import serve

    got: list[dict] = []
    rx = 1_765_272_600

    def handler(ws):
        for _ in range(3):
            got.append(json.loads(ws.recv()))
        ws.send(quote(2885, 10.0, 5, rx + 19_800, 100) + prev_close(2885, 9.0))
        ws.send(quote(2885, 10.1, 5, rx + 19_801, 105))
        ws.send(index(13, 26000.0, rx + 19_800))
        ws.send(disconnect(805))

    with serve(handler, "127.0.0.1", 0) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.socket.getsockname()[1]
        inst = [("NSE_EQ", str(i)) for i in range(250)]
        out = dp.ws_probe(f"ws://127.0.0.1:{port}", inst, seconds=5, connect=connect)
        server.shutdown()
    assert [g["InstrumentCount"] for g in got] == [100, 100, 50] and all(g["RequestCode"] == 17 for g in got)
    assert out["batches"] == 3 and out["disconnects"] == [805]
    assert out["packets"] == {"quote": 2, "prev_close": 1, "index": 1, "disconnect": 1}
    assert out["raw_hex"]["quote"] and out["trades"]["verdict"] == "every_trade"


def test_ws_probe_records_a_refused_connect():
    def refuse(*a, **k):
        raise ConnectionError("HTTP 429")

    out = dp.ws_probe("wss://x", [("NSE_EQ", "1")], seconds=1, connect=refuse)
    assert out["errors"] == ["connect: ConnectionError: HTTP 429"]


class StubClient:
    def __init__(self):
        self.calls = []

    def intraday_minute(self, *, security_id, exchange_segment, instrument, from_date, to_date, interval):
        self.calls.append(("intraday", from_date, interval))
        start = pd.Timestamp(from_date + " 09:15", tz="Asia/Kolkata")
        if start.year < 2022:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
        n = 60 if interval == 1 else 12
        idx = pd.date_range(start, periods=n, freq=f"{interval}min")
        return pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1}, index=idx)

    def historical_daily(self, **k):
        self.calls.append(("daily", k["from_date"]))
        return pd.DataFrame({"open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0], "volume": [1]},
                            index=pd.DatetimeIndex([pd.Timestamp(k["from_date"], tz="Asia/Kolkata")]))

    def rolling_option(self, **k):
        self.calls.append(("rolling", k["from_date"]))
        return {"data": {"ce": {"timestamp": [1, 2, 3]}}}


def test_rest_session_checks_stay_inside_the_budget():
    c, b = StubClient(), dp.Budget()
    now = datetime(2026, 12, 9, 10, 15, 30, tzinfo=IST)
    out = dp.rest_session_checks(c, b, symbols=[("RELIANCE", "2885"), ("TCS", "11536")], index_id="13", now=now,
                                 polls=2, wait_s=60, sleep=lambda s: None)
    assert len(out["v3_intraday_today"]["RELIANCE"]) == 2 and out["v3_intraday_today"]["TCS"][0]["served"]
    assert out["v5_rolling_option_today"]["served_today"] is True
    assert out["v6_one_minute_depth"]["earliest_years"] == 4  # the stub serves from 2022
    assert b.used == len(c.calls) <= dp.MAX_REQUESTS


def test_eod_snapshots_diff_against_earlier_runs(tmp_path):
    c, b = StubClient(), dp.Budget()
    first = dp.eod_snapshot(c, b, symbols=[("RELIANCE", "2885")], session=date(2026, 12, 9), folder=tmp_path, label="1535")
    assert first["earlier"] == [] and first["series"]["RELIANCE/1m"]["bars"] == 60
    second = dp.eod_snapshot(c, b, symbols=[("RELIANCE", "2885")], session=date(2026, 12, 9), folder=tmp_path, label="1600")
    assert second["series"]["RELIANCE/5m"]["vs_1535"] == {"added": 0, "removed": 0, "changed": 0}


def test_which_session_an_eod_run_snapshots_and_the_instrument_list():
    from algo_dashboard.data.bars_backfill import Target
    from algo_dashboard.data.calendar import NSECalendar

    cal = NSECalendar()
    assert dp.eod_session(datetime(2026, 12, 9, 15, 35, tzinfo=IST), cal) == date(2026, 12, 9)
    assert dp.eod_session(datetime(2026, 12, 10, 8, 30, tzinfo=IST), cal) == date(2026, 12, 9)
    assert dp.eod_session(datetime(2026, 12, 14, 8, 30, tzinfo=IST), cal) == date(2026, 12, 11)  # Monday → Friday
    targets = [Target("TCS", "11536"), Target("ABC", "1"), Target("RELIANCE", "2885")]
    assert dp.live_instruments(targets, ["13", "25"], 4) == [("IDX_I", "13"), ("IDX_I", "25"), ("NSE_EQ", "11536"), ("NSE_EQ", "1")]
    assert dp.rest_symbols(targets) == [("RELIANCE", "2885"), ("TCS", "11536")]
