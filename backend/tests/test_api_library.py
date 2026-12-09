"""M29.4 — LIB-* endpoints: the library catalog, gate batches (202 + job, Idempotency-Key, cancel/resume) and one gate
run with its checks, folds, grid, OOS equity and report. A fake gate stands in for the real one (no market data)."""

from __future__ import annotations

import json
import re
import shutil
import socket
import threading
import time
from pathlib import Path

import pytest
import requests
import uvicorn

from algo_dashboard.paths import REPO_ROOT
from algo_dashboard.research.binding import GATE_MARK
from algo_dashboard.research.ledger import ResearchLedger
from algo_dashboard.services import gate_runner

PREREG = REPO_ROOT / "docs" / "research" / "prereg"


class _Client:
    """A live uvicorn on a free port (the API tests' pattern) with get/post on paths."""

    def __init__(self, app) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            self.base = f"http://127.0.0.1:{s.getsockname()[1]}"
            port = s.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        for _ in range(160):
            try:
                if requests.get(f"{self.base}/api/v1/health", timeout=0.5).status_code == 200:
                    return self
            except requests.RequestException:
                pass
            time.sleep(0.05)
        raise RuntimeError("uvicorn did not start")

    def __exit__(self, *_exc) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5)

    def get(self, path):
        return requests.get(self.base + path, timeout=10)

    def post(self, path, json=None, headers=None):
        return requests.post(self.base + path, json=json, headers=headers, timeout=10)


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr("algo_dashboard.services.gate_batch.data_gaps", lambda spec, settings: None)
    research = tmp_path / "research"
    (research / "prereg").mkdir(parents=True)
    for pid in ("idx-orb", "stk-vwap-rev"):
        shutil.copy(PREREG / f"{pid}.md", research / "prereg" / f"{pid}.md")
    (research / "prereg" / "registry.json").write_text(json.dumps({
        "default_holdout_start": "2025-12-01",
        "strategies": {"idx-orb": {"prereg": "idx-orb"}, "stk-vwap-rev": {"prereg": "stk-vwap-rev"}}}), encoding="utf-8")
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ALGO_RESEARCH_DIR", str(research))
    monkeypatch.delenv("ALGO_API_TOKEN", raising=False)
    import algo_dashboard.api as api_mod

    monkeypatch.setattr(api_mod, "_JOBS", None)

    def fake_gate(job, settings):
        report = research / "reports" / f"{job.prereg}-{job.spec.underlying or 'x'}.md"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("# fake report\n\n## Verdict (requirements §6.2): FAIL\n", encoding="utf-8")
        cfg = {"strategy": job.spec.strategy, **({"underlying": job.spec.underlying} if job.spec.underlying else {})}
        ResearchLedger(research / "ledger.md").record(job.prereg, cfg, f"{GATE_MARK}: fake", "w", "r", "fail")
        return {"verdict": "FAIL", "selected": {"z": 2}, "trials": 9, "checks": {"oos_sharpe": {"value": -1.0, "passed": False}},
                "missing_symbols": 0, "report": str(report), "data_hash": "d" * 16,
                "folds": [{"fold": 1, "oos_sharpe": -1.0}], "grid": [{"params": {"z": 2}, "sharpe": -1.0}],
                "oos_equity": [["2024-01-01", 1.0], ["2024-02-01", 0.9]], "warnings": ["survivor-only universe"],
                "costs": {"trades": 1, "gross_pnl": 100.0, "costs": 30.0, "net_pnl": 70.0}, "trades_path": str(_trades_file(job))}

    def _trades_file(job):
        folder = tmp_path / "data" / "research" / "gates" / f"{job.prereg}-{job.spec.underlying or 'x'}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "trades.csv").write_text("symbol,entry_ts,exit_ts,gross_pnl,costs,net_pnl\nNIFTY-X,2024-01-02,2024-01-03,100,30,70\n")
        return folder / "trades.csv"

    monkeypatch.setattr(gate_runner, "run_strategy_gate", fake_gate)
    from algo_dashboard.api import app

    with _Client(app) as client:
        yield client
    monkeypatch.setattr(api_mod, "_JOBS", None)


def _wait(client, batch_id, until=("done", "cancelled", "failed")):
    for _ in range(250):
        b = client.get(f"/api/v1/library/batches/{batch_id}").json()
        if b["status"] in until:
            return b
        time.sleep(0.02)
    raise AssertionError(f"batch {batch_id} stuck at {b['status']}")


def test_catalog_lists_every_plugin_with_its_stage(lab):
    items = {r["strategy_id"]: r for r in lab.get("/api/v1/library").json()["items"]}
    assert items["idx-orb"]["prereg"]["id"] == "idx-orb" and items["idx-orb"]["stage"] == "registered"
    assert items["idx-pdhl"]["prereg"] is None  # a plugin without a binding in this registry


