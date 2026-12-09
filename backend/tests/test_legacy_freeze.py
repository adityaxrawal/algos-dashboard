"""M32.4 — `algod data-freeze-legacy`: today's curated daily and 5-min files copied as raw generation 0
(`data/raw/legacy/bars_<tf>/`, source `legacy_snapshot`), verified by sha256, curated files untouched; re-running is a
no-op and a differing earlier copy is reported, never overwritten."""

from __future__ import annotations

import hashlib
import json
import os

import pandas as pd

from algo_dashboard.data.legacy_freeze import freeze_legacy
from algo_dashboard.data.store import BarStore


def _sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _seed(root):
    idx = pd.date_range("2026-12-01", periods=3, freq="D", tz="Asia/Kolkata")
    f = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1}, index=idx)
    s = BarStore(root)
    s.save("TCS", f, "daily", raw=False)
    s.save("INFY", f, "daily", raw=False)
    s.save("TCS", f, "5m", raw=False)


def test_copies_are_verified_and_curated_files_untouched(tmp_path):
    _seed(tmp_path)
    before = {p: (_sha(p), os.stat(p).st_mtime_ns) for p in tmp_path.glob("*/*.parquet")}
    rep = freeze_legacy(tmp_path, timeframes=("daily", "5m"))
    assert rep["copied"] == 3 and rep["mismatched"] == [] and rep["already"] == 0
    for p, (sha, mtime) in before.items():
        assert (_sha(p), os.stat(p).st_mtime_ns) == (sha, mtime)
        dst = tmp_path / "raw" / "legacy" / f"bars_{p.parent.name}" / p.name
        assert _sha(dst) == sha and not os.access(dst, os.W_OK)
    man = [json.loads(x) for x in (tmp_path / "raw" / "legacy" / "bars_daily" / "manifest.jsonl").read_text().splitlines()]
    assert {m["symbol"] for m in man} == {"TCS", "INFY"} and all(m["source"] == "legacy_snapshot" for m in man)
    assert (tmp_path / "reports").glob("legacy-freeze-*.json")


def test_rerun_is_a_no_op_and_a_changed_copy_is_reported(tmp_path):
    _seed(tmp_path)
    freeze_legacy(tmp_path, timeframes=("daily",))
    again = freeze_legacy(tmp_path, timeframes=("daily",))
    assert again["copied"] == 0 and again["already"] == 2
    dst = tmp_path / "raw" / "legacy" / "bars_daily" / "TCS.parquet"
    os.chmod(dst, 0o644)
    dst.write_bytes(b"tampered")
    os.chmod(dst, 0o444)
    rep = freeze_legacy(tmp_path, timeframes=("daily",))
    assert rep["mismatched"] == ["daily/TCS.parquet"] and dst.read_bytes() == b"tampered"
