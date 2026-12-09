"""LIB-* endpoints (M29.4): the strategy library catalog and batches of §6.2 gate runs (docs/api/reference.md)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header
from pydantic import BaseModel, ConfigDict, Field

from ..services import gate_batch
from ..services.library import library_catalog, trials_total
from .common import db, idempotent, research_dir, runner

router = APIRouter(prefix="/api/v1")


class BatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy_ids: list[str] = Field(..., min_length=1, max_length=50)


class HoldoutBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy_id: str = Field(..., min_length=1, max_length=64)
    underlying: str | None = Field(default=None, max_length=32)


@router.get("/library")
def get_library() -> dict[str, Any]:
    """LIB-01 — one row per strategy: plugin, prereg, trials, gate status, funnel stage and one line per gated underlying
    (latest gate run + data coverage); `trials_total` = trials across the library (each prereg once)."""
    rows = library_catalog(db(), research_dir=research_dir())
    return {"items": rows, "trials_total": trials_total(rows)}


@router.get("/library/estimate")
def get_estimate(strategy_ids: str) -> dict[str, Any]:
    """LIB-08 — before a batch: engine runs, full-window runs, estimated seconds and any data gap per planned run."""
    from ..config import Settings

    ids = [s.strip() for s in strategy_ids.split(",") if s.strip()]
    return {"items": gate_batch.estimate_batch(db(), research_dir(), ids, Settings.load())}


@router.get("/library/batches")
def list_batches(limit: int = 20) -> dict[str, Any]:
    """LIB-02 — the latest gate batches with their runs."""
    return {"items": gate_batch.list_batches(db(), max(1, min(limit, 100)))}


@router.post("/library/batches", status_code=202)
def post_batch(body: BatchBody, idempotency_key: str | None = Header(default=None)) -> dict[str, Any]:
    """LIB-03 — queue a gate batch for the given strategies (202 + batch id + job id)."""
    payload = body.model_dump()
    return idempotent(idempotency_key, "library:batch", payload, lambda: gate_batch.start_batch(
        db(), research_dir(), body.strategy_ids, runner(), requested_by="api"))


@router.get("/library/batches/{batch_id}")
def get_batch(batch_id: int) -> dict[str, Any]:
    """LIB-04 — a batch, its Settings snapshot and its runs (summary)."""
    return gate_batch.get_batch(db(), batch_id)


@router.post("/library/batches/{batch_id}/cancel")
def cancel_batch(batch_id: int) -> dict[str, Any]:
    """LIB-05 — stop between grid points; finished runs stay."""
    return gate_batch.cancel_batch(db(), batch_id, runner())


@router.post("/library/batches/{batch_id}/resume", status_code=202)
def resume_batch(batch_id: int, idempotency_key: str | None = Header(default=None)) -> dict[str, Any]:
    """LIB-06 — re-queue a cancelled or interrupted batch; runs that finished are skipped."""
    return idempotent(idempotency_key, f"library:resume:{batch_id}", {},
                      lambda: gate_batch.resume_batch(db(), research_dir(), batch_id, runner()))


@router.post("/library/holdout", status_code=202)
def post_holdout(body: HoldoutBody, idempotency_key: str | None = Header(default=None)) -> dict[str, Any]:
    """LIB-09 (M31.2) — queue the one §6.3 hold-out run of a strategy (and underlying) that passed §6.2; refused (409)
    before a pass, after its run, or while data is missing."""
    from ..services import holdout_run

    payload = body.model_dump()
    return idempotent(idempotency_key, "library:holdout", payload, lambda: holdout_run.start(
        db(), research_dir(), body.strategy_id, body.underlying, runner()))


class PaperBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy_id: str = Field(..., min_length=1, max_length=64)
    underlying: str | None = Field(default=None, max_length=32)
    params: dict[str, Any] | None = None  # only to be refused when it differs from the gate's selected parameters


@router.post("/library/paper", status_code=201)
def post_paper(body: PaperBody, idempotency_key: str | None = Header(default=None)) -> dict[str, Any]:
    """LIB-10 (M31.3) — create (not start) the paper deployment of a line whose hold-out run passed."""
    from ..services import gated_paper
    from .deployments import get_service

    return idempotent(idempotency_key, "library:paper", body.model_dump(), lambda: gated_paper.create(
        db(), get_service(), research_dir(), body.strategy_id, body.underlying, params=body.params))


@router.get("/library/runs/{run_id}")
def get_run(run_id: int) -> dict[str, Any]:
    """LIB-07 — one gate run: verdict, checks, folds, grid, OOS equity, the report markdown, the selected parameters'
    trades, the prereg text and its ledger rows."""
    from ..config import Settings

    return gate_batch.get_run(db(), run_id, research_dir(), Settings.load().data_dir)
