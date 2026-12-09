"""M32 data-sync settings (settings key `data_sync`).

Defaults are the owner's answers of 2026-12-09: auto-sync and live capture **off** until switched on after the M25
downloads; EOD-ready 16:15 IST and intraday-API gap fill off until probe V3/V4; the live 1-min builder buckets by `LTT`
read as IST-as-UTC until probe V2; the F&O cache is extended after expiry unless `fno_same_day` (probe V5)."""

from __future__ import annotations

import copy
from typing import Any

from .kv import kv_get, kv_put

KEY = "data_sync"

DEFAULTS: dict[str, Any] = {
    "enabled": False,               # catch-up on start + EOD official sync (M32.12–M32.15)
    "live_capture": False,          # NIFTY 500 + indices WebSocket capture (M32.19–M32.24)
    "eod_ready_time": "16:15",      # IST; a session's official bars are settled from then (probe V4)
    "intraday_gap_fill": False,     # fill today's completed minutes from the intraday API (probe V3)
    "fno_same_day": False,          # extend the F&O cache the same day (probe V5); else after expiry
    "ltt_epoch": "ist_as_utc",      # how the feed's LTT epoch is read (probe V2; unverified)
    "background_rate": 3.0,         # req/s for the sync's background lane
    "daily_allotment": 15000,       # sync's share of Dhan's 100,000 requests/day
    "live_universe": "nifty500-pit",  # point-in-time universe (data/universes/<name>.csv) captured live (+ indices)
    "timeframes": ["daily", "5m", "1m"],
    "backfill_cap": 50,             # new full-history series started per day
}


def defaults() -> dict[str, Any]:
    return copy.deepcopy(DEFAULTS)


def get(db) -> dict[str, Any]:
    stored, _ = kv_get(db, KEY)
    return {**defaults(), **{k: v for k, v in stored.items() if k in DEFAULTS}}


def put(db, changes: dict[str, Any], actor: str = "api") -> dict[str, Any]:
    """Merge `changes` (known keys only; full validation is M32.17) into the stored settings."""
    unknown = sorted(set(changes) - set(DEFAULTS))
    if unknown:
        raise ValueError(f"unknown data_sync setting(s): {', '.join(unknown)}")
    merged = {**get(db), **changes}
    kv_put(db, KEY, merged, actor=actor)
    return merged