def test_a_batch_is_queued_runs_and_reports_each_run(lab):
    r = lab.post("/api/v1/library/batches", json={"strategy_ids": ["idx-orb", "stk-vwap-rev"]},
                 headers={"Idempotency-Key": "k1"})
    assert r.status_code == 202, r.text
    bid = r.json()["batch_id"]
    assert r.json()["job_id"] and [x["underlying"] for x in r.json()["runs"]] == ["NIFTY", "BANKNIFTY", ""]
    b = _wait(lab, bid)
    assert b["status"] == "done" and b["settings_hash"] and {x["verdict"] for x in b["runs"]} == {"FAIL"}
    assert "checks" not in b["runs"][0]  # the batch view is a summary
    run = lab.get(f"/api/v1/library/runs/{b['runs'][0]['id']}").json()
    assert run["checks"]["oos_sharpe"]["passed"] is False and run["metrics"]["trials"] == 9
    assert run["metrics"]["folds"][0]["fold"] == 1 and run["metrics"]["grid"][0]["sharpe"] == -1.0
    assert run["metrics"]["oos_equity"][-1] == ["2024-02-01", 0.9]
    assert run["report_markdown"].startswith("# fake report")
    # M30.3: trades of the selected parameters, the prereg text and its ledger rows come with the run
    assert run["metrics"]["costs"]["net_pnl"] == 70.0 and run["metrics"]["warnings"] == ["survivor-only universe"]
    assert run["trades"] == [{"symbol": "NIFTY-X", "entry_ts": "2024-01-02", "exit_ts": "2024-01-03", "gross_pnl": 100.0,
                              "costs": 30.0, "net_pnl": 70.0}] and run["trades_total"] == 1
    assert run["prereg_markdown"].startswith("#") and any(r["decision"] == "fail" for r in run["ledger"])
    cfg = run["backtest_config"]  # "open in F4": the selected parameters as a normal BT-01 request
    assert cfg["strategy_id"] == "idx-orb" and cfg["params"]["z"] == 2 and cfg["fno"]["underlyings"][0]["symbol"] == "NIFTY"
    assert run["backtest_config_error"] is None
    lib = lab.get("/api/v1/library").json()
    assert lib["trials_total"] >= 0 and all("lines" in r for r in lib["items"])
    again = lab.post("/api/v1/library/batches", json={"strategy_ids": ["idx-orb", "stk-vwap-rev"]},
                     headers={"Idempotency-Key": "k1"})
    assert again.json()["batch_id"] == bid  # a replay does not start a second batch


def test_bad_requests(lab):
    assert lab.post("/api/v1/library/batches", json={"strategy_ids": ["idx-orb"]}).status_code == 400  # no key
    r = lab.post("/api/v1/library/batches", json={"strategy_ids": ["nope"]}, headers={"Idempotency-Key": "k2"})
    assert r.status_code == 400 and "nope" in r.text
    assert lab.get("/api/v1/library/batches/999").status_code == 404
    assert lab.get("/api/v1/library/runs/999").status_code == 404
    assert lab.post("/api/v1/library/batches/999/cancel").status_code == 404


def test_a_second_batch_of_a_gated_strategy_is_refused_per_run(lab):
    first = lab.post("/api/v1/library/batches", json={"strategy_ids": ["stk-vwap-rev"]}, headers={"Idempotency-Key": "a"})
    _wait(lab, first.json()["batch_id"])
    second = lab.post("/api/v1/library/batches", json={"strategy_ids": ["stk-vwap-rev"]}, headers={"Idempotency-Key": "b"})
    b = _wait(lab, second.json()["batch_id"])
    assert b["runs"][0]["status"] == "refused" and "already has a §6.2 gate row" in b["runs"][0]["error"]


def test_cancel_and_resume_a_finished_batch_are_harmless(lab):
    r = lab.post("/api/v1/library/batches", json={"strategy_ids": ["stk-vwap-rev"]}, headers={"Idempotency-Key": "c"})
    bid = r.json()["batch_id"]
    _wait(lab, bid)
    assert lab.post(f"/api/v1/library/batches/{bid}/cancel").json()["status"] == "done"
    res = lab.post(f"/api/v1/library/batches/{bid}/resume", headers={"Idempotency-Key": "c2"})
    assert res.status_code == 202 and _wait(lab, bid)["runs"][0]["status"] == "done"


def test_every_library_path_is_in_the_api_reference(lab):
    from algo_dashboard.api import app

    spec = (REPO_ROOT / "docs" / "api" / "reference.md").read_text(encoding="utf-8")
    documented = {(m, re.sub(r"\{[^}]+\}", "{}", p)) for m, p in re.findall(r"^\| LIB-\d{2} \| (GET|POST) `([^`]+)`", spec, re.MULTILINE)}
    have = {(m.upper(), re.sub(r"\{[^}]+\}", "{}", p)) for p, ops in app.openapi()["paths"].items() for m in ops
            if p.startswith("/api/v1/library")}
    assert have and have == documented


