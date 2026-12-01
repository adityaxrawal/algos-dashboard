"""MKT-* endpoints: read-only market display data for the UI chrome."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from ..services import market_indices

router = APIRouter(prefix="/api/v1")


@router.get("/market/indices")
def market_indices_get() -> dict[str, Any]:
    """MKT-01 — NIFTY / BANKNIFTY / INDIA VIX last price, previous close and change (Dhan, cached 5 s)."""
    return market_indices.get_indices()
