"""CR-11 tests: timestamp normalization to IST + OHLCV validation at ingestion."""

import pandas as pd

from algo_dashboard.data.dhan_client import _candles_to_frame
from algo_dashboard.data.quality import (
    ensure_ist_index,
    ist_index_from_epoch,
    validate_ohlcv,
)
from algo_dashboard.data.store import BarStore


def _epoch_for_ist_wallclock(hour: int, minute: int, day: str = "2024-06-03") -> int:
    """Epoch seconds of a given IST wall-clock time (true UTC convention)."""
    ts = pd.Timestamp(f"{day} {hour:02d}:{minute:02d}", tz="Asia/Kolkata")
    return int(ts.timestamp())


# ---- epoch -> IST wall clock ----------------------------------------------

def test_utc_epoch_converts_to_ist_session_times():
    """Dhan-style true-UTC epochs for 09:15-15:00 IST must land in the session."""
    seconds = [_epoch_for_ist_wallclock(9, 15), _epoch_for_ist_wallclock(12, 0), _epoch_for_ist_wallclock(15, 0)]
    idx = ist_index_from_epoch(seconds)
    assert str(idx.tz) == "Asia/Kolkata"
    times = [t.strftime("%H:%M") for t in idx]
    assert times == ["09:15", "12:00", "15:00"]


def test_ist_as_utc_epoch_is_corrected():
    """Feeds that encode IST wall-clock as if it were UTC (09:15 'UTC' epochs)
    must be shifted back so they land at 09:15 IST, not 14:45."""
    naive_utc_epochs = [
        int(pd.Timestamp("2024-06-03 09:15", tz="UTC").timestamp()),
        int(pd.Timestamp("2024-06-03 12:00", tz="UTC").timestamp()),
        int(pd.Timestamp("2024-06-03 15:00", tz="UTC").timestamp()),
    ]
    idx = ist_index_from_epoch(naive_utc_epochs)
    times = [t.strftime("%H:%M") for t in idx]
    assert times == ["09:15", "12:00", "15:00"]  # corrected, not 14:45/17:30/20:30


def test_candles_to_frame_end_to_end():
    body = {"status": "success", "data": {
        "timestamp": [_epoch_for_ist_wallclock(9, 15), _epoch_for_ist_wallclock(9, 20)],
        "open": [100, 101], "high": [101, 102], "low": [99, 100], "close": [100.5, 101.5], "volume": [10, 20],
    }}
    frame = _candles_to_frame(body)
    assert str(frame.index.tz) == "Asia/Kolkata"
    assert frame.index[0].strftime("%H:%M") == "09:15"
    assert float(frame["close"].iloc[-1]) == 101.5


# ---- OHLCV validation ------------------------------------------------------

def test_validate_ohlcv_dedupes_sorts_and_drops_impossible_rows():
    idx = pd.DatetimeIndex(
        ["2024-06-03 09:20", "2024-06-03 09:15", "2024-06-03 09:20", "2024-06-03 09:25"]
    )
    frame = pd.DataFrame(
        {
            "open": [101.0, 100.0, 101.5, 102.0],
            "high": [102.0, 101.0, 103.0, 103.0],
            "low": [100.5, 99.0, 100.0, 90.0],   # last row: high < low is fine here (90<103)
            "close": [101.5, 100.5, 102.0, -5.0],  # last row: negative close -> drop
            "volume": [10, 10, 10, 10],
        },
        index=idx,
    )
    out = validate_ohlcv(frame)
    assert out.index.is_monotonic_increasing
    assert out.index.is_unique
    assert (out["close"] > 0).all()
    # duplicate 09:20 kept the last version (101.5 open)
    assert float(out.loc[pd.Timestamp("2024-06-03 09:20"), "open"]) == 101.5
    assert pd.Timestamp("2024-06-03 09:25") not in out.index  # negative close dropped


def test_validate_ohlcv_repairs_wicks():
    idx = pd.DatetimeIndex(["2024-06-03 09:15"])
    frame = pd.DataFrame({"open": [100.0], "high": [99.0], "low": [101.0], "close": [100.5], "volume": [1]},
                          index=idx)  # high/low crossed around open/close
    out = validate_ohlcv(frame)
    assert float(out["high"].iloc[0]) >= max(100.0, 100.5)
    assert float(out["low"].iloc[0]) <= min(100.0, 100.5)


def test_ensure_ist_index_localizes_naive():
    frame = pd.DataFrame({"close": [1.0]}, index=pd.DatetimeIndex(["2024-06-03 09:15"]))
    out = ensure_ist_index(frame)
    assert str(out.index.tz) == "Asia/Kolkata"
    assert out.index[0].strftime("%H:%M") == "09:15"


def test_store_load_validates_and_localizes(tmp_path):
    store = BarStore(tmp_path)
    idx = pd.DatetimeIndex(["2024-06-03 09:15", "2024-06-03 09:15", "2024-06-03 09:20"])
    frame = pd.DataFrame(
        {"open": [100, 101, 102], "high": [101, 102, 103], "low": [99, 100, 101],
         "close": [100.5, 101.5, 102.5], "volume": [1, 1, 1]}, index=idx,
    )
    store.save("T", frame, "daily")
    out = store.load("T", "daily")
    assert out.index.is_unique
    assert str(out.index.tz) == "Asia/Kolkata"


def test_validate_ohlcv_drops_negative_open_and_clamps_volume():
    """ME-03: negative open/high/low must be dropped and negative volume clamped to 0."""
    idx = pd.DatetimeIndex(["2024-06-03 09:15", "2024-06-03 09:20"])
    frame = pd.DataFrame(
        {
            "open": [-10.0, 100.0],
            "high": [101.0, 101.0],
            "low": [99.0, 99.0],
            "close": [100.0, 100.5],
            "volume": [10.0, -500.0],
        },
        index=idx,
    )
    out = validate_ohlcv(frame)
    assert len(out) == 1
    assert out.index[0] == pd.Timestamp("2024-06-03 09:20")
    assert float(out["volume"].iloc[0]) == 0.0


def test_import_csv_validates_oi_and_localizes_ist(tmp_path):
    """LO-01: BarStore.import_csv validates, normalizes OI -> oi, and localizes to IST."""
    csv_path = tmp_path / "raw.csv"
    csv_path.write_text(
        "timestamp,Open,High,Low,Close,Volume,OI\n"
        "2024-06-03 09:15,-5,101,99,100,10,500\n"
        "2024-06-03 09:20,100,102,99,101,-20,600\n"
    )
    store = BarStore(tmp_path)
    out = store.import_csv("NIFTY", csv_path, "5m")
    assert len(out) == 1
    assert "oi" in out.columns
    assert float(out["oi"].iloc[0]) == 600.0
    assert float(out["volume"].iloc[0]) == 0.0
    assert str(out.index.tz) == "Asia/Kolkata"
