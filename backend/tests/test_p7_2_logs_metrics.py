"""Fix plan P7-2 — structured logs and run metrics. A data command's log lines carry the ledger run id and the command
(JSON lines, `run_id` / `worker`), and `GET /api/v1/data/metrics` summarises the `data_runs` ledger with each dataset's lag."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

import pytest
import requests
from test_m1_data_layer import _LocalUvicorn, v1_env  # noqa: F401 - fixture

from algo_dashboard.cli import job
from algo_dashboard.config import Settings
from algo_dashboard.db import Database
from algo_dashboard.logging_setup import JsonLogFormatter
from algo_dashboard.services import data_runs


def test_log_lines_inside_a_recorded_run_carry_the_run_id_and_command(tmp_path):
    seen = []

    class H(logging.Handler):
        def emit(self, record):
            seen.append(json.loads(JsonLogFormatter().format(record)))

    log = logging.getLogger("algod.test.p7_2")
    log.setLevel(logging.INFO)
    log.addHandler(H())
    job.run_recorded("nse-fetch", ["nse-fetch"], Settings(data_dir=tmp_path), lambda: log.info("inside"))
    log.info("outside")
    inside, outside = seen
    assert inside["run_id"] == f"data-{data_runs.recent(Database(tmp_path / 'algo.db'))[0]['id']}"
    assert inside["worker"] == "nse-fetch" and outside["run_id"] is None and outside["worker"] is None


def _seed(db):
    t0 = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
    for i, (cmd, code, req, wrote, failed) in enumerate([("nse-fetch", 0, 6, 5, 0), ("nse-fetch", 1, 4, 1, 3),
                                                         ("data-sync", 0, 900, 40, 0)]):
        at = (t0 + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M:%S.000000Z")
        end = (t0 + timedelta(hours=i, minutes=2)).strftime("%Y-%m-%dT%H:%M:%S.000000Z")
        rid = data_runs.start(db, cmd, [cmd], now=at)
        data_runs.finish(db, rid, code, {"requests": req, "written": wrote, "skipped": 0, "failed": failed, "holes": 0}, now=end)


def test_metrics_aggregate_per_command(tmp_path):
    db = Database(tmp_path / "algo.db")
    _seed(db)
    m = data_runs.metrics(db, days=30, now="2026-12-10T00:00:00.000000Z")
    by = {r["command"]: r for r in m["by_command"]}
    assert by["nse-fetch"]["runs"] == 2 and by["nse-fetch"]["failed_runs"] == 1 and by["nse-fetch"]["requests"] == 10
    assert by["nse-fetch"]["last_exit_code"] == 1 and by["nse-fetch"]["avg_seconds"] == 120
    assert m["totals"] == {"runs": 3, "failed_runs": 1, "requests": 910, "written": 46, "failed_items": 3}
    assert data_runs.metrics(db, days=1, now="2026-12-20T00:00:00.000000Z")["totals"]["runs"] == 0


@pytest.fixture
def api(v1_env):  # noqa: F811
    from algo_dashboard.api import app

    with _LocalUvicorn(app) as srv:
        yield srv.base_url + "/api/v1", Database(v1_env / "algo.db")


def test_metrics_endpoint(api):
    base, db = api
    _seed(db)
    r = requests.get(f"{base}/data/metrics", params={"days": 365}, timeout=10)
    assert r.status_code == 200
    body = r.json()
    assert body["totals"]["runs"] == 3 and {d["id"] for d in body["lag"]} >= {"dhan_daily", "bhavcopy"}
    assert all({"id", "status", "lag_days"} <= set(d) for d in body["lag"])
