"""Async background job runner for backtests, compare, validation, and data ingestion."""

from __future__ import annotations

import calendar
import json
import logging
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .backtest.compare import compare as compare_strategies
from .backtest.costs import CostModel
from .backtest.engine import BacktestEngine
from .config import Settings
from .data.dhan_client import DhanAuthError, DhanClient
from .data.instruments import InstrumentMaster
from .data.store import BarStore
from .data.ws_feed import TELEMETRY_BUS
from .errors import atomic_write_text, classify_exception, report_critical_error
from .logging_setup import log_context
from .scenario import build_strategy, load_effective_scenario
from .strategies import STRATEGIES, STRATEGY_TIMEFRAME

logger = logging.getLogger(__name__)


@dataclass
class JobRecord:
    job_id: str
    kind: str
    status: str = "queued"  # queued | running | completed | failed
    progress: int = 0
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    finished_at: str | None = None
    logs: list[str] = field(default_factory=list)
    result: dict[str, Any] | None = None
    error: str | None = None
    error_code: str | None = None
    dedupe_key: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "kind": self.kind,
            "status": self.status,
            "progress": self.progress,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "logs": list(self.logs[-100:]),
            "result": self.result,
            "error": self.error,
            "error_code": self.error_code,
        }


_RANGE_PRESET_MONTHS: dict[str, int] = {
    "1m": 1,
    "3m": 3,
    "6m": 6,
    "1y": 12,
    "5y": 60,
    "10y": 120,
}


def _shift_months(anchor: date, months_back: int) -> date:
    """Subtract `months_back` calendar months with month-end / leap-day clamping."""
    total_months = anchor.year * 12 + (anchor.month - 1) - months_back
    target_year, target_month_zero = divmod(total_months, 12)
    target_month = target_month_zero + 1
    last_day = calendar.monthrange(target_year, target_month)[1]
    return date(target_year, target_month, min(anchor.day, last_day))


def _resolve_date_range(
    params: dict[str, Any],
    *,
    default_days: int | None = None,
    max_years: int | None = None,
) -> tuple[str | None, str | None, str | None]:
    """Resolve `(from_date, to_date, warning)` from `from_date`/`to_date`/`range` params."""
    raw_from = params.get("from_date")
    raw_to = params.get("to_date")
    raw_range = str(params.get("range") or "").strip().lower()

    to_d_obj: date | None = None
    if raw_to is not None and str(raw_to).strip():
        to_d_obj = date.fromisoformat(str(raw_to).strip()[:10])
    elif default_days is not None or raw_range:
        to_d_obj = date.today()

    from_d_obj: date | None = None
    if raw_from is not None and str(raw_from).strip():
        from_d_obj = date.fromisoformat(str(raw_from).strip()[:10])
    elif raw_range:
        if raw_range == "all":
            from_d_obj = None
        elif raw_range == "7d":
            anchor = to_d_obj or date.today()
            from_d_obj = anchor - timedelta(days=7)
        elif raw_range in _RANGE_PRESET_MONTHS:
            anchor = to_d_obj or date.today()
            from_d_obj = _shift_months(anchor, _RANGE_PRESET_MONTHS[raw_range])
        else:
            raise ValueError(f"Unsupported range preset '{raw_range}' (expected 7d, 1m, 3m, 6m, 1y, 5y, 10y, or all)")
    elif default_days is not None:
        anchor = to_d_obj or date.today()
        from_d_obj = anchor - timedelta(days=default_days)

    if from_d_obj and to_d_obj and from_d_obj > to_d_obj:
        raise ValueError(f"from_date ({from_d_obj.isoformat()}) must be <= to_date ({to_d_obj.isoformat()})")

    warning: str | None = None
    if max_years is not None and from_d_obj is not None:
        min_allowed = _shift_months(date.today(), max_years * 12)
        if from_d_obj < min_allowed:
            warning = (
                f"Requested from_date {from_d_obj.isoformat()} exceeds {max_years}Y intraday limit; "
                f"clamped to {min_allowed.isoformat()}."
            )
            from_d_obj = min_allowed
            if to_d_obj is not None and from_d_obj > to_d_obj:
                raise ValueError(
                    f"to_date ({to_d_obj.isoformat()}) is older than {max_years}Y intraday limit ({min_allowed.isoformat()})"
                )

    return (
        from_d_obj.isoformat() if from_d_obj else None,
        to_d_obj.isoformat() if to_d_obj else None,
        warning,
    )


