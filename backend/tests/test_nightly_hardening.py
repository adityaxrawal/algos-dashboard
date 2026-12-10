"""Fix plan P2-2 / P2-3: the nightly run is locked, recovers a run that died, times out each step and retries once
(D-11: 5 minutes later, for exit 1, 3 and timeouts; never for 2 = token or 4 = budget)."""

from __future__ import annotations

import json
import sys
import threading
import time
from datetime import date, datetime, timezone

import pytest

from algo_dashboard.ops import nightly
from algo_dashboard.ops.nightly import (
    TIMEOUT_RC,
    SubprocessRunner,
    build_steps,
    nightly_lock,
    run_nightly,
)

TODAY = date(2026, 12, 4)
NOW = datetime(2026, 12, 4, 16, 30, tzinfo=timezone.utc)


class Runner:
    """`codes` maps a step's argv[1] to the exit codes of its successive attempts (default 0)."""

    def __init__(self, codes=None):
        self.codes = {k: list(v) for k, v in (codes or {}).items()}
        self.calls: list[tuple[str, float | None]] = []

    def capture(self, argv):
        return 0, ""

    def run(self, argv, log, timeout_s=None):
        self.calls.append((argv[1], timeout_s))
        pending = self.codes.get(argv[1])
        return pending.pop(0) if pending else 0


def _run(tmp_path, runner, slept=None):
    return run_nightly(tmp_path, "algod", runner, now=lambda: NOW, today=TODAY,
                       sleep=(slept.append if slept is not None else lambda s: None))


def _status(tmp_path):
    return json.loads((tmp_path / "logs" / nightly.STATUS_FILE).read_text())


class _HoldLock:
    def __init__(self, logs):
        self.logs, self.taken, self.release = logs, threading.Event(), threading.Event()
        self.t = threading.Thread(target=self._hold, daemon=True)

    def _hold(self):
        with nightly_lock(self.logs):
            self.taken.set()
            self.release.wait(10)

    def __enter__(self):
        self.t.start()
        assert self.taken.wait(5)

    def __exit__(self, *a):
        self.release.set()
        self.t.join(5)


def test_a_second_run_while_one_runs_is_busy_and_writes_nothing(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / nightly.STATUS_FILE).write_text(json.dumps({"state": "running", "steps": []}))
    runner = Runner()
    with _HoldLock(logs):
        st = _run(tmp_path, runner)
    assert st["state"] == "busy" and runner.calls == []
    assert _status(tmp_path) == {"state": "running", "steps": []}


def test_a_run_that_died_is_reported_interrupted_by_the_next_one(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / nightly.STATUS_FILE).write_text(json.dumps(
        {"state": "running", "started_at": "2026-12-03T16:30:00+00:00", "steps": [{"name": "nse-fetch", "rc": 0}]}))
    st = _run(tmp_path, Runner())
    assert st["state"] == "ok"
    assert st["previous"] == {"state": "interrupted", "started_at": "2026-12-03T16:30:00+00:00", "steps_done": 1}
    assert "interrupted" in (logs / f"nightly-{TODAY.isoformat()}.log").read_text()


def test_data_health_shows_a_dead_running_status_as_interrupted(tmp_path):
    from algo_dashboard.services.data_health import _nightly

    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / nightly.STATUS_FILE).write_text(json.dumps({"state": "running", "steps": []}))
    assert _nightly(tmp_path, NOW, tmp_path)["state"] == "interrupted"
    with _HoldLock(logs):
        assert _nightly(tmp_path, NOW, tmp_path)["state"] == "running"


def test_each_step_has_a_timeout():
    t = {s.name: s.timeout_s for s in build_steps("algod", TODAY)}
    assert t["nse-fetch"] == 2 * 3600 and t["data-sync"] == 6 * 3600
    assert t["data-audit"] == 2 * 3600  # fix plan P4-2: it reads the whole option cache (D-25)
    assert t["data-backup"] == 2 * 3600  # fix plan P8-2: copies what changed under data/
    assert all(v == 30 * 60 for k, v in t.items() if k not in ("nse-fetch", "data-sync", "data-audit", "data-backup"))


def test_the_runner_gets_the_step_timeout(tmp_path):
    runner = Runner()
    _run(tmp_path, runner)
    assert ("data-sync", 6 * 3600) in runner.calls


@pytest.mark.parametrize("first", [1, 3, TIMEOUT_RC])
def test_a_failed_step_is_retried_once_after_five_minutes(tmp_path, first):
    slept: list[float] = []
    runner = Runner({"nse-prices": [first, 0]})
    st = _run(tmp_path, runner, slept)
    step = next(s for s in st["steps"] if s["name"] == "nse-prices")
    assert step["rc"] == 0 and step["attempts"] == [first, 0] and slept == [300]
    assert st["state"] == "ok"


def test_a_step_failing_twice_fails_the_run(tmp_path):
    st = _run(tmp_path, Runner({"nse-prices": [1, 1]}))
    step = next(s for s in st["steps"] if s["name"] == "nse-prices")
    assert step["rc"] == 1 and step["attempts"] == [1, 1] and st["state"] == "failed"


@pytest.mark.parametrize("code", [2, 4])
def test_token_and_budget_failures_are_not_retried(tmp_path, code):
    slept: list[float] = []
    runner = Runner({"data-sync": [code, 0]})
    st = _run(tmp_path, runner, slept)
    step = next(s for s in st["steps"] if s["name"] == "data-sync")
    assert step["attempts"] == [code] and slept == [] and st["state"] == "failed"


def test_subprocess_runner_kills_a_step_past_its_timeout(tmp_path):
    t0 = time.monotonic()
    with (tmp_path / "log").open("w") as log:
        rc = SubprocessRunner().run([sys.executable, "-c", "import time; time.sleep(30)"], log, timeout_s=0.5)
    assert rc == TIMEOUT_RC and time.monotonic() - t0 < 10
    assert "timed out" in (tmp_path / "log").read_text()


def test_cli_nightly_exits_3_when_a_run_is_in_progress(tmp_path, monkeypatch):
    from algo_dashboard import cli

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_health_alerts", lambda *a, **kw: pytest.fail("no alerts for a busy run"))
    with _HoldLock(tmp_path / "logs"), pytest.raises(SystemExit) as exc:
        cli.main(["nightly"])
    assert exc.value.code == 3


def test_an_interrupted_run_turns_the_health_summary_red():
    from algo_dashboard.services.data_health import _summary

    assert _summary([], {"state": "interrupted"}, {})["red"] == ["nightly"]
