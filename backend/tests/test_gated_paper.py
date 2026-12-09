"""M31.3 — a paper deployment from a gated config (owner 2026-12-09): only after the underlying's §6.3 hold-out run
passed; the gate's selected parameters (a change is a new prereg), Settings sleeve capital, the spec's instruments and
timeframe; stamped with the §6.2 pass config hash (PRC-4); one per underlying; created, not started."""

from __future__ import annotations

import pytest
from test_fno_backtest import fno_env  # noqa: F401
from test_gate_runner import toy  # noqa: F401
from test_holdout_run import _lab
from test_research_service import env  # noqa: F401

from algo_dashboard.errors import AppError
from algo_dashboard.research.ledger import ResearchLedger, config_hash
from algo_dashboard.services import app_settings, gated_paper
from algo_dashboard.services.deployments import DeploymentService

IDX = "IDX_I|TESTIDX|EQUITY|13|||"
GATE_CFG = {"strategy": "toy-index-call", "capital": "250000", "params": {"threshold": 0.0}}


def _seed(db):
    with db.transaction() as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(instruments)")]
        row = {"instrument_id": IDX, "symbol": "TESTIDX", "name": "Test index", "segment": "IDX_I", "instrument_type": "EQUITY",
               "security_id": "13", "lot_size": 1, "tick_size": 0.05, "margin_pct": 1.0, "kind": "index"}
        row = {k: v for k, v in row.items() if k in cols}
        for c in cols:
            if c not in row and c in ("synced_at", "updated_at", "created_at"):
                row[c] = "2026-01-01T00:00:00Z"
        conn.execute(f"INSERT INTO instruments ({','.join(row)}) VALUES ({','.join('?' for _ in row)})", list(row.values()))  # nosec B608 - placeholders / constant identifiers only


def _held(research, verdict="pass"):
    ResearchLedger(research / "ledger.md").record("toy-hold", {**GATE_CFG, "holdout_window": "w"}, "§6.3 hold-out run",
                                                  "w", "r", verdict, final=True)
    return research


@pytest.fixture
def lab(toy, tmp_path):  # noqa: F811
    _seed(toy["db"])
    return {**toy, "svc": DeploymentService(toy["db"], toy["settings"])}


def test_no_paper_before_the_hold_out_run_passed(lab, tmp_path):
    for research, why in ((_lab(tmp_path / "a"), "hold-out run"), (_held(_lab(tmp_path / "b"), "fail"), "failed its hold-out"),
                          (_lab(tmp_path / "c", gate="fail"), "failed §6.2")):
        with pytest.raises(AppError) as e:
            gated_paper.create(lab["db"], lab["svc"], research, "toy-index-call", None)
        assert e.value.http_status == 409 and why in e.value.message, e.value.message


def test_the_deployment_takes_the_gated_config(lab, tmp_path):
    dep = gated_paper.create(lab["db"], lab["svc"], _held(_lab(tmp_path)), "toy-index-call", None)
    assert dep["mode"] == "paper" and dep["state"] == "created"
    assert dep["params"] == {"threshold": 0.0} and dep["timeframe"] == "5m"
    assert dep["capital"] == str(app_settings.sleeve_capital(lab["db"], "fno"))  # Settings, not the gate row's
    assert dep["instrument_ids"] == [IDX] and dep["fno"]["underlyings"][0]["symbol"] == "TESTIDX"
    assert dep["config_hash"] == config_hash(GATE_CFG)
    assert dep["gate"] == {"prereg": "toy-hold", "underlying": ""}


def test_edited_parameters_are_refused(lab, tmp_path):
    with pytest.raises(AppError) as e:
        gated_paper.create(lab["db"], lab["svc"], _held(_lab(tmp_path)), "toy-index-call", None, params={"threshold": 5.0})
    assert e.value.http_status == 409 and "new prereg" in e.value.message
    # the same values are not an edit
    assert gated_paper.create(lab["db"], lab["svc"], _held(_lab(tmp_path / "s")), "toy-index-call", None,
                              params={"threshold": 0.0})["params"] == {"threshold": 0.0}


def test_one_open_deployment_per_gated_config(lab, tmp_path):
    research = _held(_lab(tmp_path))
    first = gated_paper.create(lab["db"], lab["svc"], research, "toy-index-call", None)
    with pytest.raises(AppError) as e:
        gated_paper.create(lab["db"], lab["svc"], research, "toy-index-call", None)
    assert e.value.http_status == 409 and first["deployment_id"] in e.value.message
    with lab["db"].transaction() as conn:
        conn.execute("UPDATE deployments SET state = 'stopped' WHERE deployment_id = ?", (first["deployment_id"],))
    assert gated_paper.create(lab["db"], lab["svc"], research, "toy-index-call", None)["deployment_id"] != first["deployment_id"]


def test_an_unsynced_instrument_is_refused_with_the_fix(toy, tmp_path):  # noqa: F811
    svc = DeploymentService(toy["db"], toy["settings"])
    with pytest.raises(AppError) as e:
        gated_paper.create(toy["db"], svc, _held(_lab(tmp_path)), "toy-index-call", None)
    assert e.value.http_status == 409 and "TESTIDX" in e.value.message and "F3" in e.value.message


def test_paper_readiness_for_the_library_line(lab, tmp_path):
    research = _lab(tmp_path)
    assert gated_paper.readiness(lab["db"], research, "toy-index-call", "")["ok"] is False
    _held(research)
    assert gated_paper.readiness(lab["db"], research, "toy-index-call", "") == {"ok": True, "why": "", "deployment_id": None}
    dep = gated_paper.create(lab["db"], lab["svc"], research, "toy-index-call", None)
    r = gated_paper.readiness(lab["db"], research, "toy-index-call", "")
    assert r["ok"] is False and r["deployment_id"] == dep["deployment_id"]
