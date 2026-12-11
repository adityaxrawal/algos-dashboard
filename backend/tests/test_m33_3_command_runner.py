"""M33.3: the dashboard's command runner against a fake `algod` (prints, sleeps, exits with a chosen code): run, live
tail, cancel, exit codes 0-4 with their meaning, re-attach after a server restart, and the pre-checks."""

from __future__ import annotations

import fcntl
import json
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

from algo_dashboard.data.locks import BULK_LOCK_FILE, bulk_fetch_lock, bulk_lock_holder
from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.jobs import JobRunner
from algo_dashboard.ops.nightly import LOCK_FILE as NIGHTLY_LOCK
from algo_dashboard.services import command_runner as cr
from algo_dashboard.services.command_catalog import RECIPES

FAKE = [sys.executable, "-m", "algo_dashboard.testing.fake_algod"]


def _runner(data_dir: Path, *, market=True, token=None) -> cr.CommandRunner:
    db = lambda: Database(data_dir / "algo.db")
    jobs = JobRunner(db_factory=db)
    return cr.CommandRunner(lambda: jobs, lambda: data_dir, algod_fn=lambda: list(FAKE), market_open_fn=lambda: market,
                            token_fn=lambda: token or {"configured": True, "valid": True}, poll_s=0.05, kill_after_s=1.0)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    for k in ("FAKE_ALGOD_EXIT", "FAKE_ALGOD_SLEEP", "FAKE_ALGOD_LEAK"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("FAKE_ALGOD_SLOW", "")  # no command sleeps unless the test says so
    d = tmp_path / "data"
    d.mkdir()
    return d


def _wait(runner: cr.CommandRunner, job_id: str, timeout: float = 20.0) -> dict:
    runner.join(job_id, timeout)
    return runner.payload(job_id, with_log=True)


def _wait_for(pred, timeout: float = 10.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return
        time.sleep(0.05)
    raise AssertionError("condition not met in time")


def test_run_tails_the_log_and_records_the_exit(data_dir):
    r = _runner(data_dir)
    started = r.start("data-status", {"json": True})
    assert started["status"] == "running" and started["argv"] == [["data-status", "--json"]]
    assert started["preview"] == ["algod data-status --json"]
    done = _wait(r, started["job_id"])
    assert done["status"] == "completed" and done["exit_code"] == 0 and done["meaning"].startswith("OK")
    assert "fake algod: data-status --json" in done["log"]["text"]
    assert done["summary"] == {"requests": 3, "written": 2, "skipped": 0, "failed": 0, "holes": 0}
    assert done["steps"][0]["argv"] == ["data-status", "--json"] and done["steps"][0]["exit_code"] == 0
    live = r._jobs_fn().get(started["job_id"])
    assert any("fake algod: data-status --json" in line for line in live["logs"])
    log = data_dir / "logs" / "ui" / done["log_file"]
    assert log.is_file() and log.name.startswith("data-status-")
    with Database(data_dir / "algo.db").connection() as conn:
        params = json.loads(conn.execute("SELECT params_json FROM jobs WHERE job_id = ?", (started["job_id"],)).fetchone()[0])
    assert params["pid"] > 0 and params["log"] == str(log) and params["argv"] == [["data-status", "--json"]]


@pytest.mark.parametrize(("code", "status", "word"), [
    (0, "completed", "OK"), (1, "failed", "partial"), (2, "failed", "token"), (3, "failed", "busy"),
    (4, "failed", "budget"),
])
def test_exit_codes_and_their_meaning(data_dir, monkeypatch, code, status, word):
    monkeypatch.setenv("FAKE_ALGOD_EXIT", str(code))
    r = _runner(data_dir)
    done = _wait(r, r.start("data-health", {})["job_id"])
    assert (done["status"], done["exit_code"]) == (status, code)
    assert word in done["meaning"]


def test_cancel_stops_the_process_group(data_dir, monkeypatch):
    monkeypatch.setenv("FAKE_ALGOD_SLEEP", "60")
    r = _runner(data_dir)
    job = r.start("data-verify", {})
    _wait_for(lambda: "working" in (r.payload(job["job_id"], with_log=True)["log"]["text"]))
    r.cancel(job["job_id"])
    done = _wait(r, job["job_id"])
    assert done["status"] == "cancelled" and done["meaning"] == "cancelled"
    with Database(data_dir / "algo.db").connection() as conn:
        pid = json.loads(conn.execute("SELECT params_json FROM jobs WHERE job_id = ?", (job["job_id"],)).fetchone()[0])["pid"]
    assert not cr._alive(pid)
    with pytest.raises(AppError) as e:
        r.cancel(job["job_id"])
    assert e.value.http_status == 409


def test_secrets_in_output_are_redacted(data_dir, monkeypatch):
    monkeypatch.setenv("FAKE_ALGOD_LEAK", "1")
    r = _runner(data_dir)
    done = _wait(r, r.start("data-status", {})["job_id"])
    assert "eyJhbGciOiJIUzI1NiJ9" not in done["log"]["text"] and "[REDACTED" in done["log"]["text"]
    assert not any("eyJhbGciOiJIUzI1NiJ9" in line for line in r._jobs_fn().get(done["job_id"])["logs"])


def test_tail_reads_at_most_64k_and_pages_by_offset(tmp_path):
    log = tmp_path / "x.log"
    log.write_bytes(b"a" * 100_000 + b"\nEND\n")
    tail = cr.read_tail(log)
    assert tail["truncated"] and len(tail["text"]) == cr.TAIL_BYTES and tail["text"].endswith("END\n")
    first = cr.read_tail(log, offset=0)
    assert first["offset"] == 0 and first["next_offset"] == cr.TAIL_BYTES
    rest = cr.read_tail(log, offset=first["next_offset"])
    assert rest["next_offset"] == rest["size"]


def _orphan(r: cr.CommandRunner, monkeypatch) -> list:
    """Start runs whose monitor 'died with the server': only reap the process (launchd would)."""
    procs = []

    def no_watch(rec, *, proc, pid, log, exit_file, pos, plan=None):
        procs.append(proc)
        threading.Thread(target=proc.wait, daemon=True).start()

    monkeypatch.setattr(r, "_watch", no_watch)
    return procs


def test_reattach_after_restart_keeps_tailing_and_settles(data_dir, monkeypatch):
    monkeypatch.setenv("FAKE_ALGOD_SLEEP", "1.5")
    old = _runner(data_dir)
    _orphan(old, monkeypatch)
    job = old.start("data-audit", {})
    new = _runner(data_dir)  # the restarted server: a fresh JobRunner, same database
    assert JobRunner.recover_stale_jobs(Database(data_dir / "algo.db")) == 0  # command jobs are left for reattach
    assert new.reattach() == 1
    done = _wait(new, job["job_id"])
    assert done["status"] == "completed" and done["exit_code"] == 0
    assert any("re-attached" in line for line in new._jobs_fn().get(job["job_id"])["logs"])


def test_reattach_after_a_reboot_marks_the_run_interrupted(data_dir, monkeypatch):
    monkeypatch.setenv("FAKE_ALGOD_SLEEP", "60")
    old = _runner(data_dir)
    procs = _orphan(old, monkeypatch)
    job = old.start("data-audit", {})
    time.sleep(0.5)
    import os

    os.killpg(procs[0].pid, signal.SIGKILL)  # the Mac went down: no exit file
    _wait_for(lambda: procs[0].poll() is not None)
    new = _runner(data_dir)
    new.reattach()
    done = _wait(new, job["job_id"])
    assert done["status"] == "interrupted" and done["exit_code"] is None and "run it again" in done["error"]


def test_reattach_ignores_a_reused_pid(data_dir, monkeypatch):
    """After a reboot the run's old pid can belong to an unrelated process that leads its own group (launchd agents
    do): re-attach must not take it for the run, and nothing may signal it."""
    import subprocess

    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        monkeypatch.setenv("FAKE_ALGOD_SLEEP", "60")
        old = _runner(data_dir)
        procs = _orphan(old, monkeypatch)
        job = old.start("data-audit", {})
        import os

        os.killpg(procs[0].pid, signal.SIGKILL)  # the Mac went down
        _wait_for(lambda: procs[0].poll() is not None)
        db = Database(data_dir / "algo.db")
        with db.transaction() as conn:  # ...and after the reboot its pid went to `other`
            row = conn.execute("SELECT params_json FROM jobs WHERE job_id = ?", (job["job_id"],)).fetchone()
            params = {**json.loads(row[0]), "pid": other.pid}
            conn.execute("UPDATE jobs SET params_json = ? WHERE job_id = ?", (json.dumps(params), job["job_id"]))
        new = _runner(data_dir)
        new.reattach()
        done = _wait(new, job["job_id"], timeout=5.0)
        assert done["status"] == "interrupted"
        assert other.poll() is None  # untouched
    finally:
        other.kill()
        other.wait()


def test_refused_while_the_bulk_lock_is_held(data_dir):
    r = _runner(data_dir)
    logs = data_dir / "logs"
    with bulk_fetch_lock(logs, "fetch-history daily"):
        assert bulk_lock_holder(logs).startswith("fetch-history daily")
        with pytest.raises(AppError) as e:
            r.start("bars-backfill", {"universe": "nifty500-pit"})
        assert e.value.http_status == 409 and "fetch-history daily" in e.value.message
        assert e.value.details["reason"] == "bulk_lock"
        dry = r.start("bars-backfill", {"universe": "nifty500-pit", "dry_run": True})  # a dry run takes no lock
        assert _wait(r, dry["job_id"])["status"] == "completed"
        done = _wait(r, r.start("data-status", {})["job_id"])  # read-only checks still run
        assert done["status"] == "completed"
    assert bulk_lock_holder(logs) is None


def test_a_dashboard_bulk_run_holds_the_lock_from_the_start(data_dir, monkeypatch):
    """Two bulk commands pressed a moment apart: the first has not taken `bulk-fetch.lock` yet, so the file says free.
    The dashboard's own running bulk run counts as the holder (the fake algod never takes the lock at all)."""
    monkeypatch.setenv("FAKE_ALGOD_SLEEP", "60")
    r = _runner(data_dir)
    first = r.start("bars-backfill", {"universe": "nifty500-pit"})
    try:
        assert f"bars-backfill (dashboard run {first['job_id']})" == r.context()["bulk_lock_holder"]
        for name, fields in (("fetch-history", {}), ("data-sync", {"once": True})):
            with pytest.raises(AppError) as e:
                r.start(name, fields)
            assert e.value.details["reason"] == "bulk_lock" and first["job_id"] in e.value.message
        with pytest.raises(AppError) as e:
            r.start_recipe(RECIPES["data-dhan"])  # its data-sync step takes the lock
        assert e.value.details["reason"] == "bulk_lock"
        monkeypatch.setenv("FAKE_ALGOD_SLEEP", "0")
        dry = r.start("data-sync", {"dry_run": True})  # a dry run takes no lock
        assert _wait(r, dry["job_id"])["status"] == "completed"
    finally:
        r.cancel(first["job_id"])
        _wait(r, first["job_id"])
    assert r.context()["bulk_lock_holder"] is None


def test_refused_while_the_nightly_runs_except_read_only(data_dir):
    r = _runner(data_dir)
    logs = data_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / NIGHTLY_LOCK).open("a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        for name, fields in (("nightly", {}), ("nse-fetch", {"datasets": ["bhavcopy"], "since_last_ok": True})):
            with pytest.raises(AppError) as e:
                r.start(name, fields)
            assert e.value.details["reason"] == "nightly_running"
        _wait(r, r.start("data-health", {})["job_id"])
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    assert not (logs / BULK_LOCK_FILE).exists() or bulk_lock_holder(logs) is None


def test_a_second_run_of_the_same_command_is_refused(data_dir, monkeypatch):
    monkeypatch.setenv("FAKE_ALGOD_SLEEP", "60")
    r = _runner(data_dir)
    job = r.start("data-verify", {})
    with pytest.raises(AppError) as e:
        r.start("data-verify", {})
    assert e.value.details == {"reason": "already_running", "job_id": job["job_id"]}
    r.cancel(job["job_id"])
    _wait(r, job["job_id"])


def test_market_hours_and_token_prechecks(data_dir):
    closed = _runner(data_dir, market=False)
    with pytest.raises(AppError) as e:
        closed.start("option-spreads", {})
    assert e.value.details["reason"] == "market_closed" and e.value.http_status == 412
    with pytest.raises(AppError):
        closed.start("dhan-probe", {"step": "session"})
    _wait(closed, closed.start("dhan-probe", {"step": "eod"})["job_id"])  # the eod step is not a market-hours one
    _wait(closed, closed.start("margin-sample", {"force": True})["job_id"])  # 'force' = run outside hours anyway

    expired = _runner(data_dir, token={"configured": True, "valid": False})
    with pytest.raises(AppError) as e:
        expired.start("data-sync", {"once": True})
    assert e.value.details["reason"] == "token_expired"
    missing = _runner(data_dir, token={"configured": False, "valid": None})
    with pytest.raises(AppError) as e:
        missing.start("preflight", {})
    assert e.value.details["reason"] == "token_missing"
    _wait(expired, expired.start("data-catalog", {})["job_id"])  # local commands need no token


def test_risky_commands_need_the_typed_name_and_are_audited(data_dir):
    r = _runner(data_dir)
    with pytest.raises(AppError) as e:
        r.start("universe-lock", {"name": "nifty500-pit"})
    assert e.value.details["reason"] == "confirm_required"
    with pytest.raises(AppError):
        r.start("universe-lock", {"name": "nifty500-pit"}, confirm="universe")
    job = r.start("universe-lock", {"name": "nifty500-pit"}, confirm="universe-lock")
    _wait(r, job["job_id"])
    with Database(data_dir / "algo.db").connection() as conn:
        row = conn.execute("SELECT actor, action, target, details_json FROM audit_log WHERE action = "
                           "'data_command.run'").fetchone()
    assert (row["actor"], row["target"]) == ("dashboard", "universe-lock")
    assert json.loads(row["details_json"])["job_id"] == job["job_id"]
    _wait(r, r.start("nse-layout", {"action": "status"})["job_id"])  # status is not risky


def test_recipe_runs_its_steps_in_order_and_writes_the_report(data_dir):
    r = _runner(data_dir)
    job = r.start_recipe(RECIPES["data-check"])
    done = _wait(r, job["job_id"], timeout=60)
    assert done["status"] == "completed" and done["recipe"]
    assert [s["argv"][0] for s in done["steps"]] == [s.command for s in RECIPES["data-check"].steps]
    reports = list((data_dir / "reports").glob("data-check-*.txt"))
    assert len(reports) == 1 and "== step 6/6" in reports[0].read_text()
    hist = r.history(command="data-check")
    assert hist[0]["job_id"] == job["job_id"] and hist[0]["ledger"] == []


def test_recipe_skips_a_step_whose_file_is_missing(data_dir):
    from datetime import date

    steps = cr.recipe_steps(RECIPES["data-universe"], date(2026, 12, 11), data_dir)
    assert ["constituents-apply", "nifty500"] not in steps and ["constituents-apply", "nifty50"] in steps
    (data_dir / "nse/constituents/nifty500").mkdir(parents=True)
    (data_dir / "nse/constituents/nifty500/corrections.csv").write_text("x")
    assert ["constituents-apply", "nifty500"] in cr.recipe_steps(RECIPES["data-universe"], date(2026, 12, 11), data_dir)
    nse = cr.recipe_steps(RECIPES["data-nse"], date(2026, 12, 11), data_dir)
    assert ["nse-fetch", "fo_ban", "--from", "2008-01-01", "--to", "2026-12-12"] in nse


def test_history_joins_the_data_runs_ledger_by_pid(data_dir):
    r = _runner(data_dir)
    done = _wait(r, r.start("data-health", {})["job_id"])
    pid = done["steps"][0]["pid"]
    db = Database(data_dir / "algo.db")
    with db.transaction() as conn:
        conn.execute("INSERT INTO data_runs (command, args_hash, started_at, ended_at, exit_code, requests, written, "
                     "host, pid) VALUES ('data-health', 'x', ?, ?, 0, 5, 4, 'h', ?)",
                     (done["created_at"], done["finished_at"], pid))
    hist = r.history()
    assert hist[0]["ledger"][0]["requests"] == 5 and hist[0]["ledger"][0]["written"] == 4
    assert r.history(status="failed") == []


def test_old_dashboard_run_files_are_pruned_as_a_run(tmp_path):
    """data/logs/ui: a run's log, plan and exit files go together once all are older than 90 days; a run whose log is
    still being written (old plan, fresh log) and stray files are left alone."""
    import os

    ui = tmp_path / "ui"
    ui.mkdir()
    now = time.time()
    old = now - 91 * 86400

    def put(name: str, mtime: float) -> Path:
        p = ui / name
        p.write_text("x")
        os.utime(p, (mtime, mtime))
        return p

    gone = [put(f"nse-fetch-20260901T000000Z{s}", old) for s in (".log", ".plan.json", ".exit.json")]
    live = [put("bars-backfill-20260902T000000Z.plan.json", old), put("bars-backfill-20260902T000000Z.log", now)]
    recent = [put(f"data-status-20261210T000000Z{s}", now - 86400) for s in (".log", ".plan.json", ".exit.json")]
    stray = put(".x.exit.json.123", old)
    assert cr.prune_run_files(ui, max_age_days=90, now=now) == {"deleted_runs": 1}
    assert not any(p.exists() for p in gone)
    assert all(p.exists() for p in [*live, *recent, stray])
    assert cr.prune_run_files(tmp_path / "missing") == {"deleted_runs": 0}
