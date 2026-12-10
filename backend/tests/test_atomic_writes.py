"""Fix plan P1-4 (audit A5): a write killed half-way never leaves a partial file that a rerun would count as done."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from algo_dashboard import errors
from algo_dashboard.clock import ReplayClock, SimulatedClock
from algo_dashboard.data import nse_archives as na
from algo_dashboard.data.constituents import ConstituentStore, scan_press_releases
from algo_dashboard.db import Database

NSE_FIX = Path(__file__).parent / "fixtures" / "nse_samples"


@pytest.fixture()
def crash_on_replace(monkeypatch):
    """The process dies between writing the temp file and renaming it over the target."""

    def boom(src, dst):
        raise OSError("killed")

    monkeypatch.setattr(errors.os, "replace", boom)


def _leftovers(root: Path) -> list[str]:
    return [p.name for p in root.rglob("*") if p.is_file() and ".tmp." in p.name]


def test_atomic_write_bytes_leaves_the_old_file_and_no_temp(tmp_path, crash_on_replace):
    target = tmp_path / "a.bin"
    target.write_bytes(b"old")
    with pytest.raises(OSError):
        errors.atomic_write_bytes(target, b"new")
    assert target.read_bytes() == b"old" and _leftovers(tmp_path) == []


def test_atomic_write_bytes_writes(tmp_path):
    errors.atomic_write_bytes(tmp_path / "sub" / "a.bin", b"new")
    assert (tmp_path / "sub" / "a.bin").read_bytes() == b"new"


class _OneFile:
    def get(self, url):
        return 200, (NSE_FIX / "sec_bhavdata_full_02122026.csv").read_bytes()


def test_nse_raw_file_is_not_left_half_written(tmp_path, crash_on_replace):
    arc = na.NSEArchive(tmp_path, Database(tmp_path / "algo.db"), fetcher=_OneFile(),
                        clock=SimulatedClock(datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc)), delay_s=0)
    with pytest.raises(OSError):
        arc.ingest("bhavcopy", date(2026, 12, 2))
    assert not (tmp_path / "nse" / "bhavcopy" / "raw" / "2026-12-02.csv").exists() and _leftovers(tmp_path) == []
    assert not arc.log("bhavcopy")  # nothing recorded as ok


def test_constituent_snapshot_is_not_left_half_written(tmp_path, crash_on_replace):
    raw = b"Company Name,Industry,Symbol,Series,ISIN Code\nA Ltd,X,AAA,EQ,INE000000001\n"
    with pytest.raises(OSError):
        ConstituentStore(tmp_path).save_snapshot("nifty50", date(2026, 12, 10), raw)
    assert not list(tmp_path.rglob("*.csv")) and _leftovers(tmp_path) == []


class _Pdf:
    def get(self, url):
        return 200, b"%PDF-1.4 x"


def test_press_release_pdf_is_not_kept_when_the_write_dies(tmp_path, crash_on_replace):
    clock = ReplayClock(datetime(2026, 12, 10, 16, 30, tzinfo=timezone.utc))
    with pytest.raises(OSError):
        scan_press_releases(tmp_path, date(2026, 12, 1), date(2026, 12, 1), fetcher=_Pdf(), clock=clock, delay_s=0)
    assert not (tmp_path / "ind_prs01122026.pdf").exists() and _leftovers(tmp_path) == []


def test_fut_continuous_uses_the_atomic_parquet_writer():
    import inspect

    from algo_dashboard import cli

    src = inspect.getsource(cli.cmd_fut_continuous)
    assert "atomic_write_parquet(" in src and ".to_parquet(" not in src


def test_atomic_parquet_keeps_old_file_on_crash(tmp_path, monkeypatch):
    from algo_dashboard.data import store

    target = tmp_path / "x.parquet"
    pd.DataFrame({"a": [1]}).to_parquet(target)
    monkeypatch.setattr(store.os, "replace", lambda s, d: (_ for _ in ()).throw(OSError("killed")))
    with pytest.raises(OSError):
        store.atomic_write_parquet(pd.DataFrame({"a": [2]}), target)
    assert pd.read_parquet(target)["a"].tolist() == [1]
