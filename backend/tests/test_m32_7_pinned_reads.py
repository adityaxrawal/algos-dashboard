"""M32.7 — content hash v2 + pinned reads.

* hash v2 = sha256 over `pd.util.hash_pandas_object` of every column and the index, per symbol: an O/H/L change the
  v1 fingerprint (count / first / last / Σclose / Σvolume) cannot see changes it;
* the run summary carries `hash_version: 2`, the per-symbol hash and the catalog generation it read;
* a v1 run still verifies against v1;
* the loader re-reads a symbol whose file was rewritten while it was being loaded;
* `to` defaults to the last official session; `include_provisional` is opt-in and gate runs never take it.
"""

from __future__ import annotations

from datetime import date, datetime, time

import pandas as pd
import pytest

from algo_dashboard.backtest import repro
from algo_dashboard.clock import IST
from algo_dashboard.config import Settings
from algo_dashboard.data import catalog
from algo_dashboard.data.calendar import NSECalendar
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import Database
from algo_dashboard.services import backtest as bt


def _bars(px=100.0, n=5, start="2026-11-02"):
    idx = pd.date_range(start, periods=n, freq="B", tz="Asia/Kolkata")
    return pd.DataFrame({"open": px, "high": px + 1, "low": px - 1, "close": px, "volume": 1000}, index=idx)


# ---- hash v2 ---------------------------------------------------------------------------------------------------------


def test_an_ohlc_change_changes_v2_but_not_v1():
    a = _bars()
    b = a.copy()
    b.iloc[2, b.columns.get_loc("high")] += 5  # same count, first, last, Σclose, Σvolume
    assert repro.compute_data_version_hash({"X": a}) == repro.compute_data_version_hash({"X": b})
    assert repro.compute_data_version_hash_v2({"X": a}) != repro.compute_data_version_hash_v2({"X": b})
    assert repro.data_hashes_v2({"X": a})["X"] == catalog.frame_hash_v2(a)


def test_v1_runs_still_verify_against_v1_and_v2_runs_against_v2():
    data = {"X": _bars()}
    v1 = {"data_version_hash": repro.compute_data_version_hash(data)}  # a summary written before M32.7
    v2 = {"hash_version": 2, "data_version_hash": repro.compute_data_version_hash_v2(data)}
    assert repro.verify_data_version(v1, data) and repro.verify_data_version(v2, data)
    changed = {"X": data["X"].assign(low=data["X"]["low"] - 3)}
    assert repro.verify_data_version(v1, changed)  # v1 is blind to it, as it always was
    assert not repro.verify_data_version(v2, changed)


def test_the_summary_records_hash_version_2_per_symbol_hashes_and_generations(tmp_path):
    from algo_dashboard.backtest.engine import BacktestResult

    data = {"A": _bars(), "B": _bars(50.0)}
    res = BacktestResult(equity=pd.Series([1.0, 1.0], index=data["A"].index[:2]), trades=pd.DataFrame(),
                         orders=pd.DataFrame(), fills=pd.DataFrame(), metrics=None, final_cash=0.0)
    m = repro.save_backtest_run(strategy="s", result=res, config={"x": 1}, data=data, timeframe="daily", data_dir=tmp_path,
                                metrics={}, data_pins={"A": 3, "B": None})
    assert m["hash_version"] == 2
    assert m["data_version_hash"] == repro.compute_data_version_hash_v2(data)
    assert m["data_hashes"]["A"] == {"hash": catalog.frame_hash_v2(data["A"]), "generation": 3}
    assert m["data_hashes"]["B"]["generation"] is None


# ---- last official session -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("now_ist", "expected"), [
    (datetime(2026, 12, 9, 9, 0), date(2026, 12, 8)),     # Wed before the open -> Tue
    (datetime(2026, 12, 9, 15, 45), date(2026, 12, 8)),   # after the close, before EOD-ready
    (datetime(2026, 12, 9, 16, 15), date(2026, 12, 9)),   # EOD-ready -> today
    (datetime(2026, 12, 12, 11, 0), date(2026, 12, 11)),  # Saturday -> Friday
    (datetime(2026, 12, 14, 8, 0), date(2026, 12, 11)),   # Monday morning -> Friday
    (datetime(2026, 12, 25, 20, 0), date(2026, 12, 24)),  # Christmas holiday -> the day before
])
def test_last_official_session(now_ist, expected):
    assert NSECalendar().last_official_session(now_ist.replace(tzinfo=IST)) == expected


