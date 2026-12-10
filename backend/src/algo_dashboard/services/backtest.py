"""Backtest service (API_SPEC BT-*): queue, run, artifacts, read/delete.

Runs reuse the generic `BacktestEngine` + `repro.save_backtest_run` (which
stores the full input config, config/code/data hashes and writes the
trades/equity/summary artifacts). The strategy comes from the registry —
the platform ships none, so a request for an unregistered id fails with
`PRECONDITION_FAILED` until plugins land (M6).
"""

from __future__ import annotations

import json
import logging
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..backtest.costs import CostModel
from ..backtest.engine import BacktestEngine
from ..backtest.fillmodel import FillModel, FillModelError
from ..backtest.repro import save_backtest_run
from ..clock import utc_iso
from ..config import Settings
from ..data.calendar import NSECalendar
from ..data.store import BarStore
from ..db import Database
from ..errors import AppError
from ..sizing import SizingConfig
from ..strategies import registry as strategy_registry
from ..types import Instrument, Segment

if TYPE_CHECKING:  # pragma: no cover
    import pandas as pd

logger = logging.getLogger(__name__)

TIMEFRAMES = ("1m", "5m", "15m", "25m", "60m", "daily")
MAX_SYMBOLS = 200  # a hand-picked symbol list
MAX_UNIVERSE_SYMBOLS = 1000  # a stored point-in-time universe expanded over the run window (NIFTY 500 churns past 500)
MAX_RANGE_DAYS = {"daily": 3653, "intraday": 1827}


def _now_utc():
    from ..clock import RealClock

    return RealClock().now_utc()


def _now() -> str:

    return utc_iso()


def _parse_date(value: str, field: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise AppError(
            f"{field} must be an ISO date (YYYY-MM-DD)",
            error_code="INVALID_PARAMS",
            http_status=400,
            details={field: "invalid"},
        ) from exc


INDEX_UNDERLYINGS = frozenset({"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"})
_FNO_KEYS = {"underlyings", "options", "futures", "expiry_kind", "expiry_code", "offsets", "types", "interval", "allow_shorts",
             "short_option_margin_pct", "futures_margin_pct", "expiry_exit_days", "index_expiry_exit_days", "option_spread_ticks",
             "futures_source", "margin_rates"}


def _fno_bad(msg: str) -> AppError:
    return AppError(msg, error_code="INVALID_PARAMS", http_status=400, details={"field": "fno"})


def normalise_fno(raw: Any) -> dict[str, Any]:
    """`fno` request block -> normalised dict, or {} when absent. Margin/exit-day fields stay None (= use Settings at run time)."""
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict):
        raise _fno_bad("fno must be an object")
    unknown = set(raw) - _FNO_KEYS
    if unknown:
        raise _fno_bad(f"Unknown fno field {min(unknown)!r}")
    ul_in = raw.get("underlyings")
    if not isinstance(ul_in, list) or not ul_in or len(ul_in) > 20:
        raise _fno_bad("fno.underlyings must be a list of 1-20 {symbol, security_id[, kind]} objects")
    uls = []
    for u in ul_in:
        if not isinstance(u, dict) or not str(u.get("symbol") or "").strip() or not str(u.get("security_id") or "").strip():
            raise _fno_bad("each underlying needs a symbol and a security_id")
        sym = str(u["symbol"]).strip().upper()
        kind = str(u.get("kind") or ("index" if sym in INDEX_UNDERLYINGS else "stock"))
        if kind not in ("index", "stock"):
            raise _fno_bad("underlying kind must be 'index' or 'stock'")
        uls.append({"symbol": sym, "security_id": str(u["security_id"]).strip(), "kind": kind})
    options, futures = bool(raw.get("options", True)), bool(raw.get("futures", False))
    if not (options or futures):
        raise _fno_bad("enable options and/or futures")
    expiry_kind = str(raw.get("expiry_kind") or "weekly")
    if expiry_kind not in ("weekly", "monthly"):
        raise _fno_bad("expiry_kind must be weekly or monthly")
    try:
        code, offsets, interval = int(raw.get("expiry_code", 1)), int(raw.get("offsets", 3)), int(raw.get("interval", 5))
        margins = {k: (None if raw.get(k) is None else float(raw[k])) for k in ("short_option_margin_pct", "futures_margin_pct")}
        exits = {k: (None if raw.get(k) is None else int(raw[k])) for k in ("expiry_exit_days", "index_expiry_exit_days")}
        spread = None if raw.get("option_spread_ticks") is None else int(raw["option_spread_ticks"])
    except (TypeError, ValueError) as exc:
        raise _fno_bad("fno numeric fields must be numbers") from exc
    types = raw.get("types") or ["CE", "PE"]
    if not (1 <= code <= 3) or not (0 <= offsets <= 10) or interval not in (1, 5, 15, 25, 60):
        raise _fno_bad("expiry_code 1-3, offsets 0-10, interval one of 1/5/15/25/60")
    if not isinstance(types, list) or not types or set(types) - {"CE", "PE"}:
        raise _fno_bad("types must be a non-empty subset of CE, PE")
    if any(v is not None and not (0 < v <= 1) for v in margins.values()) or any(v is not None and not (0 <= v <= 10) for v in exits.values()):
        raise _fno_bad("margins must be fractions in (0, 1] and exit days 0-10")
    if spread is not None and not 0 <= spread <= 100:
        raise _fno_bad("option_spread_ticks must be 0-100 ticks")
    fut_src = str(raw.get("futures_source") or "dhan")
    if fut_src not in ("dhan", "bhavcopy"):
        raise _fno_bad("futures_source must be dhan (Dhan's near-month daily) or bhavcopy (every NSE contract, 2011 on)")
    out = {"underlyings": uls, "options": options, "futures": futures, "expiry_kind": expiry_kind, "expiry_code": code,
           "offsets": offsets, "types": sorted(set(types)), "interval": interval, "allow_shorts": bool(raw.get("allow_shorts", True)),
           **margins, **exits, "option_spread_ticks": spread, "futures_source": fut_src}
    if raw.get("margin_rates") is not None:  # M26.5: rates recorded by an earlier run (a reproduction keeps them)
        out["margin_rates"] = _normalise_margin_rates(raw["margin_rates"], [u["symbol"] for u in uls])
    return out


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


