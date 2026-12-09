"""M23.3 (QS-MON-05; owner 2026-12-09): a manual pause, stop, resume or size change needs a written reason, stored in the
deployment journal and the audit log. The size factor (0, 1] scales new entries only — exits are never cut — so the
edge-decay monitor (M23.1) can halve a deployment and the owner restore it, with a reason."""

from __future__ import annotations

import json

import pytest
from test_deployments import _create, svc  # noqa: F401

from algo_dashboard.errors import AppError
from algo_dashboard.execution.runner import scale_entry
from algo_dashboard.types import OrderIntent, Side


def test_scale_entry_halves_new_exposure_in_whole_lots_and_never_touches_exits():
    buy = OrderIntent("NIFTYCE", Side.BUY, 150)
    assert scale_entry(buy, position=0, lot=75, factor=0.5).quantity == 75
    assert scale_entry(OrderIntent("X", Side.BUY, 7), position=0, lot=1, factor=0.5).quantity == 3
    assert scale_entry(OrderIntent("X", Side.BUY, 75), position=0, lot=75, factor=0.5) is None  # under a lot: no entry
    assert scale_entry(OrderIntent("X", Side.SELL, 10), position=10, lot=1, factor=0.5).quantity == 10  # an exit
    assert scale_entry(OrderIntent("X", Side.SELL, 4), position=-6, lot=1, factor=0.5).quantity == 2  # adding to a short
    assert scale_entry(buy, position=0, lot=75, factor=1.0) is buy


def test_size_factor_needs_a_reason_and_is_journaled(svc):  # noqa: F811
    d = _create(svc)
    assert d["size_factor"] == 1.0
    with pytest.raises(AppError):
        svc.set_size_factor(d["deployment_id"], 0.5, reason="")
    for bad in (0, 1.5, -1, "x"):
        with pytest.raises(AppError):
            svc.set_size_factor(d["deployment_id"], bad, reason="testing a bad factor")
    out = svc.set_size_factor(d["deployment_id"], 0.5, reason="edge below the band", actor="edge-monitor")
    assert out["size_factor"] == 0.5
    with svc.db.connection() as conn:
        audit = conn.execute("SELECT actor, details_json FROM audit_log WHERE action = 'deployment.size_factor'").fetchone()
        logs = [r[0] for r in conn.execute("SELECT message FROM deployment_logs WHERE deployment_id = ?", (d["deployment_id"],))]
    assert audit["actor"] == "edge-monitor" and json.loads(audit["details_json"])["reason"] == "edge below the band"
    assert any("size factor 1 -> 0.5" in m and "edge below the band" in m for m in logs)


def test_pause_stop_and_resume_carry_the_reason_into_the_journal(svc):  # noqa: F811
    d = _create(svc)
    svc.start(d["deployment_id"])
    svc.pause(d["deployment_id"], reason="news event at 14:00")
    svc.start(d["deployment_id"], reason="news passed, resuming")
    svc.stop(d["deployment_id"], reason="end of the experiment")
    with svc.db.connection() as conn:
        rows = {r["action"]: json.loads(r["details_json"]) for r in conn.execute(
            "SELECT action, details_json FROM audit_log WHERE target = ? ORDER BY id", (d["deployment_id"],))}
        logs = " | ".join(r[0] for r in conn.execute("SELECT message FROM deployment_logs WHERE deployment_id = ?", (d["deployment_id"],)))
    assert rows["deployment.pause"]["reason"] == "news event at 14:00"
    assert rows["deployment.resume"]["reason"] == "news passed, resuming"
    assert rows["deployment.stop"]["reason"] == "end of the experiment"
    assert "news event at 14:00" in logs and "end of the experiment" in logs


def test_the_api_refuses_a_manual_intervention_without_a_reason():
    from algo_dashboard.api_v1.deployments import require_reason

    with pytest.raises(AppError) as e:
        require_reason({})
    assert e.value.http_status == 400 and "reason" in e.value.message
    with pytest.raises(AppError):
        require_reason({"reason": "  ok "})
    assert require_reason({"reason": " risk off today "}) == "risk off today"


def test_the_worker_reads_the_factor_from_the_deployment_row(svc, tmp_path):  # noqa: F811
    from algo_dashboard.execution.paper_worker import PaperWorker

    d = _create(svc)
    w = PaperWorker(d, db=svc.db, feed=None, journal_root=tmp_path / "j")
    assert w.size_factor() == 1.0
    svc.set_size_factor(d["deployment_id"], 0.5, reason="edge below the band")
    w._sf_at = -1e9  # past the 10 s cache
    assert w.size_factor() == 0.5
