"""SET-03..05: per-segment cost-model settings."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body

from ..services import app_settings, cost_settings
from .common import db
from .schemas import CostSegmentUpdate

router = APIRouter(prefix="/api/v1")
_BODY_REQ = Body(...)


@router.get("/settings")
def get_settings() -> dict[str, Any]:
    """SET-01 — sanitized settings (secrets never returned), defaults and the calendar slice."""
    return app_settings.get_settings(db())


@router.put("/settings")
def put_settings(body: dict[str, Any] = _BODY_REQ) -> dict[str, Any]:
    """SET-02 — update defaults (timezone display, capital, slippage, session rules)."""
    return app_settings.put_settings(db(), body)


@router.get("/settings/cost-model")
def get_cost_model() -> dict[str, Any]:
    """SET-03 — defaults, stored overrides, effective values, segment map."""
    return cost_settings.get_settings(db())


@router.put("/settings/cost-model/{segment}")
def put_cost_model_segment(segment: str, body: CostSegmentUpdate) -> dict[str, Any]:
    """SET-04 — update one segment's charge fields (numbers >= 0)."""
    return cost_settings.put_segment_overrides(db(), segment, body.fields)


@router.delete("/settings/cost-model/{segment}")
def reset_cost_model_segment(segment: str) -> dict[str, Any]:
    """SET-05 — reset a segment back to the defaults from costs.py."""
    return cost_settings.reset_segment(db(), segment)