def normalise_universe(raw: Any) -> dict[str, Any]:
    """`{name, min_adv_inr, min_price, adv_window}`; name = a stored point-in-time universe (optional)."""
    from .universes import NAME_RE

    if raw in (None, {}):
        raw = {}
    if not isinstance(raw, dict):
        raise AppError("universe must be an object", error_code="INVALID_PARAMS", http_status=400, details={"field": "universe"})
    unknown = set(raw) - {"name", "min_adv_inr", "min_price", "adv_window"}
    if unknown:
        raise AppError(f"Unknown universe field {min(unknown)!r}", error_code="INVALID_PARAMS", http_status=400, details={"field": "universe"})
    name = raw.get("name") or None
    if name is not None and not NAME_RE.match(str(name)):
        raise AppError("universe.name must be 1-40 chars of letters, digits, '_' or '-'", error_code="INVALID_PARAMS", http_status=400, details={"field": "universe"})
    try:
        adv, price, window = float(raw.get("min_adv_inr") or 0), float(raw.get("min_price") or 0), int(raw.get("adv_window", 20))
    except (TypeError, ValueError) as exc:
        raise AppError("universe values must be numbers", error_code="INVALID_PARAMS", http_status=400, details={"field": "universe"}) from exc
    if adv < 0 or price < 0 or not (2 <= window <= 250):
        raise AppError("universe: min_adv_inr and min_price must be >= 0, adv_window 2-250", error_code="INVALID_PARAMS", http_status=400, details={"field": "universe"})
    return {"name": str(name) if name else None, "min_adv_inr": adv, "min_price": price, "adv_window": window}


def build_universe(config: dict[str, Any], data: dict[str, Any], data_dir):
    """The engine universe for a run, or None when neither a stored universe nor a liquidity rule is requested."""
    u = config.get("universe") or {}
    inner = None
    if u.get("name") or u.get("min_adv_inr") or u.get("min_price"):
        from ..data.liquidity import LiquidUniverse
        from .universes import load_point_in_time

        base = load_point_in_time(data_dir, u["name"]) if u.get("name") else None
        inner = LiquidUniverse(data, base, u.get("min_adv_inr", 0.0), u.get("min_price", 0.0), u.get("adv_window", 20))
    snaps = _surveillance_snapshots(config, data_dir)
    if not snaps:
        return inner
    from .margins import SurveillanceUniverse

    return SurveillanceUniverse(inner, list(data), snaps)  # M26.4: listed stocks dropped from their snapshot's date


def _surveillance_snapshots(config: dict[str, Any], data_dir) -> list:
    """Surveillance-list snapshots dated within the run (none before the first margins-import)."""
    from pathlib import Path

    from .margins import surveillance_snapshots

    db_path = Path(data_dir) / "algo.db"
    if not config.get("to") or not db_path.exists():
        return []
    return surveillance_snapshots(Database(db_path), until=date.fromisoformat(str(config["to"])[:10]))