def test_eod_ready_time_is_a_parameter():
    cal = NSECalendar()
    now = datetime(2026, 12, 9, 16, 30, tzinfo=IST)
    assert cal.last_official_session(now, eod_ready=time(17, 0)) == date(2026, 12, 8)


# ---- request defaults ------------------------------------------------------------------------------------------------


def _body(**kw):
    return {"strategy_id": "x", "timeframe": "daily", "symbols": [{"symbol": "A"}], "from": "2026-11-02", **kw}


def test_to_defaults_to_the_last_official_session(monkeypatch):
    monkeypatch.setattr(bt, "_now_utc", lambda: datetime(2026, 12, 9, 10, 0, tzinfo=IST))
    assert bt.validate_request(_body())["to"] == "2026-12-08"
    assert bt.validate_request(_body(to="2026-11-30"))["to"] == "2026-11-30"


def test_include_provisional_is_opt_in_and_off_the_config_by_default():
    cfg = bt.validate_request(_body(to="2026-11-30"))
    assert "include_provisional" not in cfg  # absent = official only, so earlier config hashes do not move
    assert bt.validate_request(_body(to="2026-11-30", include_provisional=True))["include_provisional"] is True


def test_gate_runs_never_include_provisional_bars(monkeypatch):
    from decimal import Decimal
    from types import SimpleNamespace

    from algo_dashboard.services import gate_runner

    monkeypatch.setattr(bt, "validate_request", lambda body, **kw: {**body, "include_provisional": True})
    spec = SimpleNamespace(strategy="s", timeframe="5m", from_=date(2024, 1, 1), to=date(2024, 6, 1), slippage_bps=5.0,
                           benchmark=None, fixed_params={}, sleeve="fno", signal_symbol="NIFTY", fno={"underlyings": []})
    config, _ = gate_runner.build_config(spec, Settings.load(), Decimal(100000))
    assert "include_provisional" not in config


# ---- pinned reads ----------------------------------------------------------------------------------------------------


def _settings(tmp_path) -> Settings:
    from dataclasses import replace

    return replace(Settings.load(), data_dir=tmp_path)


def test_load_records_the_catalog_generation(tmp_path):
    store = BarStore(tmp_path)
    store.save("A", _bars(), "daily", raw=False)
    db = Database(tmp_path / "algo.db")
    catalog.refresh(db, tmp_path)
    cfg = {"symbols": [{"symbol": "A"}], "timeframe": "daily", "from": "2026-11-01", "to": "2026-11-30", "adjust_volume": False}
    data, pins, reread = bt.load_run_data_pinned(cfg, _settings(tmp_path), db)
    assert list(data) == ["A"] and pins == {"A": 1} and reread == []


def test_a_rewrite_during_the_load_is_detected_and_the_symbol_re_read(tmp_path, monkeypatch):
    store = BarStore(tmp_path)
    store.save("A", _bars(100.0), "daily", raw=False)
    store.save("B", _bars(50.0), "daily", raw=False)
    db = Database(tmp_path / "algo.db")
    catalog.refresh(db, tmp_path)

    real_load = BarStore.load
    calls = {"A": 0}

    def load_then_rebase(self, symbol, timeframe="daily"):
        frame = real_load(self, symbol, timeframe)
        if symbol == "A" and calls["A"] == 0:
            calls["A"] += 1
            BarStore(tmp_path).save("A", _bars(200.0), "daily", raw=False)  # the sync rebases A mid-load
            catalog.refresh(db, tmp_path)
        return frame

    monkeypatch.setattr(BarStore, "load", load_then_rebase)
    cfg = {"symbols": [{"symbol": "A"}, {"symbol": "B"}], "timeframe": "daily", "from": "2026-11-01", "to": "2026-11-30",
           "adjust_volume": False}
    data, pins, reread = bt.load_run_data_pinned(cfg, _settings(tmp_path), db)
    assert reread == ["A"]
    assert float(data["A"]["close"].iloc[0]) == 200.0 and pins["A"] == 2  # the new generation's content
    assert pins["B"] == 1
