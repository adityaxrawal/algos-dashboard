"""Platform defaults (SET-01/02): pre-fill values for new backtests/deployments + calendar slice."""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from ..clock import RealClock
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
    # option_spread_ticks: full bid-ask spread of an option in ticks; a backtest fill pays half of it (QS-STR-08).
    # option_spread_ticks_by_underlying: {SYMBOL: ticks} measured per underlying (OPS-2); the global value is the fallback
    "fno": {"short_option_margin_pct": 0.15, "futures_margin_pct": 0.12, "expiry_exit_days": 1, "index_expiry_exit_days": 0,
            "option_spread_ticks": 2, "option_spread_ticks_by_underlying": {}},
    # M26: Dhan's public margin sheet (leverage + ASM/GSM/ESM/SMS lists) and the cap on equity intraday leverage used in
    # backtest and live sizing: margin = 1 / min(sheet leverage, cap). Dhan's sheet allows up to 5x.
    "margins": {"sheet_id": "1zqhM3geRNW_ZzEx62y0W5U2ZlaXxG-NDn0V8sJk5TQ4", "equity_intraday_leverage_cap": 2.0},
    # M27.6: live capital and its sleeves (owner 2026-12-08: equity 3 L / F&O 2.5 L / cash 0.5 L of 6 L) and the drawdown
    # stops (requirements §5). A §6.2 gate run with capital_source "sleeve" trades the sleeve's amount.
    "capital": {"live": "600000", "equity": "300000", "fno": "250000",
                "account_stop_pct": 15.0, "equity_stop_pct": 15.0, "fno_stop_pct": 20.0},
}
SLEEVES = ("equity", "fno")
_UNDERLYING = re.compile(r"^[A-Z0-9&-]{1,20}$")
_SHEET_ID = re.compile(r"^[A-Za-z0-9_-]{10,100}$")
MAX_INTRADAY_LEVERAGE = 5.0


def _hhmm(value: Any, field: str) -> str:
    try:
        hh, mm = str(value).split(":")
        if not (0 <= int(hh) <= 23 and 0 <= int(mm) <= 59) or len(mm) != 2:
            raise ValueError
    except ValueError as exc:
        raise AppError(f"{field} must be HH:MM", error_code="INVALID_PARAMS", http_status=400) from exc
    return f"{int(hh):02d}:{mm}"


def _spread_by_underlying(raw: Any, current: dict[str, int]) -> dict[str, int]:
    """Merge `{SYMBOL: ticks | None}` into the stored map; None removes that underlying (it falls back to the global)."""
    bad = AppError("option_spread_ticks_by_underlying must map underlying symbols to whole ticks 0-100 (null removes one)",
                   error_code="INVALID_PARAMS", http_status=400)
    if not isinstance(raw, dict):
        raise bad
    out = dict(current)
    for key, ticks in raw.items():
        sym = str(key).strip().upper()
        if not _UNDERLYING.match(sym):
            raise bad
        if ticks is None:
            out.pop(sym, None)
        elif isinstance(ticks, bool) or not isinstance(ticks, int) or not 0 <= ticks <= 100:
            raise bad
        else:
            out[sym] = ticks
    return out


def get_defaults(db) -> dict[str, Any]:
    stored, updated_at = kv_get(db, KEY)
    merged = {**DEFAULTS, **{k: v for k, v in stored.items() if k not in ("session", "fno", "margins", "capital")}}
    merged["session"] = {**DEFAULTS["session"], **(stored.get("session") or {})}
    merged["fno"] = {**DEFAULTS["fno"], **(stored.get("fno") or {})}
    merged["margins"] = {**DEFAULTS["margins"], **(stored.get("margins") or {})}
    merged["capital"] = {**DEFAULTS["capital"], **(stored.get("capital") or {})}
    merged["updated_at"] = updated_at
    return merged


def calendar_slice(days: int = 120) -> dict[str, Any]:
    all_holidays = ALL_NSE_HOLIDAYS
    today = RealClock().today_ist()
    horizon = today + timedelta(days=days)
    return {
        "timezone": "Asia/Kolkata",
        "upcoming_holidays": [
            {"date": d.isoformat(), "name": n} for d, n in sorted(all_holidays.items()) if today <= d <= horizon
        ],
    }


def get_settings(db) -> dict[str, Any]:
    settings = Settings.load()
    return {"settings": settings.masked_summary(), "defaults": get_defaults(db), "calendar": calendar_slice(),
            "fno_margin_sample": fno_margin_sample_summary(settings.data_dir)}