def validate_request(body: dict[str, Any], *, enforce_limits: bool = True) -> dict[str, Any]:
    """Normalise + validate a BT-01/BT-08 body; raises AppError INVALID_PARAMS.

    ``enforce_limits=False`` lifts the symbol-count and date-range caps that protect the API; only offline research
    commands (``algod strategy-test`` over a whole point-in-time universe) use it."""
    from ..services.coverage import validate_timeframe

    strategy_id = str(body.get("strategy_id") or "").strip()
    if not strategy_id:
        raise AppError("strategy_id is required", error_code="INVALID_PARAMS", http_status=400)

    timeframe = validate_timeframe(str(body.get("timeframe") or ""))

    fno = normalise_fno(body.get("fno"))
    universe = normalise_universe(body.get("universe"))
    has_universe = bool(universe and universe.get("name"))
    raw_symbols = body.get("symbols")
    if raw_symbols in (None, []) and (fno or has_universe):
        raw_symbols = []
    if not isinstance(raw_symbols, list) or (not raw_symbols and not fno and not has_universe):
        raise AppError("symbols must be a non-empty list (or provide an fno or universe block)", error_code="INVALID_PARAMS", http_status=400)
    if enforce_limits and len(raw_symbols) > MAX_SYMBOLS:
        raise AppError(f"at most {MAX_SYMBOLS} symbols per run", error_code="INVALID_PARAMS", http_status=400)
    symbols: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw_symbols:
        if not isinstance(item, dict):
            raise AppError("each symbol must be an object", error_code="INVALID_PARAMS", http_status=400)
        sym = str(item.get("symbol") or "").strip().upper()
        if not sym or sym in seen:
            continue
        seen.add(sym)
        symbols.append(
            {
                "symbol": sym,
                "segment": str(item.get("segment") or "NSE_EQ").upper(),
                "instrument": str(item.get("instrument") or "EQUITY").upper(),
                "security_id": str(item.get("security_id") or ""),
            }
        )
    if not symbols and not fno and not has_universe:
        raise AppError("no valid symbols", error_code="INVALID_PARAMS", http_status=400)

    from_d = _parse_date(body.get("from"), "from")
    # M32.7: no `to` = the last session whose official bars are settled (a run never ends on a half-built day)
    to_d = _parse_date(body["to"], "to") if body.get("to") else NSECalendar().last_official_session(_now_utc())
    if from_d > to_d:
        raise AppError("from must be <= to", error_code="INVALID_PARAMS", http_status=400)
    trade_start = None
    if body.get("trade_start"):  # M31.4: bars before it only warm the strategy up
        trade_start = _parse_date(body.get("trade_start"), "trade_start")
        if not from_d <= trade_start <= to_d:
            raise AppError("trade_start must fall inside from..to", error_code="INVALID_PARAMS", http_status=400)
    span = (to_d - from_d).days + 1
    kind = "daily" if timeframe == "daily" else "intraday"
    if enforce_limits and span > MAX_RANGE_DAYS[kind]:
        raise AppError(
            f"{timeframe} range of {span} days exceeds the {MAX_RANGE_DAYS[kind]}-day limit",
            error_code="INVALID_PARAMS",
            http_status=400,
        )

    cap_raw = str(body.get("initial_capital") or "1000000")
    try:
        capital = Decimal(cap_raw)
    except InvalidOperation as exc:
        raise AppError("initial_capital must be a decimal string", error_code="INVALID_PARAMS", http_status=400) from exc
    if capital <= 0:
        raise AppError("initial_capital must be > 0", error_code="INVALID_PARAMS", http_status=400)

    try:
        slippage_bps = float(body.get("slippage_bps", 5.0))
    except (TypeError, ValueError) as exc:
        raise AppError("slippage_bps must be numeric", error_code="INVALID_PARAMS", http_status=400) from exc
    if not (0 <= slippage_bps <= 1000):
        raise AppError("slippage_bps must be within [0, 1000]", error_code="INVALID_PARAMS", http_status=400)

    params = body.get("params") or {}
    if not isinstance(params, dict):
        raise AppError("params must be an object", error_code="INVALID_PARAMS", http_status=400)
    cost_overrides = body.get("cost_overrides") or {}
    if not isinstance(cost_overrides, dict):
        raise AppError("cost_overrides must be an object", error_code="INVALID_PARAMS", http_status=400)
    for k, v in cost_overrides.items():
        if not isinstance(v, (int, float)) or float(v) < 0:
            raise AppError(
                "cost_overrides values must be numbers >= 0",
                error_code="INVALID_PARAMS",
                http_status=400,
                details={str(k): "invalid"},
            )

    oos_raw = body.get("oos_split_date")
    oos_split: str | None = None
    if oos_raw:
        oos_d = _parse_date(oos_raw, "oos_split_date")
        if not (from_d < oos_d <= to_d):
            raise AppError(
                "oos_split_date must be after 'from' and on/before 'to'",
                error_code="INVALID_PARAMS",
                http_status=400,
            )
        oos_split = oos_d.isoformat()

    risk_in = body.get("risk") or {}
    if not isinstance(risk_in, dict):
        raise AppError("risk must be an object", error_code="INVALID_PARAMS", http_status=400)
    unknown = sorted(set(risk_in) - RISK_FIELDS)
    if unknown:
        raise AppError(
            f"Unknown risk field {unknown[0]!r}",
            error_code="INVALID_PARAMS",
            http_status=400,
            details={"fields": unknown, "allowed": sorted(RISK_FIELDS)},
        )
    for k, v in risk_in.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or float(v) < 0:
            raise AppError(
                "risk values must be numbers >= 0",
                error_code="INVALID_PARAMS",
                http_status=400,
                details={k: "invalid"},
            )

    from ..sizing import SizingError

    try:
        sizing = SizingConfig.from_dict(body.get("sizing")).to_dict()
    except SizingError as exc:
        raise AppError(str(exc), error_code="INVALID_PARAMS", http_status=400, details={"field": "sizing"}) from exc

    try:
        fill_model = FillModel.from_dict(body.get("fill_model")).to_dict()
    except FillModelError as exc:
        raise AppError(str(exc), error_code="INVALID_PARAMS", http_status=400, details={"field": "fill_model"}) from exc

    if fno:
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

    return {
        "strategy_id": strategy_id,
        "symbols": symbols,
        "timeframe": timeframe,
        "from": from_d.isoformat(),
        "to": to_d.isoformat(),
        "initial_capital": str(capital),
        "slippage_bps": slippage_bps,
        "params": params,
        "allow_overnight": bool(body.get("allow_overnight", False)),
        "force_intraday_squareoff": bool(body.get("force_intraday_squareoff", False)),
        "order_ttl_bars": int(body.get("order_ttl_bars", 1) or 1),
        "reject_zero_volume_fills": bool(body.get("reject_zero_volume_fills", False)),
        "enforce_max_hold": bool(body.get("enforce_max_hold", False)),
        "max_hold_trading_days": int(body.get("max_hold_trading_days", 5) or 5),
        "max_hold_calendar_days": int(body.get("max_hold_calendar_days", 7) or 7),
        "benchmark": str(body["benchmark"]) if body.get("benchmark") else None,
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


# ---- concurrency limit -----------------------------------------------------

_slots: threading.BoundedSemaphore | None = None
_slot_limit: int | None = None
_slots_lock = threading.Lock()


@contextmanager
def backtest_slot():
    """Global cap on simultaneously running backtests (MAX_CONCURRENT_BACKTESTS)."""
    global _slots
    with _slots_lock:
        if _slots is None:
            limit = _slot_limit or Settings.load().max_concurrent_backtests
            _slots = threading.BoundedSemaphore(limit)
    sem = _slots
    sem.acquire()
    try:
        yield
    finally:
        sem.release()


# ---- risk gate -------------------------------------------------------------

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
_NEUTRAL_RISK = {
    "max_loss_per_day_inr": 1e18,
    "max_loss_per_week_inr": 1e18,
    "max_loss_per_trade_inr": 0.0,  # 0 disables the per-trade check
    "max_positions": 10_000,
    "max_orders_per_min": 10_000_000,
    "max_orders_per_day": 10_000_000,
    "max_loss_per_structure_inr": 0.0,
}


def build_risk_manager(config: dict[str, Any]):
    """Every backtest order goes through RiskManager (neutral unless overridden)."""
    from datetime import time

    from ..execution.risk import RiskLimits, RiskManager

    vals = {**_NEUTRAL_RISK, **(config.get("risk") or {})}
    limits = RiskLimits(
        max_loss_per_day_inr=float(vals["max_loss_per_day_inr"]),
        max_loss_per_week_inr=float(vals["max_loss_per_week_inr"]),
        max_loss_per_trade_inr=float(vals["max_loss_per_trade_inr"]),
        max_positions=int(vals["max_positions"]),
        max_orders_per_min=int(vals["max_orders_per_min"]),
        max_orders_per_day=int(vals["max_orders_per_day"]),
        max_loss_per_structure_inr=float(vals["max_loss_per_structure_inr"]),
        entry_start=time(0, 0),
        entry_end=time(23, 59, 59),
        # overnight policy is the engine's (allow_overnight / force_intraday_squareoff);
        # the gate must not double-apply it or CNC backtests would never trade.
        allow_overnight=True,
    )
    return RiskManager(limits=limits)


# ---- cost model ------------------------------------------------------------


def build_cost_model(config: dict[str, Any]) -> CostModel:
    """defaults → stored per-segment overrides → request-level overrides → slippage."""
    from .cost_settings import stored_overrides

    kwargs: dict[str, float] = dict(stored_overrides())
    kwargs.update(config.get("cost_overrides") or {})
    unknown = set(kwargs) - set(CostModel.__dataclass_fields__)
    if unknown:
        raise AppError(
            f"Unknown cost field {min(unknown)!r}",
            error_code="INVALID_PARAMS",
            http_status=400,
            details={"fields": sorted(unknown)},
        )
    model = CostModel(**kwargs)
    model.slippage_pct = config["slippage_bps"] / 10_000.0
    return model


# ---- instruments -----------------------------------------------------------


def _instruments_for(config: dict[str, Any]) -> dict[str, Instrument]:
    """Master row when available, else a sane construction from the request."""
    from ..services.instruments import get_instrument

    settings = Settings.load()
    db = Database(settings.data_dir / "algo.db")
    out: dict[str, Instrument] = {}
    for s in config["symbols"]:
        row = None
        try:
            iid = "|".join(
                [
                    s["segment"],
                    s["symbol"],
                    s["instrument"],
                    s["security_id"],
                    "",
                    "",
                    "",
                ]
            )
            row = get_instrument(db, iid)
        except Exception:  # noqa: BLE001 — master may not be synced yet
            row = None
        if row is not None:
            out[s["symbol"]] = Instrument(
                security_id=str(row.get("security_id") or s["security_id"] or ""),
                symbol=s["symbol"],
                segment=Segment(s["segment"]),
                instrument_type=s["instrument"],
                lot_size=int(row.get("lot_size") or 1),
                margin_pct=float(row.get("margin_pct") or 1.0),
                tick_size=float(row.get("tick_size") or 0.05),
                underlying=str(row.get("underlying") or ""),
            )
        else:
            out[s["symbol"]] = Instrument(
                security_id=s["security_id"] or "",
                symbol=s["symbol"],
                segment=Segment(s["segment"]) if s["segment"] in Segment.__members__ else Segment.NSE_EQ,
                instrument_type=s["instrument"],
            )
    return out


def _build_strategy(config: dict[str, Any]):
    cls = strategy_registry.require(config["strategy_id"])
    params = dict(config.get("params") or {})
    model = getattr(cls, "params_model", None)
    if model is not None:
        try:
            validated = model.model_validate(params)
        except Exception as exc:  # pydantic ValidationError
            raise AppError(
                f"Invalid strategy params: {exc}",
                error_code="INVALID_PARAMS",
                http_status=400,
            ) from exc
        params = validated.model_dump()
    try:
        return cls(**params)
    except TypeError as exc:
        raise AppError(
            f"Could not construct strategy {config['strategy_id']!r}: {exc}",
            error_code="INVALID_PARAMS",
            http_status=400,
        ) from exc


# ---- the job ---------------------------------------------------------------


PIN_ATTEMPTS = 3


def _pin(store: BarStore, db: Database, symbol: str, timeframe: str) -> tuple[Any, ...]:
    """What identifies the file a symbol is read from: the catalog generation and the file's stat (the catalog may lag)."""
    from ..data.catalog import generation

    path = store._path(symbol, timeframe)
    st = path.stat() if path.exists() else None
    return generation(db, symbol, timeframe), (st.st_mtime_ns, st.st_size) if st else None


def load_run_data_pinned(config: dict[str, Any], settings: Settings,
                         db: Database) -> tuple[dict[str, Any], dict[str, int | None], list[str]]:
    """Bars for a run, each pinned to the catalog generation it was read from (M32.7). A symbol whose file changes while
    it is read (a sync rebase) is read again, up to 3 times. Returns (bars, symbol -> generation, re-read symbols).
    Dhan daily VOLUME is raw across splits/bonuses (prices are adjusted), so daily volume is re-based from the recorded
    corporate actions unless the request opts out (`adjust_volume: false`). Empty -> 412."""
    store = BarStore(settings.data_dir)
    tf = config["timeframe"]
    data: dict[str, Any] = {}
    pins: dict[str, int | None] = {}
    reread: list[str] = []
    for sym in (s["symbol"] for s in config["symbols"]):
        for attempt in range(PIN_ATTEMPTS):
            before = _pin(store, db, sym, tf)
            got = store.load_many([sym], tf, config["from"], config["to"])
            after = _pin(store, db, sym, tf)
            if before == after:
                break
            if attempt == 0:
                reread.append(sym)
        else:
            raise AppError(f"{sym} {tf} bars kept changing while they were read (a data sync is rewriting them) - retry the run",
                           error_code="CONFLICT", http_status=409)
        if sym in got:
            data[sym] = got[sym]
            pins[sym] = after[0]
    if not data:
        raise AppError(
            f"No bars in store for {config['from']}..{config['to']} (run a market-data ingest first)",
            error_code="PRECONDITION_FAILED",
            http_status=412,
        )
    if config.get("adjust_volume", True) and tf == "daily":
        from ..data.corporate_actions import CorporateActionStore, adjust_daily_volume

        actions = CorporateActionStore(db)
        data = {sym: adjust_daily_volume(df, actions.actions_for(sym)) for sym, df in data.items()}
    return data, pins, reread


def load_run_data(config: dict[str, Any], settings: Settings, db: Database) -> dict[str, Any]:
    """Bars for a run (see `load_run_data_pinned`)."""
    return load_run_data_pinned(config, settings, db)[0]


def make_dhan_client(settings: Settings):
    """The Dhan client used for on-demand F&O history (patched in tests)."""
    from ..data.dhan_client import DhanClient

    return DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)


