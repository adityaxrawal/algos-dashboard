"""Platform defaults (SET-01/02): pre-fill values for new backtests/deployments + calendar slice."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from ..config import Settings
from ..data.calendar import ALL_NSE_HOLIDAYS
from ..errors import AppError
from .kv import kv_get, kv_put

KEY = "defaults"
DEFAULTS: dict[str, Any] = {
    "timezone_display": "IST",
    "default_capital": "1000000",
    "default_slippage_bps": 5.0,
    "session": {"entry_start": "09:20", "entry_end": "14:45", "square_off": "15:00"},
    # F&O backtests: margin is an editable APPROXIMATION (% of the underlying/contract value), not Dhan's SPAN
    # option_spread_ticks: full bid-ask spread of an option in ticks; a backtest fill pays half of it (QS-STR-08)
    "fno": {"short_option_margin_pct": 0.15, "futures_margin_pct": 0.12, "expiry_exit_days": 1, "index_expiry_exit_days": 0,
            "option_spread_ticks": 2},
}


def _hhmm(value: Any, field: str) -> str:
    try:
        hh, mm = str(value).split(":")
        if not (0 <= int(hh) <= 23 and 0 <= int(mm) <= 59) or len(mm) != 2:
            raise ValueError
    except ValueError as exc:
        raise AppError(f"{field} must be HH:MM", error_code="INVALID_PARAMS", http_status=400) from exc
    return f"{int(hh):02d}:{mm}"


def get_defaults(db) -> dict[str, Any]:
    stored, updated_at = kv_get(db, KEY)
    merged = {**DEFAULTS, **{k: v for k, v in stored.items() if k not in ("session", "fno")}}
    merged["session"] = {**DEFAULTS["session"], **(stored.get("session") or {})}
    merged["fno"] = {**DEFAULTS["fno"], **(stored.get("fno") or {})}
    merged["updated_at"] = updated_at
    return merged


def calendar_slice(days: int = 120) -> dict[str, Any]:
    all_holidays = ALL_NSE_HOLIDAYS
    today = date.today()
    horizon = today + timedelta(days=days)
    return {
        "timezone": "Asia/Kolkata",
        "upcoming_holidays": [
            {"date": d.isoformat(), "name": n} for d, n in sorted(all_holidays.items()) if today <= d <= horizon
        ],
    }


def get_settings(db) -> dict[str, Any]:
    return {"settings": Settings.load().masked_summary(), "defaults": get_defaults(db), "calendar": calendar_slice()}


def put_settings(db, body: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(body) - set(DEFAULTS))
    if unknown:
        raise AppError(f"Unknown setting {unknown[0]!r}", error_code="INVALID_PARAMS", http_status=400)
    cur = get_defaults(db)
    cur.pop("updated_at", None)
    if "timezone_display" in body:
        if body["timezone_display"] != "IST":
            raise AppError("timezone_display must be IST", error_code="INVALID_PARAMS", http_status=400)
        cur["timezone_display"] = "IST"
    if "default_capital" in body:
        try:
            cap = Decimal(str(body["default_capital"]))
        except InvalidOperation as exc:
            raise AppError("default_capital must be a decimal string", error_code="INVALID_PARAMS", http_status=400) from exc
        if cap <= 0:
            raise AppError("default_capital must be > 0", error_code="INVALID_PARAMS", http_status=400)
        cur["default_capital"] = str(cap)
    if "default_slippage_bps" in body:
        try:
            bps = float(body["default_slippage_bps"])
        except (TypeError, ValueError) as exc:
            raise AppError("default_slippage_bps must be numeric", error_code="INVALID_PARAMS", http_status=400) from exc
        if not 0 <= bps <= 1000:
            raise AppError("default_slippage_bps must be within [0, 1000]", error_code="INVALID_PARAMS", http_status=400)
        cur["default_slippage_bps"] = bps
    if "session" in body:
        sess = body["session"]
        if not isinstance(sess, dict) or set(sess) - set(DEFAULTS["session"]):
            raise AppError("session accepts entry_start, entry_end, square_off", error_code="INVALID_PARAMS", http_status=400)
        merged = {**cur["session"], **{k: _hhmm(v, k) for k, v in sess.items()}}
        if not merged["entry_start"] < merged["entry_end"] <= merged["square_off"]:
            raise AppError("require entry_start < entry_end <= square_off", error_code="INVALID_PARAMS", http_status=400)
        cur["session"] = merged
    if "fno" in body:
        f = body["fno"]
        if not isinstance(f, dict) or set(f) - set(DEFAULTS["fno"]):
            raise AppError(f"fno accepts {', '.join(DEFAULTS['fno'])}", error_code="INVALID_PARAMS", http_status=400)
        merged_f = {**cur["fno"], **f}
        for k in ("short_option_margin_pct", "futures_margin_pct"):
            v = merged_f[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < float(v) <= 1:
                raise AppError(f"{k} must be a fraction in (0, 1]", error_code="INVALID_PARAMS", http_status=400)
            merged_f[k] = float(v)
        for k in ("expiry_exit_days", "index_expiry_exit_days"):
            v = merged_f[k]
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 10:
                raise AppError(f"{k} must be a whole number of days, 0-10", error_code="INVALID_PARAMS", http_status=400)
        v = merged_f["option_spread_ticks"]
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 100:
            raise AppError("option_spread_ticks must be a whole number of ticks, 0-100", error_code="INVALID_PARAMS", http_status=400)
        cur["fno"] = merged_f
    kv_put(db, KEY, cur)
    return get_settings(db)