def fno_margin_sample_summary(data_dir: Any) -> dict[str, Any] | None:
    """M26.5: the latest Dhan F&O margin sample, read-only (it overrides the F&O margin defaults per underlying)."""
    from ..data.fno_margin_sample import latest_sample

    s = latest_sample(data_dir)
    if s is None:
        return None
    return {"date": s["date"], "sampled_at": s.get("sampled_at"), "in_session": s.get("in_session"),
            "underlyings": {ul: {"rates": v.get("rates"), "mis_equals_nrml": v.get("mis_equals_nrml"), "spot": v.get("spot"),
                                 "lot_size": v.get("lot_size"), "expiry": v.get("expiry")}
                            for ul, v in (s.get("underlyings") or {}).items()}}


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
        if "option_spread_ticks_by_underlying" in f:
            merged_f["option_spread_ticks_by_underlying"] = _spread_by_underlying(
                f["option_spread_ticks_by_underlying"], cur["fno"].get("option_spread_ticks_by_underlying") or {})
        cur["fno"] = merged_f
    if "margins" in body:
        m = body["margins"]
        if not isinstance(m, dict) or set(m) - set(DEFAULTS["margins"]):
            raise AppError(f"margins accepts {', '.join(DEFAULTS['margins'])}", error_code="INVALID_PARAMS", http_status=400)
        merged_m = {**cur["margins"], **m}
        sid = str(merged_m["sheet_id"]).strip()
        if not _SHEET_ID.match(sid):
            raise AppError("sheet_id must be a Google Sheets id (letters, digits, - and _)", error_code="INVALID_PARAMS", http_status=400)
        merged_m["sheet_id"] = sid
        v = merged_m["equity_intraday_leverage_cap"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 1 <= float(v) <= MAX_INTRADAY_LEVERAGE:
            raise AppError(f"equity_intraday_leverage_cap must be within [1, {MAX_INTRADAY_LEVERAGE:g}]",
                           error_code="INVALID_PARAMS", http_status=400)
        merged_m["equity_intraday_leverage_cap"] = float(v)
        cur["margins"] = merged_m
    if "capital" in body:
        cur["capital"] = _capital(body["capital"], cur["capital"])
    kv_put(db, KEY, cur)
    return get_settings(db)


def _bad(msg: str) -> AppError:
    return AppError(msg, error_code="INVALID_PARAMS", http_status=400)


def _capital(c: Any, cur: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(c, dict) or set(c) - set(DEFAULTS["capital"]):
        raise _bad(f"capital accepts {', '.join(DEFAULTS['capital'])}")
    merged = {**cur, **c}
    for k in ("live", *SLEEVES):
        v = merged[k]
        try:
            if isinstance(v, bool | float):
                raise InvalidOperation
            amt = Decimal(str(v))
        except InvalidOperation as exc:
            raise _bad(f"capital.{k} must be a decimal string of rupees") from exc
        if not amt.is_finite() or amt <= 0:
            raise _bad(f"capital.{k} must be > 0")
        merged[k] = str(amt)
    if sum(Decimal(merged[k]) for k in SLEEVES) > Decimal(merged["live"]):
        raise _bad("capital: the sleeves add up to more than the live capital")
    for k in ("account_stop_pct", "equity_stop_pct", "fno_stop_pct"):
        v = merged[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < float(v) <= 100:
            raise _bad(f"capital.{k} must be a percentage in (0, 100]")
        merged[k] = float(v)
    return merged


def sleeve_capital(db, sleeve: str) -> Decimal:
    """Rupees allotted to a sleeve ("equity" | "fno") in Settings."""
    if sleeve not in SLEEVES:
        raise _bad(f"sleeve must be one of {', '.join(SLEEVES)}")
    return Decimal(str(get_defaults(db)["capital"][sleeve]))


def sleeve_stop_pct(db, sleeve: str) -> float:
    """The sleeve's drawdown stop, percent of its capital."""
    if sleeve not in SLEEVES:
        raise _bad(f"sleeve must be one of {', '.join(SLEEVES)}")
    return float(get_defaults(db)["capital"][f"{sleeve}_stop_pct"])


def gate_settings_snapshot(db, data_dir: Any = None) -> tuple[dict[str, Any], str]:
    """M29.3: everything a §6.2 gate run takes from Settings (capital split and stops, F&O margin/spread/exit rules,
    the intraday leverage cap, slippage) plus the cost model rates, and its hash; stored with each batch. M26.5: also
    the latest Dhan F&O margin sample's date and rates (they override Settings' margins)."""
    import dataclasses
    import hashlib
    import json

    from ..backtest.costs import CostModel

    d = get_defaults(db)
    snap = {k: d[k] for k in ("capital", "fno", "margins", "default_slippage_bps")}
    from ..data.fno_margin_sample import latest_sample

    sample = latest_sample(data_dir if data_dir is not None else Settings.load().data_dir)
    snap["fno_margin_sample"] = None if sample is None else {
        "date": sample["date"], "rates": {ul: v.get("rates") for ul, v in (sample.get("underlyings") or {}).items()}}
    snap["cost_model"] = {k: (str(v) if not isinstance(v, (int, float, str, bool)) else v)
                          for k, v in dataclasses.asdict(CostModel()).items()}
    digest = hashlib.sha256(json.dumps(snap, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return snap, digest