@dataclass
class RunInputs:
    data: dict[str, Any]
    instruments: dict[str, Instrument]
    warnings: list[str]
    # index underlying -> {date -> NSE official close}: the settlement price of index F&O (QS-DATA-07)
    settlement_closes: dict[str, dict[date, float]] = field(default_factory=dict)
    # M32.7: symbol -> catalog generation the bars were read from (store symbols only; F&O contracts are not catalogued)
    pins: dict[str, int | None] = field(default_factory=dict)


def resolve_intraday_margin(config: dict[str, Any], db: Database) -> str | None:
    """M26.3: record in `config["intraday_margin"]` the intraday margin rate of every NSE equity symbol of the run
    (latest margin-sheet snapshot, Settings cap) unless the config already carries them (a reproduction); return the
    run warning that says which snapshot and cap were used. None when the run has no equity symbols."""
    from .app_settings import get_defaults
    from .margins import IntradayMargins, intraday_margin_rates

    syms = [s["symbol"] for s in config.get("symbols") or [] if s.get("segment", "NSE_EQ") == "NSE_EQ"]
    if not syms:
        return None
    rec = config.get("intraday_margin")
    if rec is None:
        cap = float(get_defaults(db)["margins"]["equity_intraday_leverage_cap"])
        got = intraday_margin_rates(db, syms, cap)
        config["intraday_margin"] = got.as_config()
        return got.warning()
    day = rec.get("snapshot_date")
    return IntradayMargins(rates=rec.get("rates") or {}, snapshot_date=date.fromisoformat(day) if day else None,
                           cap=float(rec.get("cap") or 1.0),
                           missing=[s for s in syms if s not in (rec.get("rates") or {})]).warning()


