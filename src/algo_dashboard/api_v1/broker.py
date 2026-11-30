"""BRK-* endpoints: broker connection (docs/API_SPEC.md §4.2)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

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

    Dhan has no renewal API (tokens are generated manually on
    web.dhan.co → Profile → Trading & Data APIs); this endpoint forces a
    fresh profile round-trip and reports expiry truth. To install a *new*
    token, PUT /broker/credentials.
    """
    return revalidate_token()


@router.get("/broker/ip-status")
def broker_ip_status() -> dict[str, Any]:
    """BRK-04 — current egress IP vs static IPs registered at Dhan."""
    return ip_status()
