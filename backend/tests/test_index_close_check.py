"""M17 / QS-DATA-05, QS-DATA-07 — India VIX stored as a bar series; Dhan index close vs NSE official close."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from algo_dashboard.clock import SimulatedClock
from algo_dashboard.data import nse_archives as na
from algo_dashboard.data.index_close_check import compare_index_close
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import Database

FIX = Path(__file__).parent / "fixtures" / "nse_samples"
D = date(2026, 12, 2)


def _bars(closes: dict[str, float]) -> pd.DataFrame:
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in closes]).tz_localize("Asia/Kolkata")
    c = list(closes.values())
    return pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 0.0}, index=idx)


class _Fetch:
    def get(self, url):
        name = "ind_close_all_02122026.csv" if "02122026" in url else "not_found.html"
        return (200 if "02122026" in url else 404), (FIX / name).read_bytes()


def _archive(tmp_path):
    clock = SimulatedClock(datetime(2026, 12, 3, tzinfo=timezone.utc))
    arc = na.NSEArchive(tmp_path, Database(tmp_path / "algo.db"), fetcher=_Fetch(), clock=clock, delay_s=0)
    arc.ingest("index_close", D)
    return arc


def test_vix_series_without_volume_round_trips_through_the_store(tmp_path):
    store = BarStore(tmp_path)
    store.save("INDIAVIX", _bars({"2026-12-01": 12.4, "2026-12-02": 13.1}), "daily", source="dhan")
    back = store.load("INDIAVIX", "daily")
    assert list(back["close"]) == [12.4, 13.1] and (back["volume"] == 0).all()


def test_matching_close_is_reported_as_matched(tmp_path):
    store = BarStore(tmp_path)
    store.save("NIFTY", _bars({"2026-12-02": 25670.0}), "daily")
    rep = compare_index_close(store, _archive(tmp_path), "NIFTY", "Nifty 50", D, D)
    assert rep["compared"] == 1 and rep["mismatches"] == []


def test_close_that_differs_is_listed_with_both_values(tmp_path):
    store = BarStore(tmp_path)
    store.save("NIFTY", _bars({"2026-12-02": 25671.5}), "daily")
    rep = compare_index_close(store, _archive(tmp_path), "NIFTY", "Nifty 50", D, D)
    assert rep["mismatches"] == [{"date": "2026-12-02", "dhan": 25671.5, "nse": 25670.0, "diff": 1.5}]


def test_dates_present_on_one_side_only_are_listed(tmp_path):
    store = BarStore(tmp_path)
    store.save("NIFTY", _bars({"2026-12-01": 25893.25, "2026-12-02": 25670.0}), "daily")
    rep = compare_index_close(store, _archive(tmp_path), "NIFTY", "Nifty 50", date(2026, 12, 1), D)
    assert rep["only_dhan"] == ["2026-12-01"] and rep["only_nse"] == []


def test_old_index_names_are_matched_when_given(tmp_path):
    store = BarStore(tmp_path)
    store.save("NIFTY", _bars({"2026-12-02": 25670.0}), "daily")
    rep = compare_index_close(store, _archive(tmp_path), "NIFTY", ("CNX Nifty", "Nifty 50"), D, D)
    assert rep["compared"] == 1 and rep["mismatches"] == []