def _atomic_write_df_csv(df, path: Path, *, index: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex[:6]}")
    try:
        df.to_csv(tmp, index=index)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


class JobRunner:
    """Thread-pool job executor with live status & TelemetryBus updates."""

    def __init__(self, max_workers: int = 2) -> None:
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="algod-job")
        self._jobs: dict[str, JobRecord] = {}
        self._lock = threading.Lock()

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._jobs.get(job_id)
            return rec.to_dict() if rec else None

    def list_jobs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            items = sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)
            return [j.to_dict() for j in items[:limit]]

    def submit(self, kind: str, fn, *args, dedupe_key: str | None = None, **kwargs) -> dict[str, Any]:
        with self._lock:
            if dedupe_key:
                for existing in self._jobs.values():
                    if existing.dedupe_key == dedupe_key and existing.status in ("queued", "running"):
                        return existing.to_dict()
            job_id = uuid.uuid4().hex[:10]
            rec = JobRecord(job_id=job_id, kind=kind, dedupe_key=dedupe_key)
            if len(self._jobs) >= 100:
                finished = sorted(
                    (j for j in self._jobs.values() if j.status in ("completed", "failed")),
                    key=lambda j: j.created_at,
                )
                for old in finished[: len(self._jobs) - 99]:
                    self._jobs.pop(old.job_id, None)
            self._jobs[job_id] = rec
            snapshot = rec.to_dict()

        def _log(msg: str, progress: int | None = None) -> None:
            with self._lock:
                rec.logs.append(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")
                if progress is not None:
                    rec.progress = progress
                payload = rec.to_dict()
            TELEMETRY_BUS.emit("job", payload, worker=f"job:{kind}")

        def _run() -> None:
            with log_context(correlation_id=job_id, worker=f"job:{kind}"):
                with self._lock:
                    rec.status = "running"
                _log(f"Started {kind}", 5)
                try:
                    res = fn(_log, *args, **kwargs)
                    with self._lock:
                        rec.result = res
                        rec.progress = 100
                        rec.status = "completed"
                        rec.finished_at = datetime.now().isoformat(timespec="seconds")
                    _log(f"Completed {kind}", 100)
                except Exception as exc:
                    app_err = classify_exception(exc)
                    logger.exception("Job %s (%s) failed [%s]", job_id, kind, app_err.error_code)
                    with self._lock:
                        rec.status = "failed"
                        rec.error = app_err.message
                        rec.error_code = app_err.error_code
                        rec.finished_at = datetime.now().isoformat(timespec="seconds")
                    _log(f"Failed [{app_err.error_code}]: {app_err.message}")
                    if isinstance(exc, DhanAuthError) or app_err.http_status >= 500:
                        try:
                            data_dir = Settings.load().data_dir
                        except Exception:  # noqa: BLE001
                            data_dir = None
                        report_critical_error(
                            source=f"job:{kind}:{job_id}",
                            exc=app_err,
                            data_dir=data_dir,
                            worker=f"job:{kind}",
                            dedupe_key=f"job-{kind}-{app_err.error_code}",
                        )

        self._pool.submit(_run)
        return snapshot

    # ---- job implementations ----------------------------------------------

    def run_backtest(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.submit("backtest", self._do_backtest, params)

    def run_compare(self, params: dict[str, Any]) -> dict[str, Any]:
        key = f"compare:{params.get('timeframe', 'daily')}:{params.get('from_date') or params.get('range') or ''}:{params.get('to_date') or ''}"
        return self.submit("compare", self._do_compare, params, dedupe_key=key)

    def run_validate(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.submit("validate", self._do_validate, params)

    def run_data_fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        key = (
            f"data_fetch:{params.get('kind', 'daily')}:{params.get('symbol', '')}:"
            f"{params.get('from_date') or params.get('range') or ''}:{params.get('to_date') or ''}"
        )
        return self.submit("data_fetch", self._do_data_fetch, params, dedupe_key=key)

    def run_strategy_fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        key = (
            f"strategy_fetch:{params.get('strategy', '')}:{params.get('timeframe', '')}:"
            f"{params.get('from_date') or params.get('range') or ''}:{params.get('to_date') or ''}"
        )
        return self.submit("strategy_fetch", self._do_strategy_fetch, params, dedupe_key=key)

    def run_demo_populate(self) -> dict[str, Any]:
        return self.submit("demo_populate", self._do_demo_populate, dedupe_key="demo_populate")

    def run_instruments_refresh(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.submit("instruments", self._do_instruments_refresh, params)

    @staticmethod
    def _do_backtest(log, params: dict[str, Any]) -> dict[str, Any]:
        settings = Settings.load()
        strategy_key = params["strategy"]
        if strategy_key not in STRATEGIES:
            raise ValueError(f"Unknown strategy {strategy_key}")
        cfg_dir = settings.data_dir.parent / "config" if (settings.data_dir.parent / "config").exists() else Path("config")
        master = InstrumentMaster(settings.data_dir / "instruments")
        use_demo = bool(params.get("use_demo", False))
        raw_symbols_param = params.get("symbols")
        if raw_symbols_param and use_demo:
            raw_symbols_param = [
                (s.removeprefix("DEMO-") if isinstance(s, str) else s)
                for s in raw_symbols_param
            ]
        scenario = load_effective_scenario(
            cfg_dir,
            strategy_key,
            mode=params.get("mode"),
            symbols_override=raw_symbols_param,
            master=master,
        )
        if params.get("params"):
            scenario.params = {**scenario.params, **params["params"]}
        if params.get("max_loss_per_day_inr") is not None and str(params["max_loss_per_day_inr"]).strip() != "":
            scenario.max_loss_per_day_inr = float(params["max_loss_per_day_inr"])
        symbols = (
            [f"DEMO-{s}" if not s.startswith("DEMO-") else s for s in scenario.names()]
            if use_demo
            else scenario.names()
        )
        tf = params.get("timeframe") or ("daily" if scenario.timeframe == "daily" else f"{scenario.bar_interval_min}m")
        capital = float(params.get("capital") or scenario.capital)
        slippage_bps = float(params.get("slippage_bps") or scenario.slippage_bps)
        from_d, to_d, range_warn = _resolve_date_range(params)
        if range_warn:
            log(range_warn, 15)

        log(f"Loading {tf} bars for {symbols}", 20)
        store = BarStore(settings.data_dir)
        data = store.load_many(symbols, tf, from_d, to_d)
        if not data:
            raise ValueError(
                f"No {tf} bars found in BarStore for {symbols}. "
                "Fetch bars in F4/F6 or click LOAD DEMO BARS for offline testing."
            )

        base_instruments = scenario.instruments()
        instruments = {}
        for s in data:
            base_key = s.removeprefix("DEMO-")
            if s in base_instruments:
                instruments[s] = base_instruments[s]
            elif base_key in base_instruments:
                instruments[s] = base_instruments[base_key]
        bench_sym = params.get("benchmark") or scenario.params.get("benchmark") or "NIFTY"
        if use_demo and not str(bench_sym).startswith("DEMO-"):
            bench_sym = f"DEMO-{bench_sym}"
        bench = data.get(bench_sym)
        if bench is None:
            bench = store.load(bench_sym, tf)
        if bench is None and tf != "daily":
            bench = store.load(bench_sym, "daily")
        if bench is not None and (from_d or to_d):
            bench = bench.loc[from_d:to_d]

        if strategy_key == "s1-orb":
            # ORB runs through the flag-pinning ORB runner (orb/backtest.py):
            # trailing-exit strategy logic + own analytics/CAGR, shared fills/costs.
            from .orb.backtest import ORBRunConfig, run_backtest
            from .orb.data import expected_roll_dates
            from .orb.strategy import build_orb_config

            orb_params = dict(scenario.params)
            if orb_params.get("slippage_bps") is not None and "fill_slippage_bps" not in orb_params:
                orb_params["fill_slippage_bps"] = orb_params["slippage_bps"]
            orb_cfg = build_orb_config(orb_params, scenario.event_days)
            vehicle = (
                "option"
                if any(inst.instrument_type.upper().startswith("OPT") for inst in instruments.values())
                else "future"
            )
            orb_syms = [s for s in symbols if s in data]
            roll_dates = {
                s: expected_roll_dates(str(s).removeprefix("DEMO-"),
                                       sorted({ts.date() for ts in data[s].index}))
                for s in orb_syms
            }
            run = run_backtest(
                ORBRunConfig(
                    symbols=orb_syms,
                    vehicle=vehicle,
                    capital=capital,
                    orb=orb_cfg,
                    max_loss_per_day_inr=float(scenario.max_loss_per_day_inr or 0.0),
                    max_loss_per_week_inr=float(scenario.max_loss_per_week_inr or 0.0),
                    max_loss_per_trade_inr=float(scenario.max_loss_per_trade_inr or 0.0),
                    max_positions=int(scenario.max_positions or 3),
                    risk_entry_start=scenario.entry_start,
                    risk_entry_end=scenario.entry_end,
                    roll_dates=roll_dates,
                    benchmark_symbol=str(bench_sym) if bench is not None and not bench.empty else None,
                ),
                data,
                instruments,
            )
            result = run.result
            summary = run.report
            summary["data_reports"] = run.data_reports
            risk_snapshot = {
                "max_loss_per_day_inr": float(scenario.max_loss_per_day_inr or round(0.03 * capital, 2)),
                "max_loss_per_week_inr": float(scenario.max_loss_per_week_inr or round(0.10 * capital, 2)),
                "max_loss_per_trade_inr": float(
                    scenario.max_loss_per_trade_inr or round(orb_cfg.risk_per_trade_pct * capital, 2)
                ),
                "max_positions": max(int(scenario.max_positions or 3), len(orb_syms)),
            }
        else:
            strat = build_strategy(scenario)
            risk = _risk_from_scenario(scenario, instruments, capital, ban_loader=_ban_loader(settings))

            log("Running BacktestEngine...", 50)
            engine = BacktestEngine(
                instruments=instruments,
                cost_model=CostModel(slippage_pct=slippage_bps / 10_000),
                starting_capital=capital,
                risk=risk,
                allow_overnight=bool(scenario.allow_overnight or scenario.params.get("hold_to_target")),
                # parity with the CLI path: swing (daily) trades get the max-hold cap,
                # intraday trades get the MIS square-off backstop
                enforce_max_hold=(tf == "daily"),
                force_intraday_squareoff=True,
            )
            result = engine.run(strat, data, benchmark=bench, benchmark_symbol=str(bench_sym))
            summary = result.summary()
            risk_snapshot = {
                "max_loss_per_day_inr": risk.limits.max_loss_per_day_inr,
                "max_loss_per_week_inr": risk.limits.max_loss_per_week_inr,
                "max_loss_per_trade_inr": risk.limits.max_loss_per_trade_inr,
                "max_positions": risk.limits.max_positions,
            }

        run_name = params.get("name") or f"{strategy_key}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        from .backtest.repro import (
            compute_config_hash,
            compute_data_version_hash,
            get_code_git_hash,
            write_backtest_diagnostic_artifacts,
        )
        from .config import ensure_within, validate_safe_name
        from .db import Database, StateRepository

        validate_safe_name(run_name, "backtest name")
        backtests_dir = settings.data_dir / "backtests"
        if not params.get("name") and (backtests_dir / f"{run_name}-summary.json").exists():
            run_name = f"{run_name}-{uuid.uuid4().hex[:4]}"
        out = ensure_within(backtests_dir / run_name, backtests_dir)
        out.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_df_csv(result.trades, Path(f"{out}-trades.csv"), index=False)
        _atomic_write_df_csv(result.equity.to_frame(name="equity"), Path(f"{out}-equity.csv"), index=True)
        atomic_write_text(Path(f"{out}-summary.json"), json.dumps(summary, indent=2, default=str))

        diagnostics = write_backtest_diagnostic_artifacts(
            backtests_dir,
            run_name,
            result,
            params=scenario.params,
            symbols=symbols,
            risk_limits=risk_snapshot,
        )
        cfg_payload = {
            "strategy": strategy_key,
            "symbols": symbols,
            "timeframe": tf,
            "capital": capital,
            "slippage_bps": slippage_bps,
            "params": scenario.params,
            "risk_limits": risk_snapshot,
        }
        all_starts = [df.index[0] for df in data.values() if not df.empty]
        all_ends = [df.index[-1] for df in data.values() if not df.empty]
        db = Database(settings.data_dir / "algo.db")
        StateRepository(db).record_backtest_run(
            run_id=run_name,
            strategy=strategy_key,
            config_id=None,
            config_hash=compute_config_hash(cfg_payload),
            code_git_hash=get_code_git_hash(settings.data_dir.parent if (settings.data_dir.parent / ".git").exists() else None),
            data_version_hash=compute_data_version_hash(data),
            is_synthetic=use_demo or any(s.startswith("DEMO-") for s in symbols),
            date_from=str(min(all_starts).date()) if all_starts else "",
            date_to=str(max(all_ends).date()) if all_ends else "",
            timeframe=tf,
            status="completed",
            metrics=summary,
        )
        log(f"Saved backtest artifacts as {run_name}", 95)
        return {"name": run_name, "summary": summary, "diagnostics": diagnostics}

    @staticmethod
    def _do_compare(log, params: dict[str, Any]) -> dict[str, Any]:
        settings = Settings.load()
        tf = params.get("timeframe", "daily")
        capital = float(params.get("capital") or 1_000_000.0)
        slippage_bps = float(params.get("slippage_bps") or 5.0)
        from_d, to_d, range_warn = _resolve_date_range(params)
        if range_warn:
            log(range_warn, 15)
        store = BarStore(settings.data_dir)
        symbols = params.get("symbols") or [s for s in store.symbols(tf) if not s.startswith("DEMO-")]
        if not symbols:
            raise ValueError(f"No symbols in BarStore for timeframe={tf}")
        data = store.load_many(symbols, tf, from_d, to_d)
        if not data:
            raise ValueError(f"No {tf} bars found in BarStore for {symbols}")
        log(f"Comparing strategies on {len(data)} symbols ({tf})", 40)
        strat_keys = [k for k, v in STRATEGY_TIMEFRAME.items() if (v == "daily") == (tf == "daily")]
        from .cli import _backtest_risk_factory, _default_instruments  # lazy reuse

        instruments = _default_instruments(list(data))
        factories = {k: (lambda d=data, key=k: _build_default(key, list(d))) for k in strat_keys}
        table = compare_strategies(
            factories,
            data,
            instruments,
            cost_model=CostModel(slippage_pct=slippage_bps / 10_000),
            capital=capital,
            risk_factory=_backtest_risk_factory(
                instruments, allow_overnight=(tf == "daily"), ban_loader=_ban_loader(settings)
            ),
        )
        out = settings.data_dir / "backtests" / f"comparison-{date.today().isoformat()}.csv"
        _atomic_write_df_csv(table, out, index=False)
        log(f"Saved comparison to {out.name}", 95)
        return {"file": out.name, "rows": table.to_dict(orient="records")}

    @staticmethod
    def _do_validate(log, params: dict[str, Any]) -> dict[str, Any]:
        from .config import validate_safe_name

        settings = Settings.load()
        strategy_key = validate_safe_name(params["strategy"], "strategy")
        cfg_dir = settings.data_dir.parent / "config" if (settings.data_dir.parent / "config").exists() else Path("config")
        scenario = load_effective_scenario(
            cfg_dir,
            strategy_key,
            mode=params.get("mode"),
            symbols_override=params.get("symbols"),
            master=InstrumentMaster(settings.data_dir / "instruments"),
        )
        tf = params.get("timeframe") or ("daily" if scenario.timeframe == "daily" else f"{scenario.bar_interval_min}m")
        capital = float(params.get("capital") or scenario.capital)
        slippage_bps = float(params.get("slippage_bps") or scenario.slippage_bps)
        from_d, to_d, range_warn = _resolve_date_range(params)
        if range_warn:
            log(range_warn, 15)

        store = BarStore(settings.data_dir)
        data = store.load_many(scenario.names(), tf, from_d, to_d)
        if not data:
            raise ValueError(f"No {tf} bars found for {strategy_key}")
        log(f"Running walk-forward & stress validation for {strategy_key}", 40)
        bench_sym = str(params.get("benchmark") or scenario.params.get("benchmark") or "NIFTY")
        bench = data.get(bench_sym)
        if bench is None:
            bench = store.load(bench_sym, tf)
        if bench is None and tf != "daily":
            bench = store.load(bench_sym, "daily")
        if bench is not None and (from_d or to_d):
            bench = bench.loc[from_d:to_d]
        if bench is None or bench.empty:
            bench = next(iter(data.values()))

        all_dates = sorted({ts.date() for df in data.values() for ts in df.index})
        split_idx = max(1, int(len(all_dates) * 0.7))
        train_slice = (all_dates[0].isoformat(), all_dates[min(split_idx - 1, len(all_dates) - 1)].isoformat())
        test_slice = (all_dates[min(split_idx, len(all_dates) - 1)].isoformat(), all_dates[-1].isoformat())

        instruments = {s: scenario.instruments()[s] for s in data if s in scenario.instruments()}
        loader = _ban_loader(settings)
        # full report: regimes + walk-forward + cost stress + baselines + deployment
        # gate, so the acceptance criteria are evaluated on every validation run.
        from .backtest.validate import full_validation_report

        is_synthetic = any(str(s).startswith("DEMO-") for s in scenario.names())
        report = full_validation_report(
            strategy_factory=lambda: build_strategy(scenario),
            data=data,
            instruments=instruments,
            benchmark=bench,
            train_slice=train_slice,
            test_slice=test_slice,
            cost_model=CostModel(slippage_pct=slippage_bps / 10_000),
            capital=capital,
            risk_factory=lambda: _risk_from_scenario(scenario, instruments, capital, ban_loader=loader),
            benchmark_symbol=bench_sym,
            is_synthetic=is_synthetic,
        )
        out = settings.data_dir / "backtests" / f"validation-{strategy_key}-{date.today().isoformat()}.json"
        atomic_write_text(out, json.dumps(report, indent=2, default=str))
        log(f"Saved validation report {out.name}", 95)
        return {"name": out.stem, "report": report}

    @staticmethod
    def _do_data_fetch(log, params: dict[str, Any]) -> dict[str, Any]:
        settings = Settings.load()
        if not settings.has_dhan_credentials:
            raise ValueError("Dhan credentials not configured in .env")
        client = DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)
        store = BarStore(settings.data_dir)
        kind = params.get("kind", "daily")  # daily | intraday
        symbol = params["symbol"]
        security_id = str(params["security_id"])
        segment = params.get("segment", "NSE_EQ")
        instrument = params.get("instrument", "EQUITY")
        interval = int(params.get("interval", 5))
        from_d, to_d, range_warn = _resolve_date_range(
            params,
            default_days=7 if kind == "intraday" else 365,
            max_years=5 if kind == "intraday" else None,
        )
        if range_warn:
            log(range_warn, 15)
        assert from_d is not None and to_d is not None

        log(f"Fetching {kind} bars for {symbol} ({segment}:{security_id}) {from_d}..{to_d}", 30)
        if kind == "intraday":
            frame = client.intraday_minute(security_id, segment, instrument, from_d, to_d, interval=interval)
            if frame.empty:
                log(f"Dhan returned 0 {interval}m bars for {symbol} ({from_d}..{to_d})", 90)
                return {"symbol": symbol, "timeframe": f"{interval}m", "bars": 0, "from_date": from_d, "to_date": to_d}
            merged = store.append(symbol, frame, f"{interval}m")
            return {"symbol": symbol, "timeframe": f"{interval}m", "bars": len(merged), "from_date": from_d, "to_date": to_d}
        frame = client.historical_daily(security_id, segment, instrument, from_d, to_d)
        if frame.empty:
            log(f"Dhan returned 0 daily bars for {symbol} ({from_d}..{to_d})", 90)
            return {"symbol": symbol, "timeframe": "daily", "bars": 0, "from_date": from_d, "to_date": to_d}
        merged = store.append(symbol, frame, "daily")
        return {"symbol": symbol, "timeframe": "daily", "bars": len(merged), "from_date": from_d, "to_date": to_d}

    @staticmethod
    def _do_strategy_fetch(log, params: dict[str, Any]) -> dict[str, Any]:
        from .config import validate_safe_name

        settings = Settings.load()
        if not settings.has_dhan_credentials:
            raise ValueError("Dhan credentials not configured in .env")
        strategy_key = validate_safe_name(params["strategy"], "strategy")
        cfg_dir = settings.data_dir.parent / "config" if (settings.data_dir.parent / "config").exists() else Path("config")
        master = InstrumentMaster(settings.data_dir / "instruments")
        scenario = load_effective_scenario(
            cfg_dir,
            strategy_key,
            mode=params.get("mode"),
            symbols_override=params.get("symbols"),
            master=master,
        )
        tf = params.get("timeframe") or ("daily" if scenario.timeframe == "daily" else f"{scenario.bar_interval_min}m")
        is_daily = tf == "daily"
        interval = 1 if tf == "1m" else 5
        from_d, to_d, range_warn = _resolve_date_range(
            params,
            default_days=365 if is_daily else 7,
            max_years=None if is_daily else 5,
        )
        if range_warn:
            log(range_warn, 10)
        assert from_d is not None and to_d is not None

        client = DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)
        store = BarStore(settings.data_dir)

        from .data.instruments import INDEX_SEEDS

        specs = list(scenario.symbols)
        bench_sym = str(scenario.params.get("benchmark") or "NIFTY")
        if all(s.symbol != bench_sym for s in specs):
            from .scenario import SymbolSpec

            specs.append(SymbolSpec(symbol=bench_sym, segment="IDX_I", instrument="INDEX", security_id="13"))

        strat_obj = build_strategy(scenario)
        need_daily_too = (not is_daily) and bool(getattr(strat_obj, "needs_daily_history", False))

        fetched: dict[str, int] = {}
        total = max(1, len(specs))
        for idx_s, spec in enumerate(specs):
            sec_id = str(spec.security_id or "")
            seg = spec.segment
            inst_type = spec.instrument
            if not sec_id or (seg == "IDX_I" and inst_type != "INDEX"):
                target_seg = "NSE_FNO" if seg == "IDX_I" else seg
                try:
                    found = master.find(spec.symbol, target_seg, instrument_type=inst_type)
                except FileNotFoundError:
                    log(f"Refreshing {target_seg} instrument master...", int(10 + 70 * idx_s / total))
                    try:
                        master.refresh(target_seg, settings.dhan_access_token, settings.dhan_client_id)
                        found = master.find(spec.symbol, target_seg, instrument_type=inst_type)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("InstrumentMaster refresh failed for %s: %s", target_seg, exc)
                        found = None
                if found is not None:
                    sec_id = str(found.security_id)
                    seg = found.segment.value
                    inst_type = found.instrument_type
                elif spec.symbol.upper() in INDEX_SEEDS:
                    seed = INDEX_SEEDS[spec.symbol.upper()]
                    sec_id = seed.security_id
                    seg = seed.segment.value
                    inst_type = seed.instrument_type
            if not sec_id:
                log(f"Skipping {spec.symbol}: missing securityId", int(15 + 75 * idx_s / total))
                continue
            log(f"Fetching {tf} bars for {spec.symbol} ({seg}:{sec_id})", int(15 + 75 * idx_s / total))
            if is_daily:
                frame = client.historical_daily(sec_id, seg, inst_type, from_d, to_d)
                if frame.empty:
                    log(f"Dhan returned 0 daily bars for {spec.symbol} ({from_d}..{to_d})", int(20 + 70 * idx_s / total))
                    continue
                merged = store.append(spec.symbol, frame, "daily")
                fetched[spec.symbol] = len(merged)
            else:
                frame = client.intraday_minute(sec_id, seg, inst_type, from_d, to_d, interval=interval)
                if frame.empty and spec.symbol.upper() in INDEX_SEEDS and seg != "IDX_I":
                    seed = INDEX_SEEDS[spec.symbol.upper()]
                    frame = client.intraday_minute(
                        seed.security_id, seed.segment.value, seed.instrument_type, from_d, to_d, interval=interval
                    )
                if frame.empty:
                    log(f"Dhan returned 0 {tf} bars for {spec.symbol} ({from_d}..{to_d})", int(20 + 70 * idx_s / total))
                    continue
                merged = store.append(spec.symbol, frame, tf)
                fetched[spec.symbol] = len(merged)
                if need_daily_too:
                    daily_from = (date.today() - timedelta(days=120)).isoformat()
                    d_frame = client.historical_daily(sec_id, seg, inst_type, daily_from, to_d)
                    if not d_frame.empty:
                        store.append(spec.symbol, d_frame, "daily")

        if not fetched:
            raise ValueError(
                f"Dhan returned 0 {tf} bars for {strategy_key} ({from_d}..{to_d}). "
                "Check date range / Dhan credentials or use LOAD DEMO BARS for offline testing."
            )
        log(f"Fetched {tf} bars for {len(fetched)} symbols", 95)
        return {"strategy": strategy_key, "timeframe": tf, "fetched": fetched}

    @staticmethod
    def _do_demo_populate(log) -> dict[str, Any]:
        from .demo import populate

        settings = Settings.load()
        log("Generating synthetic DEMO-* daily & 5m bars...", 30)
        summary = populate(settings.data_dir)
        log("Populated synthetic DEMO-* bars in BarStore", 95)
        return {"populated": summary}

    @staticmethod
    def _do_instruments_refresh(log, params: dict[str, Any]) -> dict[str, Any]:
        settings = Settings.load()
        if not settings.has_dhan_credentials:
            raise ValueError("Dhan credentials not configured in .env")
        segment = params.get("segment", "NSE_EQ")
        log(f"Downloading instrument master for {segment}", 40)
        master = InstrumentMaster(settings.data_dir / "instruments")
        frame = master.refresh(segment, settings.dhan_access_token, settings.dhan_client_id)
        log(f"Cached {len(frame)} rows for {segment}", 95)
        return {"segment": segment, "rows": len(frame)}


def _risk_from_scenario(scenario, instruments: dict, capital: float, ban_loader=None):
    from .execution.risk import RiskLimits, RiskManager

    defaults = RiskLimits()
    daily_cap = round(0.03 * capital, 2) if capital > 0 else defaults.max_loss_per_day_inr
    weekly_cap = round(0.10 * capital, 2) if capital > 0 else defaults.max_loss_per_week_inr
    risk_pct = float(scenario.params.get("risk_per_trade_pct") or 0.0)
    if scenario.max_loss_per_trade_inr is not None:
        trade_cap = scenario.max_loss_per_trade_inr
    elif risk_pct > 0 and capital > 0:
        # per-trade cap tracks the strategy's own risk budget instead of a hardcoded 3%
        trade_cap = round(risk_pct * capital, 2)
    else:
        trade_cap = round(0.03 * capital, 2) if capital > 0 else defaults.max_loss_per_trade_inr
    allow_overnight = bool(scenario.allow_overnight or scenario.params.get("hold_to_target"))
    return RiskManager(
        RiskLimits(
            entry_start=scenario.entry_start,
            entry_end=scenario.entry_end,
            square_off=scenario.square_off,
            allow_overnight=allow_overnight,
            max_loss_per_day_inr=scenario.max_loss_per_day_inr or daily_cap,
            max_loss_per_week_inr=scenario.max_loss_per_week_inr or weekly_cap,
            max_loss_per_trade_inr=trade_cap,
            max_positions=scenario.max_positions or max(defaults.max_positions, len(instruments)),
        ),
        ban_loader=ban_loader,
    )


def _ban_loader(settings):
    """Per-date NSE F&O ban lookup backed by the cached `fo_secban_*.csv` files."""
    from .data.ban_list import FnOBanList

    return FnOBanList(settings.data_dir / "ban_list").load_for_date


def _build_default(strategy_key: str, symbols: list[str]):
    from .cli import _build_strategy

    return _build_strategy(strategy_key, symbols)
