"""Fix plan P7-1 — fault injection on the NSE fetcher (`algod nse-fetch`): kill mid-run, a 429 storm, a truncated file and a
full disk. Each scenario asserts what the plan promises: no partial file counts as done, the exit code follows the table, and
a rerun completes the work while asking for nothing already stored."""

from __future__ import annotations

import errno
import json
from dataclasses import replace
from datetime import datetime, timezone

import pandas as pd
import pytest

from algo_dashboard import cli
from algo_dashboard.clock import SimulatedClock
from algo_dashboard.data import nse_archives as na
from algo_dashboard.db import Database

FROM, TO = "2026-12-01", "2026-12-04"  # Tue..Fri: four sessions


class Fetcher:
    def __init__(self) -> None:
        self.calls = 0
        self.mode = "ok"
        self.kill_on = None

    def get(self, url):
        self.calls += 1
        if self.kill_on == self.calls:
            raise KeyboardInterrupt
        if self.mode == "429":
            return 429, b"slow down"
        return 200, b"SYMBOL\nA\n"


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    state = {"truncated": False}

    def parse(raw, d):
        if state["truncated"]:
            raise na.ParseError("file ends mid-row")
        return pd.DataFrame({"symbol": ["A"]})

    monkeypatch.setitem(na.DATASETS, "fo_ban", replace(na.DATASETS["fo_ban"], parse=parse))
    fetcher = Fetcher()
    db = Database(tmp_path / "algo.db")
    arch = na.NSEArchive(tmp_path, db, fetcher=fetcher, delay_s=0,
                         clock=SimulatedClock(datetime(2026, 12, 6, 4, 0, tzinfo=timezone.utc)), enforce_contracts=True)
    monkeypatch.setattr(cli, "_nse_archive", lambda s: arch)
    return tmp_path, arch, fetcher, state


def _run(capsys):
    code = 0
    try:
        cli.main(["nse-fetch", "fo_ban", "--from", FROM, "--to", TO])
    except SystemExit as exc:
        code = exc.code
    out = capsys.readouterr().out
    return code, (json.loads(out[out.index("{"):]) if "{" in out else {})


def _ok_days(arch):
    return [r["trade_date"] for r in arch.log("fo_ban") if r["status"] == "ok"]


def _raw_files(root):
    return sorted(p.name for p in (root / "nse" / "fo_ban" / "raw").glob("*")) if (root / "nse" / "fo_ban" / "raw").exists() else []


def test_kill_mid_run_keeps_finished_days_and_the_rerun_asks_only_for_the_rest(world, capsys):
    root, arch, fetcher, _ = world
    fetcher.kill_on = 3
    code, _ = _run(capsys)
    assert code == 130  # Ctrl-C / SIGINT
    assert _ok_days(arch) == ["2026-12-01", "2026-12-02"] and _raw_files(root) == ["2026-12-01.csv", "2026-12-02.csv"]
    fetcher.kill_on, fetcher.calls = None, 0
    code, summary = _run(capsys)
    assert code == 0 and summary["fo_ban"]["ok"] == 4 and fetcher.calls == 2  # the two stored days cost no request


def test_429_storm_is_a_partial_failure_and_stores_nothing(world, capsys):
    root, arch, fetcher, _ = world
    fetcher.mode = "429"
    code, summary = _run(capsys)
    assert code == 1 and summary["fo_ban"] == {"error": 4}  # exit 1 = some items failed, not 2 (token) or 4 (budget)
    assert _ok_days(arch) == [] and _raw_files(root) == []
    fetcher.mode = "ok"
    code, summary = _run(capsys)
    assert code == 0 and summary["fo_ban"]["ok"] == 4


def test_truncated_file_is_an_error_for_that_day_and_never_stored(world, capsys):
    root, arch, _, state = world
    state["truncated"] = True
    code, summary = _run(capsys)
    assert code == 1 and summary["fo_ban"] == {"error": 4} and _raw_files(root) == []
    assert all(r["error"].startswith("parse:") for r in arch.log("fo_ban"))
    state["truncated"] = False
    code, _ = _run(capsys)
    assert code == 0 and len(_ok_days(arch)) == 4


def test_disk_full_leaves_no_partial_file_and_the_rerun_completes(world, capsys, monkeypatch):
    root, arch, fetcher, _ = world
    real, n = na.atomic_write_bytes, {"calls": 0}

    def full_disk(path, data):
        n["calls"] += 1
        if n["calls"] == 2:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(path, data)

    monkeypatch.setattr(na, "atomic_write_bytes", full_disk)
    code, _ = _run(capsys)
    assert code == 1  # an unexpected error ends the command nonzero
    assert _ok_days(arch) == ["2026-12-01"] and _raw_files(root) == ["2026-12-01.csv"]  # day 2 left no file and no ledger row
    monkeypatch.setattr(na, "atomic_write_bytes", real)
    fetcher.calls = 0
    code, summary = _run(capsys)
    assert code == 0 and summary["fo_ban"]["ok"] == 4 and fetcher.calls == 3


def test_a_token_rejection_is_exit_2_not_a_partial_failure():
    from algo_dashboard.exit_codes import AUTH, BUDGET, PARTIAL, for_stop

    assert (PARTIAL, AUTH, BUDGET) == (1, 2, 4)
    assert for_stop("auth") == AUTH and for_stop("rate-limit") == PARTIAL and for_stop("daily-cap") == BUDGET
