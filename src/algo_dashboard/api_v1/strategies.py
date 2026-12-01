"""STR-01..07: strategy registry, parameter schema, presets."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Response

from ..errors import AppError
from ..services import presets as preset_svc
from ..strategies import registry as strategy_registry
from .common import db, page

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
