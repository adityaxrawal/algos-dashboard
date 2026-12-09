"""M32.6 — `algod data-catalog --rebuild` fills `bar_series` from the files; unchanged files are skipped; a content
change bumps the generation; a rename keeps the row (keyed by security id)."""

from __future__ import annotations

import os

import pandas as pd

from algo_dashboard.data import catalog
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import Database


def _bars(px=1.0, n=3):
    idx = pd.date_range("2026-12-01", periods=n, freq="D", tz="Asia/Kolkata")
    return pd.DataFrame({"open": px, "high": px, "low": px, "close": px, "volume": 1}, index=idx)


def _setup(tmp_path):
    (tmp_path / "instruments").mkdir()
    (tmp_path / "instruments" / "NSE_EQ.csv").write_text(
        "exch_id,segment,security_id,underlying_symbol,series\nNSE,E,2885,RELIANCE,EQ\nNSE,E,999,RELIANCE,BE\nNSE,E,11536,TCS,EQ\n")
    s = BarStore(tmp_path)
    s.save("RELIANCE", _bars(), "daily", raw=False)
    s.save("TCS", _bars(), "5m", raw=False)
    s.save("OLDCO", _bars(), "daily", source="nse")
    return Database(tmp_path / "algo.db"), s


def test_rebuild_fills_the_catalog_from_the_files(tmp_path):
    db, _ = _setup(tmp_path)
    rep = catalog.refresh(db, tmp_path, full=True)
    assert rep["new"] == 3
    with db.connection() as conn:
        rows = {(r["security_id"], r["tf"]): dict(r) for r in conn.execute("SELECT * FROM bar_series")}
    rel = rows[("2885", "daily")]  # EQ wins over BE
    assert rel["symbol"] == "RELIANCE" and rel["bars"] == 3 and rel["generation"] == 1 and rel["source"] == "dhan"
    assert rel["last_official_ts"].startswith("2026-12-02T18:30") and rel["content_hash"]
    assert rows[("NSE:OLDCO", "daily")]["source"] == "nse" and ("11536", "5m") in rows


def test_unchanged_files_are_skipped_and_a_rewrite_bumps_the_generation(tmp_path):
    db, s = _setup(tmp_path)
    catalog.refresh(db, tmp_path)
    assert catalog.refresh(db, tmp_path)["unchanged"] == 3
    s.save("RELIANCE", _bars(px=2.0), "daily", raw=False)
    rep = catalog.refresh(db, tmp_path)
    assert rep["generation_bumps"] == 1 and catalog.generation(db, "RELIANCE", "daily") == 2
    p = tmp_path / "daily" / "RELIANCE.parquet"
    os.utime(p, ns=(p.stat().st_atime_ns, p.stat().st_mtime_ns + 10))  # touched, same content: no bump
    assert catalog.refresh(db, tmp_path)["generation_bumps"] == 0


def test_a_rename_keeps_the_history_row(tmp_path):
    db, _ = _setup(tmp_path)
    catalog.refresh(db, tmp_path)
    (tmp_path / "instruments" / "NSE_EQ.csv").write_text(
        "exch_id,segment,security_id,underlying_symbol,series\nNSE,E,2885,RIL,EQ\nNSE,E,11536,TCS,EQ\n")
    os.rename(tmp_path / "daily" / "RELIANCE.parquet", tmp_path / "daily" / "RIL.parquet")
    rep = catalog.refresh(db, tmp_path)
    assert rep["renamed"] == 1
    with db.connection() as conn:
        assert conn.execute("SELECT symbol, generation FROM bar_series WHERE security_id = '2885'").fetchone()[:] == ("RIL", 1)


def test_hash_v2_sees_any_ohlc_change():
    a = _bars()
    b = a.copy()
    b.iloc[1, b.columns.get_loc("high")] = 1.01
    assert catalog.frame_hash_v2(a) != catalog.frame_hash_v2(b) and catalog.frame_hash_v2(a) == catalog.frame_hash_v2(a.copy())