def _engine_margin_kwargs(config: dict[str, Any]) -> dict[str, Any]:
    rec = config.get("intraday_margin") or {}
    return {"intraday_margin": rec["rates"]} if rec.get("rates") else {}


def load_run_inputs(config: dict[str, Any], settings: Settings, db: Database) -> RunInputs:
    """Equity bars + (optionally) on-demand F&O contracts, with the instruments and data warnings for a run."""
    from ..data.fno_data import FnoDataService
    from ..data.fno_reference import FnoReference

    data, pins, reread = load_run_data_pinned(config, settings, db) if config["symbols"] else ({}, {}, [])
    instruments = _instruments_for(config) if config["symbols"] else {}
    warnings: list[str] = []
    if reread:
        warnings.append(f"re-read {len(reread)} symbol(s) rewritten while loading ({', '.join(reread[:5])}) - the run used the new bars")
    lev_warning = resolve_intraday_margin(config, db)
    if lev_warning:
        warnings.append(lev_warning)
    settlement: dict[str, dict[date, float]] = {}
    fno = config.get("fno") or {}
    if fno:
        from ..data.fno_margin_sample import FnoMarginRates, margin_rates_warning

        rates = FnoMarginRates.from_fno(fno)
        rate_warning = margin_rates_warning(fno)
        if rate_warning:
            warnings.append(rate_warning)
        ref = FnoReference(db)
        svc = FnoDataService(make_dhan_client(settings), settings.data_dir, ref, futures_margin=fno["futures_margin_pct"])
        start, end = date.fromisoformat(config["from"]), date.fromisoformat(config["to"])
        for u in fno["underlyings"]:
            idx = u["kind"] == "index"
            svc.futures_margin = rates.future(u["symbol"], "MARGIN")  # sizing sees the NRML rate; fills use the product's
            parts = []
            if fno["options"]:
                parts.append(svc.option_contracts(
                    underlying=u["symbol"], security_id=u["security_id"], segment="NSE_FNO", instrument="OPTIDX" if idx else "OPTSTK",
                    start=start, end=end, expiry_flag="WEEK" if fno["expiry_kind"] == "weekly" else "MONTH",
                    expiry_code=fno["expiry_code"], offsets=list(range(-fno["offsets"], fno["offsets"] + 1)), types=fno["types"],
                    interval=fno["interval"]))
            if fno["futures"] and fno.get("futures_source") == "bhavcopy":
                parts.append(bhavcopy_futures(settings, db, u["symbol"], "FUTIDX" if idx else "FUTSTK", start, end))
            elif fno["futures"]:
                parts.append(svc.future_contracts(
                    underlying=u["symbol"], security_id=u["security_id"], segment="NSE_FNO", instrument="FUTIDX" if idx else "FUTSTK",
                    start=start, end=end))
            for fd in parts:
                if not fd.frames:
                    first = next(iter(fd.missing.values()), ["no data returned"])
                    raise AppError(f"No F&O data for {u['symbol']} {start}..{end}: {first[0]} (check the expiry rules and your Dhan Data API access)",
                                   error_code="PRECONDITION_FAILED", http_status=412)
                data.update(fd.frames)
                instruments.update(svc.instruments(fd))
                warnings += svc.instruments_warnings(fd)
                if fd.missing:
                    days = sorted(fd.missing)
                    warnings.append(f"{u['symbol']}: Dhan had no data for {len(days)} day(s) or offset(s), e.g. {days[0]} ({fd.missing[days[0]][0]}) - those bars are absent, not estimated")
        index_uls = [u["symbol"] for u in fno["underlyings"] if u["kind"] == "index"]
        if index_uls:
            from ..data.index_settlement import official_closes
            from ..data.nse_archives import NSEArchive

            settlement = official_closes(NSEArchive(settings.data_dir, db), index_uls, start, end)
            for u in index_uls:
                if not settlement.get(u.upper()):
                    warnings.append(f"{u}: no NSE official closing values on file for {start}..{end} - index F&O held to expiry "
                                    "settles on Dhan's spot instead (run `make data-nse` to fetch the index_close archive)")
    if not data:
        raise AppError("No bars to run on", error_code="PRECONDITION_FAILED", http_status=412)
    return RunInputs(data, instruments, list(dict.fromkeys(warnings)), settlement, pins)


