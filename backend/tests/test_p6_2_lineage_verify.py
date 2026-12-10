"""Fix plan P6-2 — lineage and verification: a raw Dhan file's manifest line names the data run that wrote it
(`data_run`), and `algod data-verify` re-hashes the raw NSE files against the ingest ledger and the raw Dhan files
against their manifest. Exit 1 on any mismatch or missing file."""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timezone

import pandas as pd
import pytest

from algo_dashboard import cli
from algo_dashboard.clock import SimulatedClock
from algo_dashboard.data import nse_archives as na
from algo_dashboard.data.raw_store import RawStore
from algo_dashboard.db import Database
from algo_dashboard.services import data_verify

D = date(2026, 12, 2)


def _bars():
    idx = pd.DatetimeIndex(pd.to_datetime(["2026-12-02 03:45"], utc=True))
    return pd.DataFrame({"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10}, index=idx)


def test_manifest_lines_carry_the_run_id_only_when_a_run_is_active(tmp_path, monkeypatch):
    raw = RawStore(tmp_path)
    monkeypatch.delenv("ALGOD_RUN_ID", raising=False)
    raw.write_bars("daily", "AAA", _bars(), security_id="1")
    monkeypatch.setenv("ALGOD_RUN_ID", "42")
    raw.write_bars("daily", "BBB", _bars(), security_id="2")
    first, second = raw.manifest("daily")
    assert "data_run" not in first and second["data_run"] == 42


def test_run_recorded_exports_the_run_id_while_the_command_runs(tmp_path, monkeypatch):
    from algo_dashboard.cli import job
    from algo_dashboard.config import Settings

    seen = {}
    job.run_recorded("nse-fetch", ["nse-fetch"], Settings(data_dir=tmp_path),
                     lambda: seen.update(run=os.environ.get("ALGOD_RUN_ID")))
    assert seen["run"] and "ALGOD_RUN_ID" not in os.environ


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ALGOD_RUN_ID", raising=False)
    db = Database(tmp_path / "algo.db")
    arch = na.NSEArchive(tmp_path, db, clock=SimulatedClock(datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc)), delay_s=0)
    arch._write_parsed("fo_ban", D, pd.DataFrame({"symbol": ["A"]}))
    raw_path = tmp_path / "nse" / "fo_ban" / "raw" / "2026-12-02.csv"
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_bytes(b"SYMBOL\nA\n")
    import hashlib

    arch._record(na.IngestResult("fo_ban", D, "ok", 1, hashlib.sha256(b"SYMBOL\nA\n").hexdigest()), raw_path)
    RawStore(tmp_path).write_bars("daily", "AAA", _bars(), security_id="1")
    return tmp_path, raw_path


def test_clean_data_verifies(env):
    root, _ = env
    rep = data_verify.verify_all(root, Database(root / "algo.db"))
    assert rep["ok"] and rep["nse"]["checked"] == 1 and rep["raw"]["checked"] == 1


def test_a_changed_nse_file_and_a_missing_raw_bar_file_are_found(env):
    root, raw_path = env
    raw_path.write_bytes(b"SYMBOL\nTAMPERED\n")
    entry = RawStore(root).manifest("daily")[0]
    f = root / "raw" / "dhan" / "bars_daily" / entry["file"]
    f.chmod(0o644)
    f.unlink()
    rep = data_verify.verify_all(root, Database(root / "algo.db"))
    assert not rep["ok"]
    assert rep["nse"]["bad"] == ["fo_ban 2026-12-02"] and rep["raw"]["missing"] == [f"dhan/bars_daily/{entry['file']}"]


def test_cli_exit_code(env, capsys):
    cli.main(["data-verify"])
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["ok"] is True
    _, raw_path = env
    raw_path.write_bytes(b"x")
    with pytest.raises(SystemExit) as ei:
        cli.main(["data-verify"])
    assert ei.value.code == 1
