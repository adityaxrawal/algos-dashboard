"""RSK-01..05: global risk limits, kill switch, risk events (docs/api/reference.md §4.2)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Header

from .common import decode_cursor, encode_cursor, idempotent, page
from .deployments import get_service

router = APIRouter(prefix="/api/v1")
_BODY = Body(default=None)
_BODY_REQ = Body(...)


@router.get("/risk/limits")
def get_limits() -> dict[str, Any]:
    """RSK-01 — global limits, usage and kill-switch state."""
    return get_service().get_limits()


@router.get("/risk/daily")
def daily_risk() -> dict[str, Any]:
    """RSK-07 — today's (IST) P&L per streamed-state deployment and the worst single loss: the figure the
    DAILY LOSS gauge compares with `max_daily_loss` (the engine enforces that limit per deployment)."""
    return get_service().daily_risk()


@router.get("/risk/breakers")
def list_breakers() -> dict[str, Any]:
    """M21/MIS-4 — account (15%), equity sleeve (15%), and F&O sleeve (20%) drawdown breakers."""
    from ..services import drawdown_breaker

    return {"items": drawdown_breaker.evaluate(get_service().db)}


@router.post("/risk/breakers/{scope}/release")
def release_breaker(scope: str, body: dict[str, Any] = _BODY_REQ) -> dict[str, Any]:
    """M21/MIS-4 — release a tripped drawdown breaker with typed `RELEASE-<SCOPE>` + reason."""
    from ..services import drawdown_breaker

    return drawdown_breaker.release(
        get_service().db,
        scope,
        typed=str(body.get("typed") or ""),
        reason=str(body.get("reason") or ""),
    )


@router.put("/risk/limits")
def put_limits(body: dict[str, Any] = _BODY_REQ) -> dict[str, Any]:
    """RSK-02 — update global limits (applied to deployments at their next start)."""
    return get_service().put_limits(body)


@router.post("/risk/kill-switch/engage")
def engage(body: dict[str, Any] | None = _BODY, idempotency_key: str | None = Header(default=None)):
    """RSK-03 — pause every deployment; blocks start/resume until released."""
    payload = body or {}
    return idempotent(
        idempotency_key, "risk:engage", payload,
        lambda: {
            "kill_switch": get_service().engage_kill_switch(
                str(payload.get("reason") or ""),
                layers=tuple(int(x) for x in (payload.get("layers") or [1])),
                confirm=payload.get("confirm"),
            )
        },
    )


@router.post("/risk/kill-switch/release")
def release(body: dict[str, Any] | None = _BODY, idempotency_key: str | None = Header(default=None)):
    """RSK-04 — clear the flag; deployments stay paused until resumed manually."""
    payload = body or {}
    return idempotent(
        idempotency_key, "risk:release", payload,
        lambda: {"kill_switch": get_service().release_kill_switch(str(payload.get("reason") or ""), confirm=payload.get("confirm"))},
    )


@router.get("/risk/events")
def events(type: str | None = None, limit: int = 50, cursor: str | None = None) -> dict[str, Any]:
    """RSK-05 — kill-switch events and risk rejects, newest first."""
    limit = max(1, min(limit, 200))
    cur = decode_cursor(cursor)
    after = (str(cur["t"]), str(cur["i"])) if cur.get("t") and cur.get("i") else None
    items, more = get_service().risk_events(type, limit, after)
    nxt = encode_cursor({"t": items[-1]["ts"], "i": items[-1]["event_id"]}) if more and items else None
    return page(items, nxt, more)