def bhavcopy_futures(settings: Settings, db: Database, underlying: str, instrument: str, start: date, end: date):
    """M28 (L08): every futures contract's daily bars from the stored NSE F&O bhavcopies (2011 on), so a roll can trade
    the next month while the near month is still listed. Bars at IST midnight, like the daily BarStore."""
    import pandas as pd

    from ..data.continuous import contracts_from_fo_bhavcopy
    from ..data.fno_data import FnoData
    from ..data.fo_reference_check import load_index_fo
    from ..data.nse_archives import NSEArchive

    archive = NSEArchive(settings.data_dir, db)
    u = underlying.upper()
    out = FnoData(start=start, end=end, instrument=instrument, underlying=u)
    for year in range(start.year, end.year + 1):  # a year at a time: the files are mostly option rows
        f = load_index_fo(archive, max(start, date(year, 1, 1)), min(end, date(year, 12, 31)))
        if f.empty:
            continue
        f = f[(f["instrument"] == instrument) & (f["symbol"] == u)]
        for c in contracts_from_fo_bhavcopy(f, u, instrument):
            prev = out.frames.get(c.contract_symbol)
            out.frames[c.contract_symbol] = c.bars if prev is None else pd.concat([prev, c.bars]).sort_index()
    if not out.frames:
        out.missing[start.isoformat()] = [f"no {u} {instrument} rows in the stored NSE F&O bhavcopies (run nse-fetch)"]
    return out


def run_warnings(result, input_warnings: list[str]) -> list[str]:
    """Plain-language notes a reader of the run needs (F&O approximations and flagged events)."""
    w = list(input_warnings)
    sk = result.skipped_trades
    if n := sk.get("uncovered_short_option_entries"):
        w.append(f"{n} short option entr{'y was' if n == 1 else 'ies were'} not hedged by a long option of the same underlying and expiry "
                 "(undefined risk; the margin shown is an approximation and may understate the real requirement)")
    if n := sk.get("physical_settlement_avoided"):
        w.append(f"{n} stock F&O position(s) were closed before expiry; physical settlement is not modelled")
    if n := sk.get("expiry_settled_on_spot"):
        w.append(f"{n} index F&O settlement(s) had no NSE official close and used Dhan's spot on the contract's last bar")
    if n := sk.get("expiry_settled_on_last_price"):
        w.append(f"{n} index F&O settlement(s) had neither an official close nor a spot value and used the contract's last price")
    if n := sk.get("hedge_closed_before_short"):
        w.append(f"{n} forced close(s) of a long option left the short it covered on naked margin (cash was moved into that margin)")
    if n := sk.get("expiry_day_bars_missing"):
        w.append(f"{n} contract(s) had no bars on expiry day - usually the strike had moved outside the fetched window (Dhan serves "
                 "strikes relative to spot; widen the offsets to see it), else a data gap; they were still settled at that day's official close")
    return w


HOLDOUT_WARNING = (
    "This run read the locked hold-out window; the read is recorded in the research ledger "
    "(or, for a strategy with no pre-registration, only flagged here)."
)


def run_backtest(log, params: dict[str, Any]) -> dict[str, Any]:
    """Job fn: validate → load bars → engine → persist artifacts + hashes."""
    config = validate_request(params)
    settings = Settings.load()
    db = Database(settings.data_dir / "algo.db")
    if config["fno"]:
        from .app_settings import get_defaults

        config["fno"] = resolve_fno(config["fno"], get_defaults(db)["fno"], settings.data_dir)  # the run records the EFFECTIVE margins

    log("Loading bars…", 10)
    store = BarStore(settings.data_dir)
    inputs = load_run_inputs(config, settings, db)

    strategy = _build_strategy(config)  # raises 412 when nothing registered
    cost_model = build_cost_model(config)

    log("Waiting for a backtest slot…", 25)
    with backtest_slot():
        return _run_engine(log, params, config, settings, db, store, inputs.data, inputs.instruments, cost_model, strategy, inputs.warnings,
                           settlement_closes=inputs.settlement_closes, data_pins=inputs.pins)


def load_benchmark(config: dict[str, Any], settings: Settings, store: BarStore | None = None) -> pd.DataFrame | None:
    """The run's benchmark bars (None when none is chosen); a chosen benchmark without bars is a 412."""
    if not config.get("benchmark"):
        return None
    bench = (store or BarStore(settings.data_dir)).load(config["benchmark"], config["timeframe"])
    if bench is None or bench.empty:
        raise AppError(
            f"No benchmark bars for {config['benchmark']!r}",
            error_code="PRECONDITION_FAILED",
            http_status=412,
        )
    return bench


