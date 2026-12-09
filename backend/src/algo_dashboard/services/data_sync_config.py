"""M32 data-sync settings (settings key `data_sync`).

Defaults are the owner's answers of 2026-12-09: auto-sync and live capture **off** until switched on after the M25
downloads; EOD-ready 16:15 IST and intraday-API gap fill off until probe V3/V4; the live 1-min builder buckets by `LTT`
read as IST-as-UTC until probe V2; the F&O cache is extended after expiry unless `fno_same_day` (probe V5)."""

from __future__ import annotations

import copy
import re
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


BOOLS = ("enabled", "live_capture", "intraday_gap_fill", "fno_same_day")
TIMEFRAMES = ("daily", "5m", "1m")
LTT_EPOCHS = ("ist_as_utc", "utc")
MAX_RATE = 3.0             # dhan_budget.BACKGROUND_RATE: leaves >= 1.5 req/s to interactive calls
MAX_ALLOTMENT = 98_000     # Dhan's 100,000 a day less the 2,000 interactive reserve
MAX_BACKFILL_CAP = 2_000
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")


def _number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validate(changes: dict[str, Any]) -> dict[str, Any]:
    """The checked, normalised changes; ValueError names the first bad one."""
    unknown = sorted(set(changes) - set(DEFAULTS))
    if unknown:
        raise ValueError(f"unknown data_sync setting(s): {', '.join(unknown)}")
    out = dict(changes)
    for k in BOOLS:
        if k in out and not isinstance(out[k], bool):
            raise ValueError(f"{k} must be true or false")
    if "eod_ready_time" in out:
        m = re.fullmatch(r"(\d{2}):(\d{2})", str(out["eod_ready_time"]))
        if not m or int(m[1]) > 23 or int(m[2]) > 59 or (int(m[1]), int(m[2])) < (15, 30):
            raise ValueError("eod_ready_time must be HH:MM (IST) from 15:30 to 23:59")
    if "background_rate" in out:
        v = out["background_rate"]
        if not _number(v) or not 0.1 <= float(v) <= MAX_RATE:
            raise ValueError(f"background_rate must be 0.1 to {MAX_RATE} requests a second")
        out["background_rate"] = float(v)
    for k, hi in (("daily_allotment", MAX_ALLOTMENT), ("backfill_cap", MAX_BACKFILL_CAP)):
        if k in out and (not isinstance(out[k], int) or isinstance(out[k], bool) or not 0 <= out[k] <= hi):
            raise ValueError(f"{k} must be a whole number from 0 to {hi:,}")
    if "timeframes" in out:
        tfs = out["timeframes"]
        if not isinstance(tfs, list) or not tfs or any(t not in TIMEFRAMES for t in tfs) or len(set(tfs)) != len(tfs):
            raise ValueError(f"timeframes must be a non-empty list from {', '.join(TIMEFRAMES)}")
    if "ltt_epoch" in out and out["ltt_epoch"] not in LTT_EPOCHS:
        raise ValueError(f"ltt_epoch must be one of {', '.join(LTT_EPOCHS)}")
    if "live_universe" in out and out["live_universe"] != "" and not _NAME.match(str(out["live_universe"])):
        raise ValueError("live_universe must be a universe name (letters, digits, '_' or '-') or empty")
    return out


def put(db, changes: dict[str, Any], actor: str = "api") -> dict[str, Any]:
    """Validate and merge `changes` into the stored settings; the sync applies them at its next tick."""
    merged = {**get(db), **validate(changes)}
    kv_put(db, KEY, merged, actor=actor)
    return merged
