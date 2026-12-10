"""UNI-* endpoints: stored point-in-time universes and a liquidity scanner (docs/api/reference.md)."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict

from ..clock import RealClock
from ..data.corporate_actions import CorporateActionStore, adjust_daily_volume
from ..data.liquidity import LiquidUniverse
from ..data.store import BarStore
from ..errors import AppError
from ..services import universes as uni
from .common import data_dir, db

router = APIRouter(prefix="/api/v1")
MAX_SCAN_SYMBOLS = 300


class UniverseBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    csv: str


@router.get("/universes")
def list_universes() -> dict[str, Any]:
    """UNI-01 — stored universes."""
    return {"items": uni.list_universes(data_dir())}


# NB: declared before /universes/{name} so "scan" is not read as a name
@router.get("/universes/scan")
def scan_universe(
    symbols: str = Query(..., description="comma-separated candidates"),
    as_of: str | None = None,
    name: str | None = None,
    min_adv_inr: float = Query(0.0, ge=0),
    min_price: float = Query(0.0, ge=0),
    window: int = Query(20, ge=2, le=250),
) -> dict[str, Any]:
    """UNI-05 — which candidates pass the liquidity rules on a date (default today), and why not."""
    syms = list(dict.fromkeys(s.strip().upper() for s in symbols.split(",") if s.strip()))
    if not syms or len(syms) > MAX_SCAN_SYMBOLS:
        raise AppError(f"give 1-{MAX_SCAN_SYMBOLS} symbols", error_code="INVALID_PARAMS", http_status=400)
    try:
        when = date.fromisoformat(as_of) if as_of else RealClock().today_ist()
    except ValueError as exc:
        raise AppError("as_of must be YYYY-MM-DD", error_code="INVALID_PARAMS", http_status=400) from exc
    store, actions = BarStore(data_dir()), CorporateActionStore(db())
    data = {}
    for s in syms:
        frame = store.load(s, "daily")
        if frame is not None and not frame.empty:
            data[s] = adjust_daily_volume(frame, actions.actions_for(s))
    base = uni.load_point_in_time(data_dir(), name) if name else None
    rows = LiquidUniverse(data, base, min_adv_inr, min_price, window).diagnostics(when)
    seen = {r["symbol"] for r in rows}
    rows += [{"symbol": s, "eligible": False, "reason": "no daily bars stored", "adv_inr": None, "last_close": None} for s in syms if s not in seen]
    return {"as_of": when.isoformat(), "items": rows, "n_eligible": sum(1 for r in rows if r["eligible"])}


@router.get("/universes/{name}")
def get_universe(name: str) -> dict[str, Any]:
    """UNI-03 — one universe with its validity windows."""
    return uni.get_universe(data_dir(), name)


@router.put("/universes/{name}")
def put_universe(name: str, body: UniverseBody) -> dict[str, Any]:
    """UNI-02 — create/replace from CSV text (`symbol,valid_from,valid_to`)."""
    return uni.save_universe(data_dir(), name, body.csv)


@router.delete("/universes/{name}", status_code=204)
def delete_universe(name: str) -> None:
    """UNI-04 — delete."""
    uni.delete_universe(data_dir(), name)