def build_engine(config: dict[str, Any], instruments: dict[str, Instrument], cost_model: CostModel, universe=None,
                 settlement_closes: dict[str, dict[date, float]] | None = None) -> BacktestEngine:
    """One engine per run, configured exactly as BT-01 specifies (shared by backtests and research runs)."""
    return BacktestEngine(
        instruments,
        cost_model=cost_model,
        starting_capital=float(Decimal(config["initial_capital"])),
        risk=build_risk_manager(config),
        order_ttl_bars=config["order_ttl_bars"],
        universe=universe,
        enforce_max_hold=config["enforce_max_hold"],
        max_hold_trading_days=config["max_hold_trading_days"],
        max_hold_calendar_days=config["max_hold_calendar_days"],
        reject_zero_volume_fills=config["reject_zero_volume_fills"],
        force_intraday_squareoff=config["force_intraday_squareoff"],
        calendar=NSECalendar(),
        allow_overnight=config["allow_overnight"],
        sizing=SizingConfig.from_dict(config.get("sizing")),
        fill_model=FillModel.from_dict(config.get("fill_model")),
        settlement_closes=settlement_closes,
        **_fno_engine_kwargs(config.get("fno") or {}),
        **_engine_margin_kwargs(config),
    )


def _fno_engine_kwargs(fno: dict[str, Any]) -> dict[str, Any]:
    if not fno:
        return {}
    return {
        "allow_short_options": bool(fno.get("allow_shorts", True)),
        "short_option_margin_pct": float(fno.get("short_option_margin_pct") or 0.15),
        **({"fno_margin": _fno_margin_rates(fno)} if fno.get("margin_rates") else {}),
        "expiry_exit_days": int(fno.get("expiry_exit_days") if fno.get("expiry_exit_days") is not None else 1),
        "index_expiry_exit_days": int(fno.get("index_expiry_exit_days") or 0),
        # None only for an fno block recorded before M19 (no resolved value): keep that run's % slippage
        "option_spread_ticks": None if fno.get("option_spread_ticks") is None else float(fno["option_spread_ticks"]),
    }


def _fno_margin_rates(fno: dict[str, Any]):
    from ..data.fno_margin_sample import FnoMarginRates

    return FnoMarginRates.from_fno(fno)


def _run_engine(log, params, config, settings, db, store, data, instruments, cost_model, strategy, input_warnings=(), settlement_closes=None,
                data_pins=None):
    log(f"Running engine over {len(data)} symbol(s)…", 30)
    engine = build_engine(config, instruments, cost_model, universe=build_universe(config, data, settings.data_dir),
                          settlement_closes=settlement_closes)
    benchmark = load_benchmark(config, settings, store)
    bench_kw = {"benchmark_symbol": config["benchmark"]} if benchmark is not None else {}
    result = engine.run(strategy, data, benchmark=benchmark, trade_start=config.get("trade_start"), **bench_kw)

    log("Persisting artifacts + hashes…", 85)
    run_id = str(params.get("run_id") or "").strip() or None
    manifest = save_backtest_run(
        strategy=config["strategy_id"],
        result=result,
        config=config,
        data=data,
        timeframe=config["timeframe"],
        data_dir=settings.data_dir,
        db=db,
        run_id=run_id,
        warnings=run_warnings(result, list(input_warnings)) + ([HOLDOUT_WARNING] if params.get("holdout_read") else []),
        settlement_closes=settlement_closes,
        data_pins=data_pins,
    )
    log("Backtest complete", 100)
    return {
        "run_id": manifest["run_id"],
        "config_hash": manifest["config_hash"],
        "code_git_hash": manifest["code_git_hash"],
        "data_version_hash": manifest["data_version_hash"],
        "metrics": manifest["metrics"],
        "trades": len(result.trades),
    }


# ---- artifact readers ------------------------------------------------------


def _summary_path(data_dir: Path, run_id: str) -> Path:
    from ..config import ensure_within

    base = data_dir / "backtests"
    try:
        return ensure_within(base / f"{run_id}-summary.json", base)
    except ValueError as exc:
        raise AppError("Invalid run id", error_code="INVALID_PARAMS", http_status=400) from exc


def _artifact(data_dir: Path, run_id: str, suffix: str) -> Path:
    from ..config import ensure_within

    base = data_dir / "backtests"
    try:
        return ensure_within(base / f"{run_id}{suffix}", base)
    except ValueError as exc:
        raise AppError("Invalid run id", error_code="INVALID_PARAMS", http_status=400) from exc


def load_manifest(data_dir: Path, run_id: str) -> dict[str, Any]:
    path = _summary_path(data_dir, run_id)
    if not path.exists():
        raise AppError(f"Unknown backtest run {run_id!r}", error_code="NOT_FOUND", http_status=404)
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise AppError(f"Unreadable manifest for {run_id!r}", error_code="INTERNAL_ERROR", http_status=500) from exc


