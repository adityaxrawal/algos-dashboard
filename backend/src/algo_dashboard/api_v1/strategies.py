"""STR-01..07: strategy registry, parameter schema, presets."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Response

from ..errors import AppError
from ..services import presets as preset_svc
from ..strategies import registry as strategy_registry
from .common import data_dir, db, page, research_dir, runner

router = APIRouter(prefix="/api/v1")
_BODY_REQ = Body(...)


@router.get("/strategies")
def list_strategies() -> dict[str, Any]:
    """STR-01 — registered strategies (empty list by design until M6)."""
    return page(strategy_registry.summaries(), None, False)


def _detail(sid: str) -> dict[str, Any]:
    cls = strategy_registry.get(sid)
    if cls is None:
        raise AppError(f"Unknown strategy {sid!r}", error_code="NOT_FOUND", http_status=404)
    model = getattr(cls, "params_model", None)
    schema: dict[str, Any] = {}
    defaults: dict[str, Any] = {}
    if model is not None:
        schema = model.model_json_schema()
        inst = model()
        defaults = inst.model_dump()
    return {
        "strategy_id": sid,
        "name": str(getattr(cls, "name", sid)),
        "version": str(getattr(cls, "version", "0.0.0")),
        "summary": str(getattr(cls, "summary", "") or ""),
        "params_schema": schema,
        "defaults": defaults,
    }


@router.post("/strategies/scaffold")
def scaffold_preview(body: dict[str, Any] = _BODY_REQ) -> dict[str, Any]:
    """STR-10 — PREVIEW the plugin files `algod new-strategy` would write. Never writes: code is created from the CLI only."""
    from .. import scaffold

    return scaffold.preview(str(body.get("name") or "").strip(), str(body.get("kind") or "blank"))


@router.get("/strategies/{strategy_id}")
def strategy_detail(strategy_id: str) -> dict[str, Any]:
    """STR-02 — detail incl. parameter schema (JSON Schema, draft 2020-12)."""
    return _detail(strategy_id)


@router.get("/strategies/{strategy_id}/schema")
def strategy_schema(strategy_id: str) -> dict[str, Any]:
    """STR-03 — just the parameter JSON Schema + defaults (drives UI forms)."""
    detail = _detail(strategy_id)
    return {
        "schema": detail["params_schema"],
        "defaults": detail["defaults"],
        "version": detail["version"],
    }


@router.get("/strategies/{strategy_id}/presets")
def list_presets(strategy_id: str) -> dict[str, Any]:
    """STR-04"""
    return page(preset_svc.list_presets(db(), strategy_id), None, False)


@router.post("/strategies/{strategy_id}/presets", status_code=201)
def create_preset(strategy_id: str, body: dict[str, Any] = _BODY_REQ) -> dict[str, Any]:
    """STR-05 — params are validated against the strategy's parameter model."""
    return preset_svc.create_preset(db(), strategy_id, body.get("name"), body.get("params", {}))


@router.put("/strategies/{strategy_id}/presets/{preset_id}")
def update_preset(strategy_id: str, preset_id: str, body: dict[str, Any] = _BODY_REQ) -> dict[str, Any]:
    """STR-06"""
    return preset_svc.update_preset(db(), strategy_id, preset_id, body)


@router.delete("/strategies/{strategy_id}/presets/{preset_id}", status_code=204)
def delete_preset(strategy_id: str, preset_id: str) -> Response:
    """STR-07"""
    preset_svc.delete_preset(db(), strategy_id, preset_id)
    return Response(status_code=204)


@router.get("/strategies/{strategy_id}/promotion")
def promotion_status(strategy_id: str) -> dict[str, Any]:
    """Promotion gate for live: qualifying paper sessions + latest review."""
    from ..services import promotion

    if strategy_registry.get(strategy_id) is None:
        raise AppError(f"Unknown strategy {strategy_id!r}", error_code="NOT_FOUND", http_status=404)
    return promotion.gate_status(db(), strategy_id, data_dir=data_dir())  # M31.4: with the paper checks


@router.post("/strategies/{strategy_id}/promotion/baseline", status_code=202)
def promotion_baseline(strategy_id: str) -> dict[str, Any]:
    """M31.4 — queue the baseline backtest (the gated config over the paper window) of each gated paper deployment whose
    baseline is missing, failed or stale; already fresh or running ones are left alone."""
    from ..services import paper_checks

    if strategy_registry.get(strategy_id) is None:
        raise AppError(f"Unknown strategy {strategy_id!r}", error_code="NOT_FOUND", http_status=404)
    return {"items": paper_checks.start_baselines(db(), research_dir(), strategy_id, runner())}


@router.post("/strategies/{strategy_id}/promotion/review", status_code=201)
def promotion_review(strategy_id: str, body: dict[str, Any] = _BODY_REQ) -> dict[str, Any]:
    """Record an approve/reject review (approve needs the required qualifying paper sessions)."""
    from ..services import promotion

    if strategy_registry.get(strategy_id) is None:
        raise AppError(f"Unknown strategy {strategy_id!r}", error_code="NOT_FOUND", http_status=404)
    return promotion.submit_review(db(), strategy_id, body.get("decision"), body.get("reviewer"), body.get("notes"),
                                   drift_explanation=body.get("drift_explanation"), data_dir=data_dir())
