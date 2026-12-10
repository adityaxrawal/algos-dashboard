"""DEP-01..06: deployment lifecycle (docs/api/reference.md §4.2, state machine §4.4)."""

from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter, Body, Header, Query
from pydantic import BaseModel, ConfigDict

from ..config import Settings
from ..errors import AppError
from ..services.deployments import DeploymentService
from .common import data_dir, db, decode_cursor, encode_cursor, idempotent, page

router = APIRouter(prefix="/api/v1")
_BODY_NONE = Body(default=None)
_BODY_REQ = Body(...)

_SERVICE: DeploymentService | None = None
_LOCK = threading.Lock()


def _default_factory(deployment: dict[str, Any]):
    """Worker for a deployment, in its own process when `DEPLOYMENT_ISOLATION=process` (else a thread)."""
    worker = _inner_worker(deployment)
    settings = Settings.load()
    if settings.deployment_isolation == "process":
        from ..execution.isolated import IsolatedWorker

        return IsolatedWorker(worker, clock_spec={"kind": "sim_session"} if settings.simulated_feed else None)
    return worker


def _inner_worker(deployment: dict[str, Any]):
    """LiveWorker (Dhan broker) for live, PaperWorker otherwise."""
    if deployment["mode"] == "live":
        from ..execution.live_worker import LiveWorker
        from ..services import broker as broker_svc

        return LiveWorker(
            deployment,
            db=db(),
            client=broker_svc.live_client(),
            journal_root=data_dir() / "deployments" / deployment["deployment_id"] / "journal",
        )
    from ..data.dhan_client import DhanClient
    from ..execution.feed import DhanQuoteFeed
    from ..execution.paper_worker import PaperWorker

    settings = Settings.load()
    feed = None
    label = None
    clock = None
    if settings.simulated_feed:
        from ..execution.feed import SimulatedQuoteFeed

        feed = lambda instruments: SimulatedQuoteFeed(instruments)
        label = SimulatedQuoteFeed.LABEL
    elif settings.has_dhan_credentials:
        client = DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)
        feed = lambda instruments: DhanQuoteFeed(client, instruments)
    return PaperWorker(
        deployment,
        db=db(),
        feed=feed,
        journal_root=data_dir() / "deployments" / deployment["deployment_id"] / "journal",
        feed_label=label,
        clock=clock,
    )


def _simulated_session_clock():
    """Demo/e2e only: an always-in-session IST clock (11:00 today + elapsed) so the loop never idles or closes."""
    import time

    import pandas as pd

    start = time.monotonic()
    base = pd.Timestamp.now(tz="Asia/Kolkata").normalize() + pd.Timedelta(hours=11)
    return lambda: base + pd.Timedelta(seconds=time.monotonic() - start)


def get_service() -> DeploymentService:
    global _SERVICE
    if _SERVICE is None:
        with _LOCK:
            if _SERVICE is None:
                _SERVICE = DeploymentService(db(), _default_factory)
    return _SERVICE


def set_service(service: DeploymentService | None) -> None:
    """Swap the singleton (tests, app shutdown)."""
    global _SERVICE
    with _LOCK:
        _SERVICE = service


class DeploymentCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    strategy_id: str
    mode: str = "paper"
    params: dict[str, Any] = {}
    instrument_ids: list[str] = []  # or `universe`: today's members of a point-in-time universe
    universe: str | None = None
    source_run_id: str | None = None  # PRC-4: the backtest run this deploys (its config hash is looked up, never sent)
    capital: str
    session: dict[str, Any] = {}
    risk: dict[str, Any] = {}
    sizing: dict[str, Any] = {}
    fno: dict[str, Any] = {}
    allow_overnight: bool = False
    timeframe: str | None = None  # M31.3: one of the plugin's `timeframes`; None = its only one, else 5m


@router.post("/deployments", status_code=201)
def create_deployment(body: DeploymentCreate) -> dict[str, Any]:
    """DEP-01"""
    return get_service().create(body.model_dump())


@router.get("/deployments")
def list_deployments(
    mode: str | None = None, state: str | None = None, limit: int = 50, cursor: str | None = None
) -> dict[str, Any]:
    """DEP-02"""
    limit = max(1, min(limit, 200))
    cur = decode_cursor(cursor)
    after = (str(cur["c"]), str(cur["i"])) if cur.get("c") and cur.get("i") else None
    items, has_more = get_service().list(mode=mode, state=state, limit=limit, after=after)
    nxt = encode_cursor({"c": items[-1]["created_at"], "i": items[-1]["deployment_id"]}) if has_more and items else None
    return page(items, nxt, has_more)


