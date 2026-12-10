"""M32.5 — curated series are built from raw, never repaired in place: the latest rebase fetch + later increments
(later fetch wins per timestamp), on top of the legacy snapshot when no rebase exists, then the NSE repair; rebuilt
twice → identical bytes; `as_of` reproduces an older file; raw is never touched."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from algo_dashboard.data import curate
from algo_dashboard.data.legacy_freeze import freeze_legacy
from algo_dashboard.data.raw_store import RawStore
from algo_dashboard.data.store import BarStore


def _daily(days, px):
    idx = pd.DatetimeIndex([pd.Timestamp(d, tz="Asia/Kolkata") for d in days])
    vals = px if isinstance(px, list) else [px] * len(days)
    return pd.DataFrame({"open": vals, "high": vals, "low": vals, "close": vals, "volume": 10}, index=idx)


T1, T2, T3 = (datetime(2026, 12, d, 12, tzinfo=timezone.utc) for d in (1, 2, 3))


def test_latest_rebase_plus_later_increments_later_fetch_wins(tmp_path):
    raw = RawStore(tmp_path)
    raw.write_bars("daily", "TCS", _daily(["2026-11-27", "2026-11-30"], 50.0), fetched_at=T1, kind="rebase")
    raw.write_bars("daily", "TCS", _daily(["2026-11-27", "2026-11-30"], 100.0), fetched_at=T2, kind="rebase")  # re-adjusted
    raw.write_bars("daily", "TCS", _daily(["2026-11-30", "2026-12-01"], [101.0, 102.0]), fetched_at=T3)
    frame, rep = curate.build(tmp_path, "TCS", "daily")
    assert frame["close"].tolist() == [100.0, 101.0, 102.0] and rep["base"] == "rebase"
    old, _ = curate.build(tmp_path, "TCS", "daily", as_of=T1.isoformat())
    assert old["close"].tolist() == [50.0, 50.0]


def test_rebuild_twice_gives_identical_bytes_and_raw_is_untouched(tmp_path):
    raw = RawStore(tmp_path)
    raw.write_bars("daily", "TCS", _daily(["2026-11-27", "2026-11-30"], 100.0), fetched_at=T1, kind="rebase")
    before = raw.manifest("daily")
    p1 = curate.rebuild(tmp_path, "TCS", "daily")["path"]
    h1 = hashlib.sha256(Path(p1).read_bytes()).hexdigest()
    p2 = curate.rebuild(tmp_path, "TCS", "daily")["path"]
    assert hashlib.sha256(Path(p2).read_bytes()).hexdigest() == h1
    assert raw.manifest("daily") == before and raw.verify("daily") == []


def test_the_legacy_snapshot_is_the_base_until_a_rebase(tmp_path):
    BarStore(tmp_path).save("INFY", _daily(["2026-11-27", "2026-11-30"], 10.0), "daily", raw=False)
    freeze_legacy(tmp_path, timeframes=("daily",))
    RawStore(tmp_path).write_bars("daily", "INFY", _daily(["2026-12-01"], 11.0), fetched_at=T3)
    frame, rep = curate.build(tmp_path, "INFY", "daily")
    assert frame["close"].tolist() == [10.0, 10.0, 11.0] and rep["base"] == "legacy"


def test_nothing_to_build_without_raw_or_legacy(tmp_path):
    BarStore(tmp_path).save("ABC", _daily(["2026-11-27"], 1.0), "daily", raw=False)
    frame, rep = curate.build(tmp_path, "ABC", "daily")
    assert frame is None and "freeze" in rep["why"]


def test_the_repair_reference_is_kept_and_applied_on_every_rebuild(tmp_path, monkeypatch):
    raw = RawStore(tmp_path)
    raw.write_bars("daily", "TCS", _daily(["2026-11-27", "2026-11-30"], 100.0), fetched_at=T1, kind="rebase")
    ref = pd.DataFrame({"close": [99.0, 99.0]}, index=pd.DatetimeIndex(["2026-11-27", "2026-11-30"]))

    def fake_repair(dhan, nse_raw, symbol):
        fixed = dhan.copy()
        fixed["close"] = nse_raw["close"].to_numpy()
        fixed["source"] = "dhan+nse"
        return fixed, {"breaks": 1, "patched_days": 0}

    monkeypatch.setattr(curate, "repair_dhan", fake_repair)
    curate.save_repair_ref(tmp_path, "TCS", ref)
    curate.save_repair_ref(tmp_path, "TCS", ref)  # same content: one file
    frame, rep = curate.build(tmp_path, "TCS", "daily")
    assert frame["close"].tolist() == [99.0, 99.0] and rep["repair"] == {"breaks": 1, "patched_days": 0}
    assert len(list((tmp_path / "raw" / "nse" / "repair_ref").glob("TCS-*.parquet"))) == 1


def test_nse_prices_no_longer_saves_dhan_series_in_place():
    import inspect

    from algo_dashboard.data import nse_prices

    src = inspect.getsource(nse_prices.run)  # P5-1: the work moved out of the CLI handler
    assert "store.save(symbol, fixed" not in src and "curate.rebuild" in src
