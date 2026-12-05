"""RES-* endpoints (research runs) and BT-11 (Monte Carlo on a finished backtest) — docs/api/reference.md."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter

from ..errors import AppError
from ..services import backtest as bt_svc
from ..services import research as rs_svc
from ..services.research_guard import ResearchGuard
from .common import data_dir, now_iso, research_dir, runner
from .schemas import MonteCarloRequest, ResearchRequest

router = APIRouter(prefix="/api/v1")


@router.post("/research", status_code=202)
def create_research(body: ResearchRequest) -> dict[str, Any]:
    """RES-01 — queue an optimisation or walk-forward run (validated before queueing)."""
    params = body.model_dump()
    rc = rs_svc.validate_research_request(params)  # 400/412 before anything queues
    guard = ResearchGuard(research_dir())
    plan = guard.plan_research(rc)
    flags = guard.check(plan)  # 409 HOLDOUT_LOCKED (PRC-1)
    run_id = f"rs-{uuid.uuid4().hex[:12]}"
    params["run_id"] = run_id
    new = runner().submit("research", rs_svc.run_research, params, params=params)
    guard.commit(plan, rc["kind"], run_id)  # PRC-2: every distinct configuration of the grid is a trial
    return {"run_id": run_id, "job_id": new["job_id"], "status": "queued", "submitted_at": now_iso(),
            "holdout_read": flags["holdout_read"]}


@router.get("/research/binding")
def research_binding(strategy_id: str) -> dict[str, Any]:
    """RES-05 — the strategy's pre-registration, hold-out lock, gate status and recorded trial count (or nulls)."""
    return ResearchGuard(research_dir()).binding_info(strategy_id)


@router.post("/research/trial-preview")
def trial_preview(body: dict[str, Any]) -> dict[str, Any]:
    """RES-06 — what submitting this request would do: hold-out locked?, and how many new ledger trials it adds."""
    guard = ResearchGuard(research_dir())
    kind, req = str(body.get("kind") or "backtest"), body.get("request")
    if not isinstance(req, dict):
        raise AppError("request must be an object", error_code="INVALID_PARAMS", http_status=400)
    if kind == "backtest":
        plan = guard.plan_backtest(bt_svc.validate_request(req))
    elif kind == "research":
        plan = guard.plan_research(rs_svc.validate_research_request(req))
    else:
        raise AppError("kind must be 'backtest' or 'research'", error_code="INVALID_PARAMS", http_status=400)
    return guard.preview(plan)


@router.get("/research")
def list_research() -> dict[str, Any]:
    """RES-02 — research history, newest first."""
    return {"items": rs_svc.list_research(data_dir())}


@router.get("/research/{run_id}")
def get_research(run_id: str) -> dict[str, Any]:
    """RES-03 — full result (trials, overfitting stats, folds, stitched OOS equity)."""
    return rs_svc.load_research(data_dir(), run_id)


@router.delete("/research/{run_id}", status_code=204)
def delete_research(run_id: str) -> None:
    """RES-04 — delete a research artifact."""
    rs_svc.delete_research(data_dir(), run_id)


@router.post("/backtests/{run_id}/monte-carlo")
def backtest_monte_carlo(run_id: str, body: MonteCarloRequest) -> dict[str, Any]:
    """BT-11 — Monte Carlo resampling of a finished run's trades or daily returns (sync, seeded)."""
    bt_svc.load_manifest(data_dir(), run_id)  # 404 for unknown runs
    return rs_svc.monte_carlo_for_run(data_dir(), run_id, body.model_dump())
