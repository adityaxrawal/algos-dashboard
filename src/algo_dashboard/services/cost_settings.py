"""Cost-model settings (API_SPEC SET-03..05): per-segment overrides.

Defaults live in `backtest/costs.py` (the Decimal charge schedule); this
module stores operator overrides in the `settings` KV table under
`cost_model` and merges them for each backtest run.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from ..backtest.costs import CostModel
from ..errors import AppError

logger = logging.getLogger(__name__)

KEY = "cost_model"

# segment -> mutable fields (shared fields intentionally appear in >1 group;
# resetting one segment removes exactly the fields listed for that segment).
SEGMENT_FIELDS: dict[str, list[str]] = {
    "equity_delivery": ["stt_delivery_pct", "stamp_delivery_buy_pct", "dp_charge_delivery_sell"],
    "equity_intraday": ["brokerage_cap_intraday", "brokerage_intraday_pct", "stt_intraday_sell_pct", "stamp_intraday_buy_pct"],
    "futures": ["brokerage_fno_flat", "stt_futures_sell_pct", "stamp_deriv_buy_pct", "txn_nse_futures_pct"],
    "options": ["brokerage_fno_flat", "stt_options_sell_pct", "stamp_options_buy_pct", "txn_nse_options_pct"],
    "common": ["txn_nse_equity_pct", "sebi_turnover_pct", "ipft_pct", "gst_pct", "slippage_ticks"],
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load(db) -> dict[str, Any]:
    with db.connection() as conn:
        row = conn.execute("SELECT value_json FROM settings WHERE key = ?", (KEY,)).fetchone()
    if row is None:
        return {}
    try:
        parsed = json.loads(row["value_json"])
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def _save(db, payload: dict[str, Any]) -> None:
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO settings (key, value_json, updated_at, updated_by)
            VALUES (?, ?, ?, 'cost_model_api')
            ON CONFLICT(key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at,
                updated_by = excluded.updated_by
            """,
            (KEY, json.dumps(payload), _now()),
        )


def stored_overrides() -> dict[str, float]:
    """Flat override map (used by services.backtest.build_cost_model)."""
    from ..config import Settings
    from ..db import Database

    db = Database(Settings.load().data_dir / "algo.db")
    stored = _load(db)
    return {str(k): float(v) for k, v in (stored.get("overrides") or {}).items()}


def get_settings(db) -> dict[str, Any]:
    stored = _load(db)
    overrides = {str(k): float(v) for k, v in (stored.get("overrides") or {}).items()}
    defaults = {f: getattr(CostModel(), f) for f in CostModel.__dataclass_fields__}
    effective = {**defaults, **overrides}
    return {
        "defaults": defaults,
        "overrides": overrides,
        "effective": effective,
        "segments": SEGMENT_FIELDS,
        "updated_at": stored.get("updated_at"),
    }


def put_segment_overrides(db, segment: str, fields: dict[str, Any]) -> dict[str, Any]:
    if segment not in SEGMENT_FIELDS:
        raise AppError(
            f"Unknown cost segment {segment!r}; expected one of {', '.join(SEGMENT_FIELDS)}",
            error_code="INVALID_PARAMS",
            http_status=400,
        )
    allowed = set(SEGMENT_FIELDS[segment])
    for k, v in (fields or {}).items():
        if k not in allowed:
            raise AppError(
                f"Field {k!r} is not part of segment {segment!r}",
                error_code="INVALID_PARAMS",
                http_status=400,
                details={"field": k, "allowed": sorted(allowed)},
            )
        if not isinstance(v, (int, float)) or isinstance(v, bool) or float(v) < 0:
            raise AppError(
                f"Value for {k!r} must be a number >= 0",
                error_code="INVALID_PARAMS",
                http_status=400,
                details={"field": k},
            )
    stored = _load(db)
    overrides = dict(stored.get("overrides") or {})
    overrides.update({k: float(v) for k, v in fields.items()})
    _save(db, {"overrides": overrides})
    return get_settings(db)


def reset_segment(db, segment: str) -> dict[str, Any]:
    if segment not in SEGMENT_FIELDS:
        raise AppError(
            f"Unknown cost segment {segment!r}; expected one of {', '.join(SEGMENT_FIELDS)}",
            error_code="INVALID_PARAMS",
            http_status=400,
        )
    stored = _load(db)
    overrides = dict(stored.get("overrides") or {})
    for k in SEGMENT_FIELDS[segment]:
        overrides.pop(k, None)
    _save(db, {"overrides": overrides})
    return get_settings(db)