def resolve_symbols_from_db(req: dict[str, Any], db, data_dir: Path) -> None:
    """Expand universe members when `symbols` is empty (PAR-1) and resolve segments from `instruments` (PAR-2)."""
    from .universes import load_point_in_time

    if not req["symbols"] and req.get("universe") and req["universe"].get("name"):
        base = load_point_in_time(data_dir, req["universe"]["name"])
        members = sorted(base.members_over(date.fromisoformat(req["from"]), date.fromisoformat(req["to"])))
        if len(members) > MAX_UNIVERSE_SYMBOLS:
            raise AppError(
                f"universe {req['universe']['name']!r} has {len(members)} members over {req['from']}..{req['to']}; at most "
                f"{MAX_UNIVERSE_SYMBOLS} per run — shorten the window or use `algod strategy-test`",
                error_code="INVALID_PARAMS", http_status=400, details={"field": "universe", "members": len(members)},
            )
        req["symbols"] = [{"symbol": s, "segment": "NSE_EQ", "instrument": "EQUITY", "security_id": ""} for s in members]

    if not req["symbols"]:
        return

    with db.connection() as conn:
        for item in req["symbols"]:
            # The requested segment wins when the master has it (RELIANCE stays NSE_EQ even though BSE_EQ:… sorts
            # first); otherwise NSE cash, then indices (NIFTY typed with the default NSE_EQ resolves to IDX_I).
            row = conn.execute(
                "SELECT segment, instrument_type, security_id FROM instruments WHERE symbol = ? ORDER BY "
                "CASE WHEN upper(segment) = ? THEN 0 WHEN upper(segment) = 'NSE_EQ' THEN 1 WHEN upper(segment) = 'IDX_I' THEN 2 "
                "ELSE 3 END, instrument_id LIMIT 1",
                (item["symbol"], str(item.get("segment") or "").upper()),
            ).fetchone()
            if row:
                item["segment"] = str(row["segment"] or item["segment"] or "NSE_EQ").upper()
                item["instrument"] = str(row["instrument_type"] or item["instrument"] or "EQUITY").upper()
                if not item.get("security_id"):
                    item["security_id"] = str(row["security_id"] or "")


def list_runs(
    db,
    *,
    strategy: str | None = None,
    status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 50,
    after: tuple[str, str] | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Keyset page of runs; `after` = (created_at, run_id) of the last row."""
    where, args = [], []
    if strategy:
        where.append("strategy = ?")
        args.append(strategy)
    if status:
        where.append("status = ?")
        args.append(status)
    if date_from:
        where.append("substr(created_at, 1, 10) >= ?")
        args.append(date_from)
    if date_to:
        where.append("substr(created_at, 1, 10) <= ?")
        args.append(date_to)
    if after is not None:
        where.append("(created_at < ? OR (created_at = ? AND run_id < ?))")
        args.extend([after[0], after[0], after[1]])
    sql = "SELECT * FROM backtest_runs"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY created_at DESC, run_id DESC LIMIT ?"
    args.append(limit + 1)
    with db.connection() as conn:
        rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
    has_more = len(rows) > limit
    out = []
    for r in rows[:limit]:
        metrics = {}
        try:
            metrics = json.loads(r.get("metrics_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            metrics = {}
        out.append(
            {
                "run_id": r["run_id"],
                "strategy": r["strategy"],
                "timeframe": r["timeframe"],
                "date_from": r["date_from"],
                "date_to": r["date_to"],
                "status": r["status"],
                "config_hash": r["config_hash"],
                "code_git_hash": r["code_git_hash"],
                "data_version_hash": r["data_version_hash"],
                "created_at": r["created_at"],
                "metrics": metrics,
            }
        )
    return out, has_more


def delete_run(db, data_dir: Path, run_id: str) -> None:
    manifest_path = _summary_path(data_dir, run_id)
    if not manifest_path.exists():
        raise AppError(f"Unknown backtest run {run_id!r}", error_code="NOT_FOUND", http_status=404)
    for path in (data_dir / "backtests").glob(f"{run_id}-*"):
        try:
            path.unlink()
        except OSError:
            logger.warning("could not delete artifact %s", path)
    with db.transaction() as conn:
        conn.execute("DELETE FROM backtest_runs WHERE run_id = ?", (run_id,))


def _segment_stats(rows: list[float]) -> dict[str, Any]:
    from decimal import Decimal

    wins = [r for r in rows if r > 0]
    losses = [r for r in rows if r < 0]
    gross_loss = -sum(losses)
    total = sum((Decimal(str(r)) for r in rows), Decimal(0))
    return {
        "trades": len(rows),
        "net_pnl": f"{total:.2f}",
        "win_rate": round(len(wins) / len(rows), 4) if rows else None,
        "avg_pnl": f"{(total / len(rows)):.2f}" if rows else None,
        "profit_factor": round(sum(wins) / gross_loss, 4) if gross_loss > 0 else None,
    }


def trade_breakdowns(trades: list[dict[str, Any]], oos_split_date: str | None = None) -> dict[str, Any]:
    """year / month / day-of-week net-PnL buckets (+ IS/OOS by exit date) from trade rows."""
    from collections import defaultdict

    by_year: dict[str, float] = defaultdict(float)
    by_month: dict[str, float] = defaultdict(float)
    by_dow: dict[str, float] = defaultdict(float)
    is_rows: list[float] = []
    oos_rows: list[float] = []
    dow_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    for t in trades:
        exit_ts = str(t.get("exit_ts") or "")
        net = float(t.get("net_pnl") or 0)
        if len(exit_ts) < 10:
            continue
        try:
            d = date.fromisoformat(exit_ts[:10])
        except ValueError:
            continue
        by_year[d.strftime("%Y")] += net
        by_month[d.strftime("%Y-%m")] += net
        by_dow[dow_names[d.weekday()]] += net
        if oos_split_date:
            (oos_rows if d >= date.fromisoformat(oos_split_date) else is_rows).append(net)

    def _r(d: dict[str, float]) -> dict[str, float]:
        return {k: round(v, 2) for k, v in sorted(d.items())}

    ios = (
        {
            "split_date": oos_split_date,
            "rule": "by exit date: OOS = exit on/after split_date",
            "in_sample": _segment_stats(is_rows),
            "out_of_sample": _segment_stats(oos_rows),
        }
        if oos_split_date
        else None
    )
    return {
        "by_year": _r(by_year),
        "by_month": _r(by_month),
        "by_day_of_week": _r(by_dow),
        "in_vs_out_of_sample": ios,
    }
