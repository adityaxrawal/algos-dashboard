"""Versioned API surface (`/api/v1`) — see docs/API_SPEC.md.

Mounted by `algo_dashboard.api`. Routers import the app's JobRunner
singleton lazily (via `common.runner()`) to avoid circular imports.
"""

from fastapi import APIRouter

from .instruments import router as instruments_router
from .market_data import router as market_data_router
from .system import router as system_router

router = APIRouter()
router.include_router(system_router)
router.include_router(instruments_router)
router.include_router(market_data_router)

__all__ = ["router"]
