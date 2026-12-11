"""Backtest service (API_SPEC BT-*): queue, run, artifacts, read/delete.

Runs reuse the generic `BacktestEngine` + `repro.save_backtest_run` (which
stores the full input config, config/code/data hashes and writes the
trades/equity/summary artifacts). The strategy comes from the registry —
the platform ships none, so a request for an unregistered id fails with
`PRECONDITION_FAILED` until plugins land (M6).
"""

from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..backtest.costs import CostModel
from ..backtest.engine import BacktestEngine
from ..backtest.fillmodel import FillModel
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

from .backtest_request import (  # noqa: F401  (re-exported: callers import these from services.backtest)
    _FNO_KEYS,
    INDEX_UNDERLYINGS,
    MAX_RANGE_DAYS,
    MAX_SYMBOLS,
    MAX_UNIVERSE_SYMBOLS,
    RISK_FIELDS,
    _fno_bad,
    _normalise_margin_rates,
    _parse_date,
    normalise_fno,
    normalise_universe,
    resolve_fno,
    validate_request,
)
from .backtest_runs import (  # noqa: F401  (re-exported: callers import these from services.backtest)
    _artifact,
    _segment_stats,
    _summary_path,
    delete_run,
    list_runs,
    load_manifest,
    resolve_symbols_from_db,
    trade_breakdowns,
)

logger = logging.getLogger(__name__)

TIMEFRAMES = ("1m", "5m", "15m", "25m", "60m", "daily")


def _now_utc():
    from ..clock import RealClock

    return RealClock().now_utc()


def _now() -> str:

    return utc_iso()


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

    from .margins import surveillance_snapshots

    db_path = Path(data_dir) / "algo.db"
    if not config.get("to") or not db_path.exists():
        return []
    return surveillance_snapshots(Database(db_path), until=date.fromisoformat(str(config["to"])[:10]))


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
    data, pins, reread = load_run_data_pinned(config, settings, db) if config["symbols"] else ({}, {}, [])
    inputs = RunInputs(data, _instruments_for(config) if config["symbols"] else {}, [], {}, pins)
    if reread:
        inputs.warnings.append(f"re-read {len(reread)} symbol(s) rewritten while loading ({', '.join(reread[:5])}) - the run used the new bars")
    lev_warning = resolve_intraday_margin(config, db)
    if lev_warning:
        inputs.warnings.append(lev_warning)
    fno = config.get("fno") or {}
    if fno:
        _load_fno_inputs(inputs, fno, date.fromisoformat(config["from"]), date.fromisoformat(config["to"]), settings, db)
    if not inputs.data:
        raise AppError("No bars to run on", error_code="PRECONDITION_FAILED", http_status=412)
    inputs.warnings = list(dict.fromkeys(inputs.warnings))
    return inputs


def _load_fno_inputs(inputs: RunInputs, fno: dict[str, Any], start: date, end: date, settings: Settings, db: Database) -> None:
    """Add every underlying's F&O contracts (bars, instruments, data warnings) and the index settlement closes."""
    from ..data.fno_data import FnoDataService
    from ..data.fno_margin_sample import FnoMarginRates, margin_rates_warning
    from ..data.fno_reference import FnoReference

    rates = FnoMarginRates.from_fno(fno)
    rate_warning = margin_rates_warning(fno)
    if rate_warning:
        inputs.warnings.append(rate_warning)
    svc = FnoDataService(make_dhan_client(settings), settings.data_dir, FnoReference(db), futures_margin=fno["futures_margin_pct"])
    for u in fno["underlyings"]:
        svc.futures_margin = rates.future(u["symbol"], "MARGIN")  # sizing sees the NRML rate; fills use the product's
        for fd in _fno_parts(svc, fno, u, start, end, settings, db):
            _add_fno_part(inputs, svc, u["symbol"], fd, start, end)
    index_uls = [u["symbol"] for u in fno["underlyings"] if u["kind"] == "index"]
    if index_uls:
        inputs.settlement_closes = _index_settlement(inputs.warnings, index_uls, start, end, settings, db)


def _fno_parts(svc, fno: dict[str, Any], u: dict[str, str], start: date, end: date, settings: Settings, db: Database) -> list:
    """One underlying's fetched contract sets: its options and/or its futures (Dhan near-month or NSE bhavcopy)."""
    idx = u["kind"] == "index"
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
    return parts


def _add_fno_part(inputs: RunInputs, svc, symbol: str, fd, start: date, end: date) -> None:
    """Merge one fetched contract set into the run inputs; a set with no bars at all is a 412."""
    if not fd.frames:
        first = next(iter(fd.missing.values()), ["no data returned"])
        raise AppError(f"No F&O data for {symbol} {start}..{end}: {first[0]} (check the expiry rules and your Dhan Data API access)",
                       error_code="PRECONDITION_FAILED", http_status=412)
    inputs.data.update(fd.frames)
    inputs.instruments.update(svc.instruments(fd))
    inputs.warnings.extend(svc.instruments_warnings(fd))
    if fd.missing:
        days = sorted(fd.missing)
        inputs.warnings.append(f"{symbol}: Dhan had no data for {len(days)} day(s) or offset(s), e.g. {days[0]} ({fd.missing[days[0]][0]}) - those bars are absent, not estimated")


def _index_settlement(warnings: list[str], index_uls: list[str], start: date, end: date, settings: Settings,
                      db: Database) -> dict[str, dict[date, float]]:
    """NSE official closes per index underlying (the settlement price); warns for an index with none on file."""
    from ..data.index_settlement import official_closes
    from ..data.nse_archives import NSEArchive

    settlement = official_closes(NSEArchive(settings.data_dir, db), index_uls, start, end)
    for u in index_uls:
        if not settlement.get(u.upper()):
            warnings.append(f"{u}: no NSE official closing values on file for {start}..{end} - index F&O held to expiry "
                            "settles on Dhan's spot instead (run `make data-nse` to fetch the index_close archive)")
    return settlement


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
        return _run_engine(log, params, _PreparedRun(config, inputs, strategy, cost_model, settings, db, store))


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


@dataclass
class _PreparedRun:
    """Everything a validated backtest needs to run: its config, loaded inputs, strategy, cost model and storage."""

    config: dict[str, Any]
    inputs: RunInputs
    strategy: Any
    cost_model: CostModel
    settings: Settings
    db: Database
    store: BarStore


def _run_engine(log, params: dict[str, Any], run: _PreparedRun) -> dict[str, Any]:
    config, settings, inputs = run.config, run.settings, run.inputs
    data, settlement_closes = inputs.data, inputs.settlement_closes
    log(f"Running engine over {len(data)} symbol(s)…", 30)
    engine = build_engine(config, inputs.instruments, run.cost_model, universe=build_universe(config, data, settings.data_dir),
                          settlement_closes=settlement_closes)
    benchmark = load_benchmark(config, settings, run.store)
    bench_kw = {"benchmark_symbol": config["benchmark"]} if benchmark is not None else {}
    result = engine.run(run.strategy, data, benchmark=benchmark, trade_start=config.get("trade_start"), **bench_kw)

    log("Persisting artifacts + hashes…", 85)
    run_id = str(params.get("run_id") or "").strip() or None
    manifest = save_backtest_run(
        strategy=config["strategy_id"],
        result=result,
        config=config,
        data=data,
        timeframe=config["timeframe"],
        data_dir=settings.data_dir,
        db=run.db,
        run_id=run_id,
        warnings=run_warnings(result, list(inputs.warnings)) + ([HOLDOUT_WARNING] if params.get("holdout_read") else []),
        settlement_closes=settlement_closes,
        data_pins=inputs.pins,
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
