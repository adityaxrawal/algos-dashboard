"""M32.3 — the raw layer: a Dhan response is written as an immutable file before the curated series; a crash between
the two loses nothing; files are never rewritten and match their manifest hash."""

from __future__ import annotations

import os
import stat

import pandas as pd
import pytest

from algo_dashboard.data import store as store_mod
from algo_dashboard.data.raw_store import RawStore
from algo_dashboard.data.store import BarStore


def _bars(start="2026-12-09 09:15", n=3, px=100.0):
    idx = pd.date_range(start, periods=n, freq="min", tz="Asia/Kolkata")
    return pd.DataFrame({"open": px, "high": px + 1, "low": px - 1, "close": px, "volume": 10}, index=idx)


def test_a_dhan_write_lands_in_raw_first_and_survives_a_crash(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise OSError("disk died after the raw write")

    monkeypatch.setattr(store_mod, "_atomic_write_parquet", boom)
    with pytest.raises(OSError):
        BarStore(tmp_path).append("TCS", _bars(), "1m", security_id="11536")
    assert not (tmp_path / "1m" / "TCS.parquet").exists()
    rows = RawStore(tmp_path).read_bars("1m", "TCS")
    assert len(rows) == 3 and set(rows["security_id"]) == {"11536"} and rows["close"].tolist() == [100.0] * 3
    assert str(rows["ts"].dt.tz) == "UTC"


def test_raw_files_are_immutable_and_hashed(tmp_path):
    raw = RawStore(tmp_path)
    store = BarStore(tmp_path)
    store.save("TCS", _bars(px=100.0), "1m")
    store.append("TCS", _bars(px=101.0), "1m")  # a revision of the same minutes: a second file, the first untouched
    m = raw.manifest("1m")
    assert len(m) == 2 and len({e["file"] for e in m}) == 2 and all(e["rows"] == 3 for e in m)
    for e in m:
        path = raw.dataset_dir("1m") / e["file"]
        assert not os.stat(path).st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
        assert e["file"].startswith("fetch_date=")
    assert raw.verify("1m") == []
    rows = raw.read_bars("1m", "TCS")
    assert rows.groupby("ts")["close"].last().tolist() == [101.0] * 3  # later fetch last


def test_repairs_and_other_sources_write_no_raw(tmp_path):
    store = BarStore(tmp_path)
    store.save("X", _bars(), "1m", source="nse", adjusted=True)
    store.save("Y", _bars(), "1m", raw=False)
    store.save("Z", store.load_raw("X", "1m"), "1m")  # an already-curated frame (carries `source`) is not a response
    assert RawStore(tmp_path).manifest("1m") == []


def test_as_of_reads_only_what_was_fetched_by_then(tmp_path):
    from datetime import datetime, timezone

    raw = RawStore(tmp_path)
    raw.write_bars("daily", "TCS", _bars(px=1.0), fetched_at=datetime(2026, 12, 1, tzinfo=timezone.utc))
    raw.write_bars("daily", "TCS", _bars(px=2.0), fetched_at=datetime(2026, 12, 5, tzinfo=timezone.utc))
    assert set(raw.read_bars("daily", "TCS", as_of="2026-12-02T00:00:00+00:00")["close"]) == {1.0}
    assert len(raw.read_bars("daily", "TCS")) == 6