@router.get("/deployments/{deployment_id}")
def get_deployment(deployment_id: str) -> dict[str, Any]:
    """DEP-03"""
    return get_service().get(deployment_id)


def require_reason(payload: dict[str, Any] | None) -> str:
    """M23.3 (QS-MON-05): a manual pause, stop, resume or size change carries a written reason (journal + audit)."""
    why = str((payload or {}).get("reason") or "").strip()
    if len(why) < 5:
        raise AppError("a reason is required for a manual intervention (≥ 5 characters)", error_code="INVALID_PARAMS",
                       http_status=400, details={"field": "reason"})
    return why


@router.post("/deployments/{deployment_id}/start")
def start_deployment(
    deployment_id: str,
    body: dict[str, Any] | None = _BODY_NONE,
    idempotency_key: str | None = Header(default=None),
):
    """DEP-04 — start (paper); also resumes a paused deployment (a resume needs a `reason`, M23.3)."""
    payload = body or {}

    def run():
        svc = get_service()
        why = require_reason(payload) if svc.get(deployment_id)["state"] == "paused" else None
        return svc.start(deployment_id, confirm_token=payload.get("confirm_token"), reason=why)

    return idempotent(idempotency_key, f"start:{deployment_id}", payload, run)


@router.post("/deployments/{deployment_id}/confirmations")
def live_confirmation(
    deployment_id: str, body: dict[str, Any] = _BODY_REQ, idempotency_key: str | None = Header(default=None)
):
    """Step 2 of the live start flow: typed "<strategy_id> LIVE" → one-time `confirm_token` (TTL 60 s, audited)."""
    return idempotent(
        idempotency_key, f"confirm:{deployment_id}", body,
        lambda: get_service().issue_confirmation(deployment_id, body.get("typed")),
    )


@router.post("/deployments/{deployment_id}/pause")
def pause_deployment(
    deployment_id: str,
    body: dict[str, Any] | None = _BODY_NONE,
    idempotency_key: str | None = Header(default=None),
):
    """DEP-05 — pause new entries; open positions stay managed. Needs a `reason` (M23.3)."""
    return idempotent(
        idempotency_key, f"pause:{deployment_id}", body or {},
        lambda: get_service().pause(deployment_id, reason=require_reason(body)),
    )


@router.post("/deployments/{deployment_id}/stop")
def stop_deployment(
    deployment_id: str,
    body: dict[str, Any] | None = _BODY_NONE,
    idempotency_key: str | None = Header(default=None),
):
    """DEP-06"""
    payload = body or {}
    return idempotent(
        idempotency_key,
        f"stop:{deployment_id}",
        payload,
        lambda: get_service().stop(deployment_id, square_off=bool(payload.get("square_off", True)), reason=require_reason(payload)),
    )


@router.post("/deployments/{deployment_id}/size")
def size_deployment(
    deployment_id: str,
    body: dict[str, Any] = _BODY_REQ,
    idempotency_key: str | None = Header(default=None),
):
    """DEP-14 (M23.3) — set the size factor (0, 1] new entries are scaled by, with a `reason`; exits are never cut."""
    return idempotent(
        idempotency_key, f"size:{deployment_id}", body,
        lambda: get_service().set_size_factor(deployment_id, body.get("size_factor"), require_reason(body)),
    )


@router.get("/deployments/{deployment_id}/preflight")
def deployment_preflight(deployment_id: str) -> dict[str, Any]:
    """DEP-07"""
    return get_service().preflight(deployment_id)


@router.get("/deployments/{deployment_id}/orders")
def deployment_orders(deployment_id: str, limit: int = 50, cursor: str | None = None) -> dict[str, Any]:
    """DEP-08"""
    limit = max(1, min(limit, 200))
    cur = decode_cursor(cursor)
    after = (str(cur["c"]), str(cur["i"])) if cur.get("c") and cur.get("i") else None
    items, more = get_service().orders(deployment_id, limit, after)
    nxt = encode_cursor({"c": items[-1]["created_at"], "i": items[-1]["order_id"]}) if more and items else None
    return page(items, nxt, more)


@router.get("/deployments/{deployment_id}/positions")
def deployment_positions(deployment_id: str) -> dict[str, Any]:
    """DEP-09"""
    return page(get_service().positions(deployment_id), None, False)


@router.get("/deployments/{deployment_id}/structures")
def deployment_structures(deployment_id: str) -> dict[str, Any]:
    """PAR-6 — grouped F&O leg structures with payoff, max loss, breakevens, and Greeks."""
    return {"items": get_service().structures(deployment_id)}


