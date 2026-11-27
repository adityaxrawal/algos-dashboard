"""Async background job runner for backtests, compare, validation, and data ingestion."""

from __future__ import annotations

import json
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .backtest.compare import compare as compare_strategies
from .backtest.costs import CostModel
from .backtest.engine import BacktestEngine
from .backtest.validate import validation_report as validate_strategy
from .config import Settings
from .data.dhan_client import DhanClient
from .data.instruments import InstrumentMaster
from .data.store import BarStore
from .data.ws_feed import TELEMETRY_BUS
from .scenario import build_strategy, load_scenario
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

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "kind": self.kind,
            "status": self.status,
            "progress": self.progress,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "logs": self.logs[-100:],
            "result": self.result,
            "error": self.error,
        }


class JobRunner:
    """Thread-pool job executor with live status & TelemetryBus updates."""

    def __init__(self, max_workers: int = 2) -> None:
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="algod-job")
        self._jobs: dict[str, JobRecord] = {}

    def get(self, job_id: str) -> dict[str, Any] | None:
        rec = self._jobs.get(job_id)
        return rec.to_dict() if rec else None

    def list_jobs(self, limit: int = 30) -> list[dict[str, Any]]:
        items = sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)
        return [j.to_dict() for j in items[:limit]]

    def submit(self, kind: str, fn, *args, **kwargs) -> dict[str, Any]:
        job_id = uuid.uuid4().hex[:10]
        rec = JobRecord(job_id=job_id, kind=kind)
        if len(self._jobs) >= 100:
            finished = sorted(
                (j for j in self._jobs.values() if j.status in ("completed", "failed")),
                key=lambda j: j.created_at,
            )
            for old in finished[: len(self._jobs) - 99]:
                self._jobs.pop(old.job_id, None)
        self._jobs[job_id] = rec

        def _log(msg: str, progress: int | None = None) -> None:
            rec.logs.append(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")
            if progress is not None:
                rec.progress = progress
            TELEMETRY_BUS.emit("job", rec.to_dict(), worker=f"job:{kind}")

        def _run() -> None:
            rec.status = "running"
            _log(f"Started {kind}", 5)
            try:
                res = fn(_log, *args, **kwargs)
                rec.result = res
                rec.progress = 100
                rec.status = "completed"
                rec.finished_at = datetime.now().isoformat(timespec="seconds")
                _log(f"Completed {kind}", 100)
            except Exception as exc:
                logger.exception("Job %s (%s) failed", job_id, kind)
                rec.status = "failed"
                rec.error = str(exc)
                rec.finished_at = datetime.now().isoformat(timespec="seconds")
                _log(f"Failed: {exc}")

        self._pool.submit(_run)
        return rec.to_dict()

    # ---- job implementations ----------------------------------------------

    def run_backtest(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.submit("backtest", self._do_backtest, params)

    def run_compare(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.submit("compare", self._do_compare, params)

    def run_validate(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.submit("validate", self._do_validate, params)

    def run_data_fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.submit("data_fetch", self._do_data_fetch, params)

    def run_instruments_refresh(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.submit("instruments", self._do_instruments_refresh, params)

    @staticmethod
    def _do_backtest(log, params: dict[str, Any]) -> dict[str, Any]:
        settings = Settings.load()
        strategy_key = params["strategy"]
        if strategy_key not in STRATEGIES:
            raise ValueError(f"Unknown strategy {strategy_key}")
        cfg_dir = settings.data_dir.parent / "config" if (settings.data_dir.parent / "config").exists() else Path("config")
        scenario = load_scenario(cfg_dir / f"{strategy_key}.json")
        if params.get("params"):
            scenario.params = {**scenario.params, **params["params"]}
        symbols = params.get("symbols") or scenario.names()
        tf = params.get("timeframe") or ("daily" if scenario.timeframe == "daily" else f"{scenario.bar_interval_min}m")
        capital = float(params.get("capital") or scenario.capital)
        slippage_bps = float(params.get("slippage_bps") or scenario.slippage_bps)
        from_d = params.get("from_date") or None
        to_d = params.get("to_date") or None

        log(f"Loading {tf} bars for {symbols}", 20)
        store = BarStore(settings.data_dir)
        data = store.load_many(symbols, tf, from_d, to_d)
        if not data:
            raise ValueError(f"No {tf} bars found in BarStore for {symbols}")

        instruments = {s: scenario.instruments()[s] for s in data if s in scenario.instruments()}
        strat = build_strategy(scenario)
        bench_sym = params.get("benchmark") or scenario.params.get("benchmark") or "NIFTY"
        bench = data.get(bench_sym)
        if bench is None:
            bench = store.load(bench_sym, tf)
        if bench is None and tf != "daily":
            bench = store.load(bench_sym, "daily")
        if bench is not None and (from_d or to_d):
            bench = bench.loc[from_d:to_d]

        from .execution.risk import RiskLimits, RiskManager

        defaults = RiskLimits()
        min_margin = min((i.margin_pct for i in instruments.values()), default=1.0)
        default_notional = max(defaults.max_notional_per_trade, capital / max(min_margin, 1e-6))
        risk = RiskManager(
            RiskLimits(
                entry_start=scenario.entry_start,
                entry_end=scenario.entry_end,
                square_off=scenario.square_off,
                allow_overnight=scenario.allow_overnight,
                max_notional_per_trade=scenario.max_notional_per_trade or default_notional,
                max_loss_per_day_inr=scenario.max_loss_per_day_inr or defaults.max_loss_per_day_inr,
                max_positions=scenario.max_positions or max(defaults.max_positions, len(instruments)),
                max_order_qty=scenario.max_order_qty or defaults.max_order_qty,
            )
        )

        log("Running BacktestEngine...", 50)
        engine = BacktestEngine(
            instruments=instruments,
            cost_model=CostModel(slippage_pct=slippage_bps / 10_000),
            starting_capital=capital,
            risk=risk,
        )
        result = engine.run(strat, data, benchmark=bench, benchmark_symbol=str(bench_sym))
        summary = result.summary()

        run_name = params.get("name") or f"{strategy_key}-{date.today().isoformat()}"
        from .config import ensure_within, validate_safe_name

        validate_safe_name(run_name, "backtest name")
        backtests_dir = settings.data_dir / "backtests"
        out = ensure_within(backtests_dir / run_name, backtests_dir)
        out.parent.mkdir(parents=True, exist_ok=True)
        result.trades.to_csv(f"{out}-trades.csv", index=False)
        result.equity.to_frame().to_csv(f"{out}-equity.csv")
        Path(f"{out}-summary.json").write_text(json.dumps(summary, indent=2, default=str))
        log(f"Saved backtest artifacts as {run_name}", 95)
        return {"name": run_name, "summary": summary}

    @staticmethod
    def _do_compare(log, params: dict[str, Any]) -> dict[str, Any]:
        settings = Settings.load()
        tf = params.get("timeframe", "daily")
        capital = float(params.get("capital", 300_000.0))
        store = BarStore(settings.data_dir)
        symbols = params.get("symbols") or [s for s in store.symbols(tf) if not s.startswith("DEMO-")]
        if not symbols:
            raise ValueError(f"No symbols in BarStore for timeframe={tf}")
        data = store.load_many(symbols, tf)
        log(f"Comparing strategies on {len(data)} symbols ({tf})", 40)
        strat_keys = [k for k, v in STRATEGY_TIMEFRAME.items() if (v == "daily") == (tf == "daily")]
        from .cli import _default_instruments  # lazy reuse

        instruments = _default_instruments(list(data))
        factories = {k: (lambda d=data, key=k: _build_default(key, list(d))) for k in strat_keys}
        table = compare_strategies(factories, data, instruments, capital=capital)
        out = settings.data_dir / "backtests" / f"comparison-{date.today().isoformat()}.csv"
        out.parent.mkdir(parents=True, exist_ok=True)
        table.to_csv(out, index=False)
        log(f"Saved comparison to {out.name}", 95)
        return {"file": out.name, "rows": table.to_dict(orient="records")}

    @staticmethod
    def _do_validate(log, params: dict[str, Any]) -> dict[str, Any]:
        from .config import ensure_within, validate_safe_name

        settings = Settings.load()
        strategy_key = validate_safe_name(params["strategy"], "strategy")
        cfg_dir = settings.data_dir.parent / "config" if (settings.data_dir.parent / "config").exists() else Path("config")
        cfg_path = ensure_within(cfg_dir / f"{strategy_key}.json", cfg_dir)
        scenario = load_scenario(cfg_path)
        tf = "daily" if scenario.timeframe == "daily" else f"{scenario.bar_interval_min}m"
        store = BarStore(settings.data_dir)
        data = store.load_many(scenario.names(), tf)
        if not data:
            raise ValueError(f"No {tf} bars found for {strategy_key}")
        log(f"Running walk-forward & stress validation for {strategy_key}", 40)
        bench_sym = str(params.get("benchmark") or scenario.params.get("benchmark") or "NIFTY")
        bench = data.get(bench_sym)
        if bench is None:
            bench = store.load(bench_sym, tf)
        if bench is None and tf != "daily":
            bench = store.load(bench_sym, "daily")
        if bench is None or bench.empty:
            bench = next(iter(data.values()))

        all_dates = sorted({ts.date() for df in data.values() for ts in df.index})
        split_idx = max(1, int(len(all_dates) * 0.7))
        train_slice = (all_dates[0].isoformat(), all_dates[min(split_idx - 1, len(all_dates) - 1)].isoformat())
        test_slice = (all_dates[min(split_idx, len(all_dates) - 1)].isoformat(), all_dates[-1].isoformat())

        report = validate_strategy(
            strategy_factory=lambda: build_strategy(scenario),
            data=data,
            instruments=scenario.instruments(),
            benchmark=bench,
            train_slice=train_slice,
            test_slice=test_slice,
            capital=scenario.capital,
            benchmark_symbol=bench_sym,
        )
        out = settings.data_dir / "backtests" / f"validation-{strategy_key}-{date.today().isoformat()}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2, default=str))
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
        to_d = params.get("to_date") or date.today().isoformat()
        from_d = params.get("from_date") or (date.today() - timedelta(days=7 if kind == "intraday" else 365)).isoformat()

        log(f"Fetching {kind} bars for {symbol} ({segment}:{security_id})", 30)
        if kind == "intraday":
            frame = client.intraday_minute(security_id, segment, instrument, from_d, to_d, interval=interval)
            merged = store.append(symbol, frame, f"{interval}m")
            return {"symbol": symbol, "timeframe": f"{interval}m", "bars": len(merged)}
        frame = client.historical_daily(security_id, segment, instrument, from_d, to_d)
        store.save(symbol, frame, "daily")
        return {"symbol": symbol, "timeframe": "daily", "bars": len(frame)}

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


def _build_default(strategy_key: str, symbols: list[str]):
    from .cli import _build_strategy

    return _build_strategy(strategy_key, symbols)
