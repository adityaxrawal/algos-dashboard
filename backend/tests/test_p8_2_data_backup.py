"""Fix plan P8-2 (ADR 0011) — `algod backup --data`: an incremental, checksum-manifested copy of `data/` into dated
snapshots that hard-link unchanged files, with retention, a restore check that re-hashes a sample, a nightly step and a
data-health row for the newest backup's age."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from algo_dashboard import cli
from algo_dashboard.ops import backup as bk

T0 = datetime(2026, 12, 10, 16, 30, tzinfo=timezone.utc)


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    (d / "raw" / "dhan").mkdir(parents=True)
    (d / "raw" / "dhan" / "a.parquet").write_bytes(b"AAAA")
    (d / "nse" / "bhavcopy" / "raw").mkdir(parents=True)
    (d / "nse" / "bhavcopy" / "raw" / "2026-12-01.csv").write_bytes(b"day1")
    for skipped in ("logs/x.log", "quarantine/bhavcopy/q.csv", "state/live.db", "algo.db", "algo.db-wal", "x.lock", "y.parquet.tmp"):
        p = d / skipped
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"skip")
    return d


def test_snapshot_copies_data_and_skips_what_is_not_data(data, tmp_path):
    rep = bk.backup_data(data, tmp_path / "bk", now=T0)
    snap = Path(rep["snapshot_dir"])
    files = {p.relative_to(snap).as_posix() for p in snap.rglob("*") if p.is_file()}
    assert files == {"raw/dhan/a.parquet", "nse/bhavcopy/raw/2026-12-01.csv", "manifest.json"}
    assert rep["copied"] == 2 and rep["linked"] == 0
    man = json.loads((snap / "manifest.json").read_text())
    assert set(man["files"]) == {"raw/dhan/a.parquet", "nse/bhavcopy/raw/2026-12-01.csv"}
    assert len(man["files"]["raw/dhan/a.parquet"]["sha256"]) == 64


def test_second_snapshot_links_unchanged_files_and_copies_only_changes(data, tmp_path):
    first = bk.backup_data(data, tmp_path / "bk", now=T0)
    (data / "nse" / "bhavcopy" / "raw" / "2026-12-02.csv").write_bytes(b"day2")
    (data / "raw" / "dhan" / "a.parquet").write_bytes(b"AAAAB")  # changed
    second = bk.backup_data(data, tmp_path / "bk", now=T0 + timedelta(days=1))
    assert (second["copied"], second["linked"]) == (2, 1)
    a, b = Path(first["snapshot_dir"]), Path(second["snapshot_dir"])
    rel = "nse/bhavcopy/raw/2026-12-01.csv"
    assert os.path.samefile(a / rel, b / rel)  # no second copy of the unchanged file
    assert (a / "raw/dhan/a.parquet").read_bytes() == b"AAAA"  # the older snapshot keeps its version


def test_retention_keeps_the_newest_n(data, tmp_path):
    for i in range(4):
        bk.backup_data(data, tmp_path / "bk", now=T0 + timedelta(days=i), keep=2)
    names = sorted(p.name for p in (tmp_path / "bk").iterdir())
    assert names == ["data-20261212-163000", "data-20261213-163000"]
    # the surviving snapshots are complete although they hard-link to deleted ones
    assert (tmp_path / "bk" / names[0] / "raw/dhan/a.parquet").read_bytes() == b"AAAA"


def test_restore_check_finds_a_damaged_file(data, tmp_path):
    rep = bk.backup_data(data, tmp_path / "bk", now=T0)
    snap = Path(rep["snapshot_dir"])
    assert bk.verify_data_backup(snap, sample=10, seed=1)["passed"]
    (snap / "raw/dhan/a.parquet").write_bytes(b"ROT!")
    bad = bk.verify_data_backup(snap, sample=10, seed=1)
    assert not bad["passed"] and bad["bad"] == ["raw/dhan/a.parquet"]


def test_cli_backup_data_and_restore_check(data, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ALGO_DATA_DIR", str(data))
    cli.main(["backup", "--data", "--target", str(tmp_path / "bk"), "--restore-check"])
    out = json.loads(capsys.readouterr().out)
    assert out["data_backup"]["copied"] == 2 and out["restore_check"]["passed"]


def test_data_health_reports_the_newest_backup_age(data, tmp_path):
    from algo_dashboard.data.calendar import NSECalendar
    from algo_dashboard.services import data_health

    home = tmp_path / "home"
    now = datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc)
    row = data_health._data_backup(home, now)
    assert row["status"] == "missing" and row["monitored"] is False  # none yet: nothing to alert on
    bk.backup_data(data, home / "Backups" / "algo-dashboard" / "data", now=now - timedelta(days=1))
    assert data_health._data_backup(home, now)["status"] == "green"
    assert data_health._data_backup(home, now + timedelta(days=5))["status"] == "amber"
    assert NSECalendar() is not None


def test_nightly_backs_up_before_the_checks():
    from datetime import date

    from algo_dashboard.ops.nightly import build_steps

    names = [s.name for s in build_steps("algod", date(2026, 12, 10))]
    assert names.index("data-backup") == names.index("data-reconcile") - 1
    step = next(s for s in build_steps("algod", date(2026, 12, 10)) if s.name == "data-backup")
    assert step.argv == ["algod", "backup", "--data"]


def test_generate_launchd_prints_the_wake_line(tmp_path, capsys):
    cli.main(["generate-launchd", "--out-dir", str(tmp_path / "agents")])
    out = json.loads(capsys.readouterr().out)
    assert out["pmset"] == "sudo pmset repeat wakeorpoweron MTWRF 21:55:00" and out["written"]