@router.post("/deployments/{deployment_id}/structures/{group_id}/flatten")
def flatten_structure(deployment_id: str, group_id: str) -> dict[str, Any]:
    """PAR-6 — flatten all legs of an F&O structure."""
    return get_service().flatten_structure(deployment_id, group_id)


@router.get("/deployments/{deployment_id}/drift")
def deployment_drift(deployment_id: str, run_id: str = Query(..., description="finished backtest to compare against")) -> dict[str, Any]:
    """DEP-13 — does this deployment's execution match what the backtest assumed (slippage, costs, trade count, expectancy)?"""
    from ..services import drift

    return drift.drift_report(db(), data_dir(), deployment_id, run_id)


@router.get("/deployments/{deployment_id}/pnl")
def deployment_pnl(deployment_id: str, since: str | None = None, series: bool = True) -> dict[str, Any]:
    """DEP-10"""
    return get_service().pnl(deployment_id, since, series=series)


@router.get("/deployments/{deployment_id}/logs")
def deployment_logs(deployment_id: str, level: str | None = None, limit: int = 100, cursor: str | None = None) -> dict[str, Any]:
    """DEP-11 — newest first; cursor = last seen id."""
    limit = max(1, min(limit, 500))
    after_id = int(decode_cursor(cursor).get("id", 0) or 0) or None
    items, more = get_service().logs(deployment_id, level, limit, after_id)
    return page(items, encode_cursor({"id": items[-1]["id"]}) if more and items else None, more)


# ---- ORD-01..04 (orders & positions) -------------------------------------------------


@router.get("/orders")
def list_orders(
    mode: str | None = None, status: str | None = None, symbol: str | None = None, deployment_id: str | None = None,
    side: str | None = None, reason: str | None = None, from_: str | None = Query(default=None, alias="from"),
    to: str | None = None, limit: int = 50, cursor: str | None = None,
) -> dict[str, Any]:
    """ORD-01 — unified blotter over paper/live orders (backtest orders are BT-04 artifacts)."""
    from ..services import orders as order_svc

    limit = max(1, min(limit, 200))
    cur = decode_cursor(cursor)
    after = (str(cur["c"]), str(cur["i"])) if cur.get("c") and cur.get("i") else None
    filters = order_svc.OrderFilter(mode=mode, status=status, symbol=symbol, deployment_id=deployment_id, side=side,
                                    reason=reason, date_from=from_, date_to=to)
    items, more = order_svc.list_orders(db(), filters=filters, limit=limit, after=after)
    nxt = encode_cursor({"c": items[-1]["created_at"], "i": items[-1]["order_id"]}) if more and items else None
    return page(items, nxt, more)


@router.get("/orders/count")
def count_orders(
    mode: str | None = None, status: str | None = None, deployment_id: str | None = None,
    from_: str | None = Query(default=None, alias="from"), to: str | None = None,
) -> dict[str, Any]:
    """ORD-05 — exact order counts for a window: `count` and how many of them are `rejected` (the page endpoint caps
    at 200 rows, so gauges and KPIs must not count pages)."""
    from ..services import orders as order_svc

    return order_svc.count_orders(db(), mode=mode, status=status, deployment_id=deployment_id, date_from=from_, date_to=to)


@router.get("/orders/{order_id}")
def get_order(order_id: str) -> dict[str, Any]:
    """ORD-02 — detail incl. transition timeline and fills."""
    from ..services import orders as order_svc

    return order_svc.get_order(db(), order_id)


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, body: dict[str, Any] | None = _BODY_NONE, idempotency_key: str | None = Header(default=None)):
    """ORD-03"""
    return idempotent(idempotency_key, f"cancel:{order_id}", body or {}, lambda: get_service().cancel_order(order_id))


@router.post("/positions/flatten", status_code=202)
def flatten_positions(body: dict[str, Any] = _BODY_REQ, idempotency_key: str | None = Header(default=None)):
    """ORD-04 — confirm must equal the symbol (one position) or ALL (several)."""
    from fastapi.responses import JSONResponse

    from .common import now_iso, runner

    def submit() -> dict[str, Any]:
        svc = get_service()
        plan = svc.flatten_plan(body.get("position_ids"), body.get("confirm"))
        job = runner().submit("flatten", lambda log: svc.flatten_positions(plan), params={"positions": [f"{d}:{s}" for d, s in plan]})
        return {"job_id": job["job_id"], "status": "queued", "submitted_at": now_iso()}

    out = idempotent(idempotency_key, "flatten", body, submit)
    return JSONResponse(status_code=202, content=out) if isinstance(out, dict) else out