def test_report_path_outside_the_research_dir_is_not_served(lab, tmp_path):
    r = lab.post("/api/v1/library/batches", json={"strategy_ids": ["stk-vwap-rev"]}, headers={"Idempotency-Key": "d"})
    b = _wait(lab, r.json()["batch_id"])
    from algo_dashboard.api_v1.common import db

    with db().transaction() as conn:
        conn.execute("UPDATE gate_runs SET report_path = ? WHERE id = ?", (str(Path("/etc/hosts")), b["runs"][0]["id"]))
    assert lab.get(f"/api/v1/library/runs/{b['runs'][0]['id']}").json()["report_markdown"] is None


def test_estimate_lists_each_planned_run(lab):
    items = lab.get("/api/v1/library/estimate?strategy_ids=idx-orb,stk-vwap-rev").json()["items"]
    assert [(i["strategy_id"], i["underlying"]) for i in items] == [("idx-orb", "NIFTY"), ("idx-orb", "BANKNIFTY"),
                                                                     ("stk-vwap-rev", "")]
    assert all(i["engine_runs"] > i["grid_points"] and i["est_seconds"] is None for i in items)


def test_hold_out_run_is_refused_before_a_gate_pass_and_queued_after(lab, monkeypatch, tmp_path):
    """LIB-09 (M31.2): one hold-out run per prereg and underlying, only after its §6.2 pass."""
    r = lab.post("/api/v1/library/holdout", json={"strategy_id": "idx-orb", "underlying": "NIFTY"}, headers={"Idempotency-Key": "h0"})
    assert r.status_code == 409 and "§6.2" in r.json()["error"]["message"]
    research = tmp_path / "research"
    ResearchLedger(research / "ledger.md").record("idx-orb", {"strategy": "idx-orb", "underlying": "NIFTY", "params": {"z": 2}},
                                                  f"{GATE_MARK}: fake", "w", "r", "pass")
    seen = {}

    def fake(db, research_dir, sid, underlying, settings=None, *, run_id=None, log=None, today=None):
        from algo_dashboard.services import gate_batch as gb

        seen.update(sid=sid, underlying=underlying)
        gb._update(db, run_id, status="done", verdict="PASS", finished_at="2026-12-09T00:00:00Z")
        holdout_run._close_batch(db, run_id)
        return {"verdict": "PASS"}

    from algo_dashboard.services import holdout_run

    monkeypatch.setattr(holdout_run, "run_holdout", fake)
    r = lab.post("/api/v1/library/holdout", json={"strategy_id": "idx-orb", "underlying": "NIFTY"}, headers={"Idempotency-Key": "h1"})
    assert r.status_code == 202, r.text
    b = _wait(lab, r.json()["batch_id"])
    assert b["requested_by"] == "holdout" and b["runs"][0]["verdict"] == "PASS" and seen == {"sid": "idx-orb", "underlying": "NIFTY"}
    r = lab.post("/api/v1/library/holdout", json={"strategy_id": "idx-orb"}, headers={"Idempotency-Key": "h2"})
    assert r.status_code == 409 and "choose the underlying" in r.json()["error"]["message"]


def test_paper_from_a_gated_line_is_refused_until_its_hold_out_passed(lab, tmp_path):
    """LIB-10 (M31.3): the route refuses before the hold-out pass and names what is missing after it."""
    r = lab.post("/api/v1/library/paper", json={"strategy_id": "idx-orb", "underlying": "NIFTY"}, headers={"Idempotency-Key": "p0"})
    assert r.status_code == 409 and "hold-out" in r.json()["error"]["message"]
    led = ResearchLedger(tmp_path / "research" / "ledger.md")
    cfg = {"strategy": "idx-orb", "underlying": "NIFTY", "params": {"z": 2}}
    led.record("idx-orb", cfg, f"{GATE_MARK}: fake", "w", "r", "pass")
    led.record("idx-orb", {**cfg, "holdout_window": "w"}, "§6.3 hold-out run", "w", "r", "pass", final=True)
    r = lab.post("/api/v1/library/paper", json={"strategy_id": "idx-orb", "underlying": "NIFTY", "params": {"z": 3}},
                 headers={"Idempotency-Key": "p1"})
    assert r.status_code == 409 and "new prereg" in r.json()["error"]["message"]
    r = lab.post("/api/v1/library/paper", json={"strategy_id": "idx-orb", "underlying": "NIFTY"}, headers={"Idempotency-Key": "p2"})
    assert r.status_code == 409 and "F3" in r.json()["error"]["message"]  # no instrument master in this lab
    assert lab.post("/api/v1/library/paper", json={"strategy_id": "idx-orb"}).status_code == 400  # no key


def test_promotion_shows_paper_checks_and_queues_baselines(lab):
    """STR-08/STR-11 (M31.4): the review status carries the paper checks; the baseline route queues nothing without a
    gated paper deployment."""
    r = lab.get("/api/v1/strategies/idx-orb/promotion")
    assert r.status_code == 200 and "paper_checks" in r.json()
    r = lab.post("/api/v1/strategies/idx-orb/promotion/baseline")
    assert r.status_code == 202 and r.json() == {"items": []}
    assert lab.post("/api/v1/strategies/nope/promotion/baseline").status_code == 404
