"""M33.4 — CMD-* endpoints against a fake `algod`: list, run (Idempotency-Key, typed confirm), follow, cancel, history,
data status, recipes."""

from __future__ import annotations

import shlex
import sys
import time

import pytest
import requests
from test_m1_data_layer import _LocalUvicorn, v1_env  # noqa: F401 - fixture

from algo_dashboard.db import Database


@pytest.fixture
def api(v1_env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ALGOD_COMMAND", shlex.join([sys.executable, "-m", "algo_dashboard.testing.fake_algod"]))
    monkeypatch.setenv("FAKE_ALGOD_SLOW", "")
    for k in ("FAKE_ALGOD_EXIT", "FAKE_ALGOD_SLEEP", "FAKE_ALGOD_LEAK"):
        monkeypatch.delenv(k, raising=False)
    from algo_dashboard.api import app

    with _LocalUvicorn(app) as srv:
        yield srv.base_url + "/api/v1", v1_env


def _until_done(base: str, job_id: str, timeout: float = 20.0) -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        body = requests.get(f"{base}/data/commands/runs/{job_id}", timeout=10).json()
        if body["status"] not in ("queued", "running"):
            return body
        time.sleep(0.1)
    raise AssertionError("run did not finish")


def _post(base: str, path: str, body: dict | None = None, key: str | None = "k"):
    headers = {"Idempotency-Key": key} if key else {}
    return requests.post(f"{base}{path}", json=body or {}, headers=headers, timeout=10)


def test_list_has_every_group_command_recipe_and_context(api):
    base, _ = api
    body = requests.get(f"{base}/data/commands", timeout=10).json()
    names = {c["name"] for c in body["commands"]}
    assert {"nse-fetch", "data-sync", "data-status", "nightly", "universe-lock"} <= names and "db-init" not in names
    assert body["groups"] == ["Dhan", "NSE & universes", "F&O", "Checks", "Backup & jobs"]
    assert {r["name"] for r in body["recipes"]} >= {"data-update", "data-check", "data-everything"}
    assert {e["name"] for e in body["excluded"]} >= {"db-init", "sudo pmset"}
    assert set(body["context"]) == {"market_open", "nightly_running", "bulk_lock_holder", "token", "active"}
    nse = next(c for c in body["commands"] if c["name"] == "nse-fetch")
    assert nse["args"][0]["name"] == "datasets" and nse["args"][0]["positional"] and nse["last_run"] is None


def test_run_follow_and_history(api):
    base, _data_dir = api
    assert _post(base, "/data/commands/data-status/runs", {"fields": {"json": True}}, key=None).status_code == 400
    r = _post(base, "/data/commands/data-status/runs", {"fields": {"json": True}}, key="run-1")
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["command"] == "data-status" and job["preview"] == ["algod data-status --json"]
    replay = _post(base, "/data/commands/data-status/runs", {"fields": {"json": True}}, key="run-1")
    assert replay.headers.get("Idempotency-Replayed") == "true" and replay.json()["job_id"] == job["job_id"]
    done = _until_done(base, job["job_id"])
    assert done["status"] == "completed" and done["exit_code"] == 0 and "fake algod" in done["log"]["text"]
    page = requests.get(f"{base}/data/commands/runs/{job['job_id']}?offset=0", timeout=10).json()["log"]
    assert page["offset"] == 0 and page["next_offset"] == page["size"]
    hist = requests.get(f"{base}/data/commands/runs?command=data-status", timeout=10).json()
    assert hist["items"][0]["job_id"] == job["job_id"] and hist["ledger"] == []
    assert requests.get(f"{base}/data/commands/runs?state=nope", timeout=10).status_code == 400
    listed = requests.get(f"{base}/data/commands", timeout=10).json()
    last = next(c for c in listed["commands"] if c["name"] == "data-status")["last_run"]
    assert last["job_id"] == job["job_id"] and last["state"] == "completed" and last["source"] == "dashboard"
    assert requests.get(f"{base}/data/commands/runs/nope", timeout=10).status_code == 404


def test_bad_fields_unknown_command_and_confirm(api):
    base, data_dir = api
    bad = _post(base, "/data/commands/nse-fetch/runs", {"fields": {"datasets": ["bhavcopy"], "from_": "--x"}}, key="b1")
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "INVALID_PARAMS"
    assert _post(base, "/data/commands/db-init/runs", {}, key="b2").status_code == 404
    assert _post(base, "/data/commands/data-status/runs", {"argv": ["; rm"]}, key="b3").status_code == 400
    need = _post(base, "/data/commands/universe-lock/runs", {"fields": {"name": "x-pit"}}, key="b4")
    assert need.status_code == 400 and need.json()["error"]["details"]["reason"] == "confirm_required"
    ok = _post(base, "/data/commands/universe-lock/runs", {"fields": {"name": "x-pit"}, "confirm": "universe-lock"},
               key="b5")
    assert ok.status_code == 200
    _until_done(base, ok.json()["job_id"])
    with Database(data_dir / "algo.db").connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'data_command.run'").fetchone()[0] == 1


def test_cancel_a_long_run(api, monkeypatch):
    base, _ = api
    monkeypatch.setenv("FAKE_ALGOD_SLEEP", "60")
    job = _post(base, "/data/commands/data-verify/runs", {}, key="c1").json()
    second = _post(base, "/data/commands/data-verify/runs", {}, key="c2")
    assert second.status_code == 409 and second.json()["error"]["details"]["job_id"] == job["job_id"]
    time.sleep(0.5)
    assert requests.post(f"{base}/data/commands/runs/{job['job_id']}/cancel", timeout=10).status_code == 200
    assert _until_done(base, job["job_id"])["status"] == "cancelled"
    assert requests.post(f"{base}/data/commands/runs/{job['job_id']}/cancel", timeout=10).status_code == 409


def test_recipe_and_data_status(api):
    base, data_dir = api
    assert _post(base, "/data/recipes/nope/runs", {}, key="r0").status_code == 404
    job = _post(base, "/data/recipes/data-check/runs", {}, key="r1").json()
    assert job["recipe"] and len(job["argv"]) == 6
    assert _until_done(base, job["job_id"], timeout=60)["status"] == "completed"
    assert list((data_dir / "reports").glob("data-check-*.txt"))
    st = requests.get(f"{base}/data/status?section=nightly&section=margins", timeout=30).json()
    assert set(st["sections"]) == {"nightly", "margins"} and "summary" in st
    assert requests.get(f"{base}/data/status?section=bogus", timeout=10).status_code == 400


def test_server_start_settles_a_run_that_finished_while_it_was_down(v1_env, monkeypatch):  # noqa: F811
    import json
    import subprocess

    from algo_dashboard.clock import utc_iso

    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    log = v1_env / "logs" / "ui" / "data-health-x.log"
    log.parent.mkdir(parents=True)
    log.write_text("fake algod: data-health\n")
    exit_file = log.with_suffix(".exit.json")
    exit_file.write_text(json.dumps({"exit_code": 1, "steps": []}))
    db = Database(v1_env / "algo.db")
    params = {"command": "data-health", "argv": [["data-health"]], "pid": gone.pid, "log": str(log),
              "exit_file": str(exit_file)}
    with db.transaction() as conn:
        conn.execute("INSERT INTO jobs (job_id, job_type, status, progress_pct, params_json, created_at, updated_at) "
                     "VALUES ('cmd1', 'command', 'running', 0, ?, ?, ?)", (json.dumps(params), utc_iso(), utc_iso()))
    from algo_dashboard.api import app

    with _LocalUvicorn(app) as srv:
        base = srv.base_url + "/api/v1"
        done = _until_done(base, "cmd1")
    assert done["status"] == "failed" and done["exit_code"] == 1 and "partial" in done["meaning"]
