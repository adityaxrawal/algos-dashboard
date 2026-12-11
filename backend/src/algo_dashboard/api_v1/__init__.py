"""Versioned API surface (`/api/v1`) — see docs/api/reference.md.

Mounted by `algo_dashboard.api`. Routers import the app's JobRunner
singleton lazily (via `common.runner()`) to avoid circular imports.
"""

from fastapi import APIRouter

from .account import router as account_router
from .alerts import router as alerts_router
from .backtests import router as backtests_router
from .broker import router as broker_router
from .data_commands import router as data_commands_router
from .data_health import router as data_health_router
from .data_sync import router as data_sync_router
from .deployments import get_service
from .deployments import router as deployments_router
from .fno import router as fno_router
from .instruments import router as instruments_router
from .library import router as library_router
from .market import router as market_router
from .market_data import router as market_data_router
from .realtime import hub
from .realtime import router as realtime_router
from .reports import router as reports_router
from .research import router as research_router
from .risk import router as risk_router
from .settings import router as settings_router
from .strategies import router as strategies_router
from .system import list_jobs, system_status
from .system import router as system_router
from .universes import router as universes_router

router = APIRouter()
router.include_router(system_router)
router.include_router(instruments_router)
router.include_router(market_data_router)
router.include_router(data_health_router)
router.include_router(data_sync_router)
router.include_router(data_commands_router)
router.include_router(market_router)
router.include_router(broker_router)
router.include_router(account_router)
router.include_router(backtests_router)
router.include_router(research_router)
router.include_router(universes_router)
router.include_router(fno_router)
router.include_router(reports_router)
router.include_router(strategies_router)
router.include_router(library_router)
router.include_router(deployments_router)
router.include_router(risk_router)
router.include_router(alerts_router)
router.include_router(settings_router)
router.include_router(realtime_router)

# RT-01 snapshot providers (state as-of-current-seq on connect/resume)
hub.set_snapshot_provider("jobs", list_jobs)


def _system_snapshot() -> dict:
    from ..services import data_sync
    from .common import db

    return {**system_status(), "data_sync": data_sync.progress(db())}


def _market_snapshot() -> dict:
    from ..services.live_capture import active_status

    feed = hub.latest("live_feed")
    return {"live": active_status(), "feed": feed["data"] if feed else None}


hub.set_snapshot_provider("system", _system_snapshot)
hub.set_snapshot_provider("market", _market_snapshot)
for _channel in ("deployment", "positions", "pnl", "orders"):
    hub.set_snapshot_provider(_channel, lambda c=_channel: get_service().stream_snapshot(c))

__all__ = ["router"]
