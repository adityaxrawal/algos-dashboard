"""MKT-01 — index strip data (NIFTY / BANKNIFTY / INDIA VIX) from Dhan `marketfeed/ohlc`.

Read-only display data: nothing here can place an order. Dhan's marketfeed limit is 1 request/second per account and
the engine's own quote feed shares it, so results are cached for a few seconds and every UI tab reads the same entry.
Security ids come from the Dhan instrument master (`data/instruments/IDX_I.csv`).
"""

from __future__ import annotations

import threading
import time
from decimal import Decimal, InvalidOperation
from typing import Any

from ..config import Settings
from ..data.dhan_client import DhanClient
from ..errors import AppError

SEGMENT = "IDX_I"
INDICES: tuple[tuple[str, str, str], ...] = (
    ("NIFTY", "13", "Nifty 50"),
    ("BANKNIFTY", "25", "Nifty Bank"),
    ("INDIAVIX", "21", "India VIX"),
)
CACHE_TTL_S = 5.0

_lock = threading.Lock()
_cache: dict[str, Any] = {"at": 0.0, "value": None}


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def invalidate_cache() -> None:
    with _lock:
        _cache["at"] = 0.0
        _cache["value"] = None


def _dec(v: Any) -> Decimal | None:
    if v is None:
        return None
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


def build_items(data: dict[str, Any]) -> list[dict[str, Any]]:
    seg = (data or {}).get(SEGMENT, {}) or {}
    items: list[dict[str, Any]] = []
    for symbol, sec_id, name in INDICES:
        entry = seg.get(sec_id) if isinstance(seg, dict) else None
        entry = entry if isinstance(entry, dict) else {}
        ltp = _dec(entry.get("last_price"))
        prev = _dec((entry.get("ohlc") or {}).get("close"))
        change = pct = None
        if ltp is not None and prev is not None:
            change = ltp - prev
            if prev != 0:
                pct = (change / prev * 100).quantize(Decimal("0.01"))
        items.append(
            {
                "symbol": symbol,
                "name": name,
                "security_id": sec_id,
                "ltp": None if ltp is None else str(ltp),
                "prev_close": None if prev is None else str(prev),
                "change": None if change is None else str(change),
                "change_pct": None if pct is None else str(pct),
            }
        )
    return items


def get_indices() -> dict[str, Any]:
    settings = Settings.load()
    if not settings.has_dhan_credentials:
        raise AppError(
            "No credentials configured — PUT /api/v1/broker/credentials first",
            error_code="PRECONDITION_FAILED",
            http_status=412,
        )
    with _lock:
        if _cache["value"] is not None and time.monotonic() - _cache["at"] < CACHE_TTL_S:
            return _cache["value"]
        client = DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)
        body = client.ohlc({SEGMENT: [sec for _s, sec, _n in INDICES]})
        value = {"items": build_items(body.get("data", {})), "as_of": _now(), "source": "dhan"}
        _cache["value"] = value
        _cache["at"] = time.monotonic()
        return value
