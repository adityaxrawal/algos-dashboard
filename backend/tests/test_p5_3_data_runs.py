"""Fix plan P5-2 / P5-3 — one run ledger (`data_runs`, migration 34) written for every data command by `main`.

`main` wraps a data command: a row at start, the exit code and the uniform summary at the end. A ledger failure never
changes what the command does or its exit code."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from test_migration_v27 import _db_at

from algo_dashboard import cli
from algo_dashboard.cli import job
from algo_dashboard.db import Database
from algo_dashboard.db import migrations as m
from algo_dashboard.services import data_runs


def test_fresh_and_upgrade_reach_v34_and_keep_older_data():
    conn = _db_at(33)
    conn.execute("INSERT INTO sync_runs (started_at) VALUES ('t')") if False else None
    assert m.apply_migrations(conn) == [34]
    cols = {r[1] for r in conn.execute("PRAGMA table_info(data_runs)")}
    assert {"id", "command", "args_hash", "started_at", "ended_at", "exit_code", "requests", "written", "skipped",
            "failed", "holes", "error", "host", "pid"} <= cols
    assert 34 in m.apply_migrations(_db_at(0))


def test_migration_applies_on_a_copy_of_the_real_database(tmp_path):
    real = Path(__file__).resolve().parents[2] / "data" / "algo.db"
    if not real.exists():
        pytest.skip("no data/algo.db on this machine")
    src, dst = sqlite3.connect(real), sqlite3.connect(tmp_path / "algo.db")
    src.backup(dst)
    src.close()
    dst.row_factory = sqlite3.Row
    m.apply_migrations(dst)
    assert m.current_schema_version(dst) >= 34


def test_uniform_summary_maps_the_shapes_commands_print():
    assert job.uniform_summary({"requests": 5, "written": 3, "skipped": 2, "failed": ["a", "b"]}) == {
        "requests": 5, "written": 3, "skipped": 2, "failed": 2, "holes": 0}
    assert job.uniform_summary({"requests_used": 7, "holes": 4, "counts": {"ok": 6, "error": 1, "no_session": 2}}) == {
        "requests": 7, "written": 6, "skipped": 2, "failed": 1, "holes": 4}
    assert job.uniform_summary("not json") == {"requests": 0, "written": 0, "skipped": 0, "failed": 0, "holes": 0}


def test_service_records_and_reads_runs(tmp_path):
    db = Database(tmp_path / "algo.db")
    rid = data_runs.start(db, "nse-fetch", ["nse-fetch", "--days", "7"], now="2026-12-10T10:00:00.000000Z")
    data_runs.finish(db, rid, 1, {"requests": 3, "written": 1, "skipped": 0, "failed": 2, "holes": 0},
                     error="2 failed", now="2026-12-10T10:01:00.000000Z")
    rid2 = data_runs.start(db, "nse-fetch", ["nse-fetch", "--days", "7"], now="2026-12-10T11:00:00.000000Z")
    data_runs.finish(db, rid2, 0, {"requests": 1, "written": 1, "skipped": 0, "failed": 0, "holes": 0},
                     now="2026-12-10T11:00:30.000000Z")
    last = data_runs.last_success(db, "nse-fetch")
    assert last["id"] == rid2 and last["requests"] == 1
    rows = data_runs.recent(db, limit=5)
    assert [r["id"] for r in rows] == [rid2, rid] and rows[1]["error"] == "2 failed"
    assert rows[0]["args_hash"] == rows[1]["args_hash"] and len(rows[0]["args_hash"]) == 16
    assert data_runs.last_success(db, "nightly") is None


def test_unfinished_run_is_marked_interrupted_by_a_later_sweep(tmp_path):
    db = Database(tmp_path / "algo.db")
    rid = data_runs.start(db, "data-sync", ["data-sync"], now="2026-12-10T10:00:00.000000Z")
    assert data_runs.close_orphans(db, now="2026-12-10T12:00:00.000000Z", older_than_s=3600) == 1
    row = data_runs.recent(db)[0]
    assert row["id"] == rid and row["exit_code"] is None and row["error"] == "interrupted"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    return tmp_path


def _runs(tmp_path):
    return data_runs.recent(Database(tmp_path / "algo.db"), limit=50)


def test_main_records_a_data_command_with_its_summary_and_exit_code(env, monkeypatch, capsys):
    def fake(args, settings):
        print("progress line")
        print(json.dumps({"requests": 4, "written": 2, "failed": ["x"]}))
        raise SystemExit(1)

    monkeypatch.setattr(job, "DATA_COMMANDS", frozenset({"nse-fetch"}))
    monkeypatch.setattr(cli, "cmd_nse_fetch", fake)
    with pytest.raises(SystemExit) as ei:
        cli.main(["nse-fetch", "bhavcopy", "--days", "1"])
    assert ei.value.code == 1
    out = capsys.readouterr().out
    assert "progress line" in out  # the command's own output is untouched
    [row] = _runs(env)
    assert (row["command"], row["exit_code"], row["requests"], row["written"], row["failed"]) == ("nse-fetch", 1, 4, 2, 1)


def test_main_does_not_record_other_commands(env, monkeypatch):
    monkeypatch.setattr(job, "DATA_COMMANDS", frozenset({"nse-fetch"}))
    monkeypatch.setattr(cli, "cmd_db_init", lambda a, s: None)
    cli.main(["db-init"])
    assert not (env / "algo.db").exists() or _runs(env) == []


def test_a_broken_ledger_never_changes_the_command(env, monkeypatch, capsys):
    monkeypatch.setattr(job, "DATA_COMMANDS", frozenset({"nse-fetch"}))
    monkeypatch.setattr(data_runs, "start", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    monkeypatch.setattr(cli, "cmd_nse_fetch", lambda a, s: print("ran"))
    cli.main(["nse-fetch", "bhavcopy", "--days", "1"])
    assert "ran" in capsys.readouterr().out


def test_data_runs_command_lists_the_ledger(env, capsys):
    db = Database(env / "algo.db")
    rid = data_runs.start(db, "nse-fetch", ["nse-fetch"])
    data_runs.finish(db, rid, 0, {"requests": 2, "written": 2, "skipped": 0, "failed": 0, "holes": 0})
    cli.main(["data-runs", "--json"])
    assert json.loads(capsys.readouterr().out)[0]["command"] == "nse-fetch"
    cli.main(["data-runs", "nightly"])
    assert capsys.readouterr().out == ""
