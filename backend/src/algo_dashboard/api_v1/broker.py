"""BRK-* endpoints: broker connection (docs/api/reference.md §4.2)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body

from ..errors import AppError
from ..services.broker import get_status, ip_status, revalidate_token, store_credentials
from .schemas import CredentialsRequest

router = APIRouter(prefix="/api/v1")


@router.get("/broker/status")
def broker_status(refresh: bool = False) -> dict[str, Any]:
    """BRK-01 — masked client id, token validity/expiry, data plan, API health."""
    return get_status(refresh=refresh)


@router.put("/broker/credentials", status_code=204)
def put_credentials(body: CredentialsRequest) -> None:
    """BRK-02 — write-only: persists to `.env` + applies to this process."""
    store_credentials(body.client_id, body.access_token)


@router.post("/broker/token/renew")
def token_renew() -> dict[str, Any]:
    """BRK-03 — revalidate the stored token against Dhan.

    Tokens are renewed by hand (owner decision Q6, 2026-12-08): generated on
    web.dhan.co → Profile → Trading & Data APIs, valid 24 h. Dhan's
    `GET /v2/RenewToken` is deliberately not called. This endpoint forces a
    fresh profile round-trip and reports expiry truth. To install a *new*
    token, PUT /broker/credentials.
    """
    return revalidate_token()


@router.get("/broker/ip-status")
def broker_ip_status() -> dict[str, Any]:
    """BRK-04 — current egress IP vs static IPs registered at Dhan."""
    return ip_status()


_BODY_REQ = Body(...)

# ---- live reconciliation (M6) ------------------------------------------------------------


@router.get("/broker/reconciliation")
def get_reconciliation() -> dict[str, Any]:
    """Live reconciliation state: match | mismatch | acknowledged | pending (+ staleness)."""
    from ..services import reconciliation
    from .common import db

    return reconciliation.get_state(db())


@router.post("/broker/reconciliation/run")
def run_reconciliation() -> dict[str, Any]:
    """Pull broker positions/orders now and diff them against local live deployments."""
    from ..services import broker as broker_svc
    from ..services import reconciliation
    from .common import db

    client = broker_svc.live_client()
    try:
        reconciliation.reconcile(db(), client.positions(), client.order_list())
    except Exception as exc:
        raise AppError(f"reconciliation failed: {exc}", error_code="UPSTREAM_ERROR", http_status=502) from exc
    return reconciliation.get_state(db())


@router.post("/broker/reconciliation/acknowledge")
def acknowledge_reconciliation(body: dict[str, Any] = _BODY_REQ) -> dict[str, Any]:
    """Accept the *current* diff set (audited). Any change in the diffs invalidates the acknowledgement."""
    from ..services import reconciliation
    from .common import db

    note = str(body.get("note") or "").strip()
    actor = str(body.get("actor") or "").strip()
    if len(note) < 10 or not actor:
        raise AppError("actor and a note (>= 10 characters) are required", error_code="INVALID_PARAMS", http_status=400)
    return reconciliation.acknowledge(db(), actor, note)
