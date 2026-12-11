"""Backtest request normalisation and validation (BT-01/BT-08 bodies, the `fno` and `universe` blocks).

Split out of `services/backtest.py`, which re-exports every public name, so callers keep importing from there. Each
check raises `AppError` INVALID_PARAMS (HTTP 400); the checks run in a fixed order, so the first bad field reported
for a body never changes.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from ..backtest.fillmodel import FillModel, FillModelError
from ..data.calendar import NSECalendar
from ..errors import AppError
from ..sizing import SizingConfig

MAX_SYMBOLS = 200  # a hand-picked symbol list
MAX_UNIVERSE_SYMBOLS = 1000  # a stored point-in-time universe expanded over the run window (NIFTY 500 churns past 500)
MAX_RANGE_DAYS = {"daily": 3653, "intraday": 1827}

INDEX_UNDERLYINGS = frozenset({"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"})
_FNO_KEYS = {"underlyings", "options", "futures", "expiry_kind", "expiry_code", "offsets", "types", "interval", "allow_shorts",
             "short_option_margin_pct", "futures_margin_pct", "expiry_exit_days", "index_expiry_exit_days", "option_spread_ticks",
             "futures_source", "margin_rates"}

# Numeric RiskLimits fields a request may override. Unset fields are neutral
# (never bind) so results are driven by the strategy unless the user opts in.
RISK_FIELDS = frozenset(
    {
        "max_loss_per_day_inr",
        "max_loss_per_week_inr",
        "max_loss_per_trade_inr",
        "max_positions",
        "max_orders_per_min",
        "max_orders_per_day",
        "max_loss_per_structure_inr",  # QS-RISK-05: F&O leg group max loss at expiry (0 / unset = no cap)
    }
)


def _now_utc():
    # looked up on services.backtest at call time: that is where callers and tests replace the clock
    from . import backtest

    return backtest._now_utc()


def _bad(msg: str, details: dict[str, Any] | None = None) -> AppError:
    if details is None:
        return AppError(msg, error_code="INVALID_PARAMS", http_status=400)
    return AppError(msg, error_code="INVALID_PARAMS", http_status=400, details=details)


def _parse_date(value: str, field: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise _bad(f"{field} must be an ISO date (YYYY-MM-DD)", {field: "invalid"}) from exc


# ---- fno block --------------------------------------------------------------------------------------------------------


def _fno_bad(msg: str) -> AppError:
    return _bad(msg, {"field": "fno"})


def normalise_fno(raw: Any) -> dict[str, Any]:
    """`fno` request block -> normalised dict, or {} when absent. Margin/exit-day fields stay None (= use Settings at run time)."""
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict):
        raise _fno_bad("fno must be an object")
    unknown = set(raw) - _FNO_KEYS
    if unknown:
        raise _fno_bad(f"Unknown fno field {min(unknown)!r}")
    uls = _fno_underlyings(raw.get("underlyings"))
    options, futures = bool(raw.get("options", True)), bool(raw.get("futures", False))
    if not (options or futures):
        raise _fno_bad("enable options and/or futures")
    expiry_kind = str(raw.get("expiry_kind") or "weekly")
    if expiry_kind not in ("weekly", "monthly"):
        raise _fno_bad("expiry_kind must be weekly or monthly")
    code, offsets, interval, margins, exits, spread = _fno_numbers(raw)
    types = raw.get("types") or ["CE", "PE"]
    _check_fno_ranges(code, offsets, interval, types, margins, exits, spread)
    fut_src = str(raw.get("futures_source") or "dhan")
    if fut_src not in ("dhan", "bhavcopy"):
        raise _fno_bad("futures_source must be dhan (Dhan's near-month daily) or bhavcopy (every NSE contract, 2011 on)")
    out = {"underlyings": uls, "options": options, "futures": futures, "expiry_kind": expiry_kind, "expiry_code": code,
           "offsets": offsets, "types": sorted(set(types)), "interval": interval, "allow_shorts": bool(raw.get("allow_shorts", True)),
           **margins, **exits, "option_spread_ticks": spread, "futures_source": fut_src}
    if raw.get("margin_rates") is not None:  # M26.5: rates recorded by an earlier run (a reproduction keeps them)
        out["margin_rates"] = _normalise_margin_rates(raw["margin_rates"], [u["symbol"] for u in uls])
    return out


def _fno_underlyings(ul_in: Any) -> list[dict[str, str]]:
    if not isinstance(ul_in, list) or not ul_in or len(ul_in) > 20:
        raise _fno_bad("fno.underlyings must be a list of 1-20 {symbol, security_id[, kind]} objects")
    return [_fno_underlying(u) for u in ul_in]


def _fno_underlying(u: Any) -> dict[str, str]:
    if not isinstance(u, dict) or not str(u.get("symbol") or "").strip() or not str(u.get("security_id") or "").strip():
        raise _fno_bad("each underlying needs a symbol and a security_id")
    sym = str(u["symbol"]).strip().upper()
    kind = str(u.get("kind") or ("index" if sym in INDEX_UNDERLYINGS else "stock"))
    if kind not in ("index", "stock"):
        raise _fno_bad("underlying kind must be 'index' or 'stock'")
    return {"symbol": sym, "security_id": str(u["security_id"]).strip(), "kind": kind}


def _optional(raw: dict[str, Any], key: str, cast):
    return None if raw.get(key) is None else cast(raw[key])


def _fno_numbers(raw: dict[str, Any]):
    """(expiry_code, offsets, interval, margins, exit days, spread ticks) as numbers; unset optionals stay None."""
    try:
        code, offsets, interval = int(raw.get("expiry_code", 1)), int(raw.get("offsets", 3)), int(raw.get("interval", 5))
        margins = {k: _optional(raw, k, float) for k in ("short_option_margin_pct", "futures_margin_pct")}
        exits = {k: _optional(raw, k, int) for k in ("expiry_exit_days", "index_expiry_exit_days")}
        spread = _optional(raw, "option_spread_ticks", int)
    except (TypeError, ValueError) as exc:
        raise _fno_bad("fno numeric fields must be numbers") from exc
    return code, offsets, interval, margins, exits, spread


def _check_fno_ranges(code: int, offsets: int, interval: int, types: Any, margins: dict[str, float | None],
                      exits: dict[str, int | None], spread: int | None) -> None:
    if not (1 <= code <= 3) or not (0 <= offsets <= 10) or interval not in (1, 5, 15, 25, 60):
        raise _fno_bad("expiry_code 1-3, offsets 0-10, interval one of 1/5/15/25/60")
    if not isinstance(types, list) or not types or set(types) - {"CE", "PE"}:
        raise _fno_bad("types must be a non-empty subset of CE, PE")
    bad_margin = any(v is not None and not (0 < v <= 1) for v in margins.values())
    if bad_margin or any(v is not None and not (0 <= v <= 10) for v in exits.values()):
        raise _fno_bad("margins must be fractions in (0, 1] and exit days 0-10")
    if spread is not None and not 0 <= spread <= 100:
        raise _fno_bad("option_spread_ticks must be 0-100 ticks")


def _normalise_margin_rates(rec: Any, underlyings: list[str]) -> dict[str, Any]:
    from ..data.fno_margin_sample import PRODUCTS

    try:
        out = {"source": {str(k).upper(): str(v) for k, v in dict(rec.get("source") or {}).items()},
               "sample_date": rec.get("sample_date"),
               **{kind: {str(ul).upper(): {p: float(v[p]) for p in PRODUCTS} for ul, v in dict(rec[kind]).items()}
                  for kind in ("futures", "short_option")}}
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise _fno_bad("fno.margin_rates must hold futures and short_option rates per underlying for MARGIN and INTRADAY") from exc
    rates = [r for kind in ("futures", "short_option") for v in out[kind].values() for r in v.values()]
    if any(not 0 < r <= 1 for r in rates) or set(underlyings) - set(out["futures"]) or set(underlyings) - set(out["short_option"]):
        raise _fno_bad("fno.margin_rates: every underlying needs rates, each a fraction in (0, 1]")
    return out


def resolve_fno(fno: dict[str, Any], defaults: dict[str, Any], data_dir: Any = None) -> dict[str, Any]:
    """Fill the unset margin/exit fields from Settings so the run's config (and hash) records the EFFECTIVE values.
    With `data_dir`, first record per-underlying margin rates (M26.5: run value > latest Dhan sample > Settings)."""
    if not fno:
        return fno
    if data_dir is not None:
        from ..data.fno_margin_sample import resolve_margin_rates

        fno = resolve_margin_rates(fno, defaults, data_dir)
    by_ul = defaults.get("option_spread_ticks_by_underlying") or {}
    out = {**fno, **{k: (defaults[k] if fno.get(k) is None else fno[k]) for k in defaults if k != "option_spread_ticks_by_underlying"}}
    if fno.get("option_spread_ticks") is None and by_ul:
        # one spread per run (the engine prices every option leg with it): the widest of the run's underlyings
        ticks = [by_ul.get(u["symbol"], defaults.get("option_spread_ticks")) for u in fno.get("underlyings") or []]
        ticks = [t for t in ticks if t is not None]
        if ticks:
            out["option_spread_ticks"] = max(ticks)
    return out


# ---- universe block ---------------------------------------------------------------------------------------------------


def normalise_universe(raw: Any) -> dict[str, Any]:
    """`{name, min_adv_inr, min_price, adv_window}`; name = a stored point-in-time universe (optional)."""
    from .universes import NAME_RE

    field = {"field": "universe"}
    if raw in (None, {}):
        raw = {}
    if not isinstance(raw, dict):
        raise _bad("universe must be an object", field)
    unknown = set(raw) - {"name", "min_adv_inr", "min_price", "adv_window"}
    if unknown:
        raise _bad(f"Unknown universe field {min(unknown)!r}", field)
    name = raw.get("name") or None
    if name is not None and not NAME_RE.match(str(name)):
        raise _bad("universe.name must be 1-40 chars of letters, digits, '_' or '-'", field)
    try:
        adv, price, window = float(raw.get("min_adv_inr") or 0), float(raw.get("min_price") or 0), int(raw.get("adv_window", 20))
    except (TypeError, ValueError) as exc:
        raise _bad("universe values must be numbers", field) from exc
    if adv < 0 or price < 0 or not (2 <= window <= 250):
        raise _bad("universe: min_adv_inr and min_price must be >= 0, adv_window 2-250", field)
    return {"name": str(name) if name else None, "min_adv_inr": adv, "min_price": price, "adv_window": window}


# ---- whole request ----------------------------------------------------------------------------------------------------


def validate_request(body: dict[str, Any], *, enforce_limits: bool = True) -> dict[str, Any]:
    """Normalise + validate a BT-01/BT-08 body; raises AppError INVALID_PARAMS.

    ``enforce_limits=False`` lifts the symbol-count and date-range caps that protect the API; only offline research
    commands (``algod strategy-test`` over a whole point-in-time universe) use it."""
    from ..services.coverage import validate_timeframe

    strategy_id = str(body.get("strategy_id") or "").strip()
    if not strategy_id:
        raise _bad("strategy_id is required")
    timeframe = validate_timeframe(str(body.get("timeframe") or ""))
    fno = normalise_fno(body.get("fno"))
    universe = normalise_universe(body.get("universe"))
    symbols = _symbols(body.get("symbols"), bool(fno), bool(universe and universe.get("name")), enforce_limits)
    from_d, to_d, trade_start = _window(body, timeframe, enforce_limits)
    capital = _capital(body)
    slippage_bps = _slippage(body)
    params = _object(body, "params")
    cost_overrides = _cost_overrides(body)
    oos_split = _oos_split(body, from_d, to_d)
    risk_in = _risk(body)
    sizing, fill_model = _sizing_and_fill(body)
    _check_fno_timeframe(fno, timeframe)
    return {
        "strategy_id": strategy_id,
        "symbols": symbols,
        "timeframe": timeframe,
        "from": from_d.isoformat(),
        "to": to_d.isoformat(),
        "initial_capital": str(capital),
        "slippage_bps": slippage_bps,
        "params": params,
        **_engine_options(body),
        "cost_overrides": {str(k): float(v) for k, v in cost_overrides.items()},
        "risk": {str(k): float(v) for k, v in risk_in.items()},
        "oos_split_date": oos_split,
        "sizing": sizing,
        "fill_model": fill_model,
        "adjust_volume": bool(body.get("adjust_volume", True)),
        # M32.7: provisional (live) bars are opt-in; the key is absent when off so earlier config hashes stay the same
        **({"include_provisional": True} if body.get("include_provisional") else {}),
        "universe": universe,
        "fno": fno,
        **({"trade_start": trade_start.isoformat()} if trade_start else {}),  # absent = the hash of every earlier run
    }


def _symbols(raw_symbols: Any, has_fno: bool, has_universe: bool, enforce_limits: bool) -> list[dict[str, str]]:
    """Requested symbols, upper-cased and de-duplicated; may be empty only with an fno or universe block."""
    if raw_symbols in (None, []) and (has_fno or has_universe):
        raw_symbols = []
    if not isinstance(raw_symbols, list) or (not raw_symbols and not has_fno and not has_universe):
        raise _bad("symbols must be a non-empty list (or provide an fno or universe block)")
    from . import backtest

    if enforce_limits and len(raw_symbols) > backtest.MAX_SYMBOLS:
        raise _bad(f"at most {backtest.MAX_SYMBOLS} symbols per run")
    symbols = _unique_symbols(raw_symbols)
    if not symbols and not has_fno and not has_universe:
        raise _bad("no valid symbols")
    return symbols


def _unique_symbols(raw_symbols: list[Any]) -> list[dict[str, str]]:
    """One row per distinct non-blank symbol, first occurrence wins; a non-object item is rejected."""
    symbols: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw_symbols:
        if not isinstance(item, dict):
            raise _bad("each symbol must be an object")
        sym = str(item.get("symbol") or "").strip().upper()
        if not sym or sym in seen:
            continue
        seen.add(sym)
        symbols.append(_symbol_row(sym, item))
    return symbols


def _symbol_row(sym: str, item: dict[str, Any]) -> dict[str, str]:
    return {
        "symbol": sym,
        "segment": str(item.get("segment") or "NSE_EQ").upper(),
        "instrument": str(item.get("instrument") or "EQUITY").upper(),
        "security_id": str(item.get("security_id") or ""),
    }


def _window(body: dict[str, Any], timeframe: str, enforce_limits: bool) -> tuple[date, date, date | None]:
    """(from, to, trade_start); no `to` = the last session whose official bars are settled (M32.7)."""
    from_d = _parse_date(body.get("from"), "from")
    to_d = _parse_date(body["to"], "to") if body.get("to") else NSECalendar().last_official_session(_now_utc())
    if from_d > to_d:
        raise _bad("from must be <= to")
    trade_start = None
    if body.get("trade_start"):  # M31.4: bars before it only warm the strategy up
        trade_start = _parse_date(body.get("trade_start"), "trade_start")
        if not from_d <= trade_start <= to_d:
            raise _bad("trade_start must fall inside from..to")
    span = (to_d - from_d).days + 1
    kind = "daily" if timeframe == "daily" else "intraday"
    if enforce_limits and span > MAX_RANGE_DAYS[kind]:
        raise _bad(f"{timeframe} range of {span} days exceeds the {MAX_RANGE_DAYS[kind]}-day limit")
    return from_d, to_d, trade_start


def _capital(body: dict[str, Any]) -> Decimal:
    try:
        capital = Decimal(str(body.get("initial_capital") or "1000000"))
    except InvalidOperation as exc:
        raise _bad("initial_capital must be a decimal string") from exc
    if capital <= 0:
        raise _bad("initial_capital must be > 0")
    return capital


def _slippage(body: dict[str, Any]) -> float:
    try:
        slippage_bps = float(body.get("slippage_bps", 5.0))
    except (TypeError, ValueError) as exc:
        raise _bad("slippage_bps must be numeric") from exc
    if not (0 <= slippage_bps <= 1000):
        raise _bad("slippage_bps must be within [0, 1000]")
    return slippage_bps


def _object(body: dict[str, Any], key: str) -> dict[str, Any]:
    value = body.get(key) or {}
    if not isinstance(value, dict):
        raise _bad(f"{key} must be an object")
    return value


def _cost_overrides(body: dict[str, Any]) -> dict[str, Any]:
    cost_overrides = _object(body, "cost_overrides")
    for k, v in cost_overrides.items():
        if not isinstance(v, (int, float)) or float(v) < 0:
            raise _bad("cost_overrides values must be numbers >= 0", {str(k): "invalid"})
    return cost_overrides


def _oos_split(body: dict[str, Any], from_d: date, to_d: date) -> str | None:
    oos_raw = body.get("oos_split_date")
    if not oos_raw:
        return None
    oos_d = _parse_date(oos_raw, "oos_split_date")
    if not (from_d < oos_d <= to_d):
        raise _bad("oos_split_date must be after 'from' and on/before 'to'")
    return oos_d.isoformat()


def _risk(body: dict[str, Any]) -> dict[str, Any]:
    risk_in = _object(body, "risk")
    unknown = sorted(set(risk_in) - RISK_FIELDS)
    if unknown:
        raise _bad(f"Unknown risk field {unknown[0]!r}", {"fields": unknown, "allowed": sorted(RISK_FIELDS)})
    for k, v in risk_in.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or float(v) < 0:
            raise _bad("risk values must be numbers >= 0", {k: "invalid"})
    return risk_in


def _sizing_and_fill(body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    from ..sizing import SizingError

    try:
        sizing = SizingConfig.from_dict(body.get("sizing")).to_dict()
    except SizingError as exc:
        raise _bad(str(exc), {"field": "sizing"}) from exc
    try:
        fill_model = FillModel.from_dict(body.get("fill_model")).to_dict()
    except FillModelError as exc:
        raise _bad(str(exc), {"field": "fill_model"}) from exc
    return sizing, fill_model


def _check_fno_timeframe(fno: dict[str, Any], timeframe: str) -> None:
    if not fno:
        return
    if fno["options"] and fno["futures"]:
        raise _fno_bad("run options and futures separately: expired options are intraday, expired futures are daily only")
    if fno["futures"] and timeframe != "daily":
        raise _fno_bad("expired futures are available as daily bars only - set the timeframe to daily")
    if fno["options"]:
        # M28: the timeframe is the signal symbols' bars; option contracts may be finer when it divides evenly (e.g. 5m
        # index signal, 1m contracts) - the engine shows each coarser bar only once it has closed (M27.1)
        tf_min = int(timeframe[:-1]) if timeframe.endswith("m") and timeframe[:-1].isdigit() else None
        if tf_min is None or tf_min < fno["interval"] or tf_min % fno["interval"]:
            raise _fno_bad(f"timeframe {timeframe!r} must be the option interval ({fno['interval']}m) or a multiple of it "
                           "- expired options are intraday")


def _engine_options(body: dict[str, Any]) -> dict[str, Any]:
    """Engine switches, in the key order earlier configs were hashed with."""
    return {
        "allow_overnight": bool(body.get("allow_overnight", False)),
        "force_intraday_squareoff": bool(body.get("force_intraday_squareoff", False)),
        "order_ttl_bars": int(body.get("order_ttl_bars", 1) or 1),
        "reject_zero_volume_fills": bool(body.get("reject_zero_volume_fills", False)),
        "enforce_max_hold": bool(body.get("enforce_max_hold", False)),
        "max_hold_trading_days": int(body.get("max_hold_trading_days", 5) or 5),
        "max_hold_calendar_days": int(body.get("max_hold_calendar_days", 7) or 7),
        "benchmark": str(body["benchmark"]) if body.get("benchmark") else None,
    }
