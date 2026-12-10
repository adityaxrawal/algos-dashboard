"""The §6.2 gate, run from a prereg's gate-spec (M27.6). One function shared by the CLI (`algod strategy-test`) and,
later, the API and batch runs: build the run config from the spec (an equity universe, or an `fno` block plus the index
whose bars drive the signal), take capital and drawdown limits from Settings, run `research/strategy_gate.run_gate`,
and record every grid point in the ledger plus a report. Generic: no strategy is named here.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import nullcontext
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..config import Settings
from ..data.layout import DataLayout
from ..db import Database
from ..errors import AppError
from ..research.gate_spec import GateSpec
from . import app_settings

DD_SHARE_OF_STOP = 2.0 / 3.0  # requirements §6.2: max drawdown <= 2/3 of the sleeve's stop
RAM_SHARE = 0.5      # every copy of the bars together stays within half the machine's RAM
COPY_HEADROOM = 1.5  # a copy's budget over its measured size: the load's transient copies and the engine's working set


def workers_for_memory(requested: int, copy_bytes: int, ram_bytes: int, *, share: float = RAM_SHARE,
                       headroom: float = COPY_HEADROOM) -> int:
    """Pool workers that fit: each worker loads its own copy of the bars and the parent keeps one, so `w` workers hold
    `w + 1` copies. 1 = run in the parent, no pool (a pool of one worker only adds a second copy). The L09 gate (~644
    stocks of 5-min bars) froze a 24 GB Mac with the parent and 6 workers each holding a copy."""
    copies = int(share * ram_bytes // max(1, int(copy_bytes * headroom)))
    workers = min(requested, copies - 1)
    return workers if workers >= 2 else 1


def total_ram_bytes() -> int:
    try:
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
    except (ValueError, OSError, AttributeError):
        out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, check=False).stdout
        return int(out.strip() or 8 * 1024**3)


def bars_bytes(data: dict[str, Any]) -> int:
    """Measured memory of one process's loaded bars (frames and their indexes)."""
    return int(sum(df.memory_usage(index=True, deep=True).sum() for df in data.values()))


def peak_rss_bytes() -> int:
    """This process's memory high-water mark. Its growth across the load is what one copy really costs: the bars plus
    the runner's arrays and the load's transient frames (L09: 1.98 GB of bars, ~4 GB per worker)."""
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak if sys.platform == "darwin" else peak * 1024)  # macOS reports bytes, Linux KB


def _dur(seconds: float) -> str:
    h, m = divmod(max(1, round(seconds / 60)), 60)
    return f"{h} h {m} min" if h else f"{m} min"


class Progress:
    """One stderr line per finished engine run: the count against the gate's estimated total, the time since the gate
    started and a rough time left (runs differ in length: training spans are shorter than the full window)."""

    def __init__(self, total: int, *, out: Callable[[str], Any] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.total, self.n, self.clock = total, 0, clock
        self.out = out or (lambda line: print(line, file=sys.stderr, flush=True))
        self.t0 = clock()

    def done(self) -> None:
        self.n += 1
        elapsed = self.clock() - self.t0
        count = f"{self.n}/{self.total}" if self.n <= self.total else str(self.n)
        left = f" · ~{_dur(elapsed / self.n * (self.total - self.n))} left" if self.n < self.total else ""
        self.out(f"    run {count} done · {_dur(elapsed)} elapsed{left}")


def run_calls(fn: Callable[[tuple], Any], calls: list[tuple], pool, progress: Progress) -> list:
    """Every call through `fn` (in the pool, or here one after another), results in call order; `progress` hears of
    each run as it finishes."""
    if pool is None:
        out = []
        for c in calls:
            out.append(fn(c))
            progress.done()
        return out
    futures = [pool.submit(fn, c) for c in calls]
    for f in as_completed(futures):
        f.result()
        progress.done()
    return [f.result() for f in futures]


@dataclass
class GateJob:
    prereg: str
    spec: GateSpec
    research_dir: Path
    spec_hash: str | None = None          # None: an old prose-only prereg run from flags
    capital: Decimal | None = None        # None: the sleeve's capital in Settings
    dd_limit_pct: float | None = None     # None: 2/3 of the sleeve stop in Settings
    sleeve_stop_pct: float | None = None  # None: the sleeve stop in Settings
    prior_trials: int = 0
    workers: int = 4
    what_changed: str = ""
    # M29.2: called before each batch of grid-point runs; a batch job passes `jobs.check_cancelled` (raises to stop)
    cancel_check: Callable[[], None] = lambda: None


def _signal_security_id(spec: GateSpec) -> str:
    for u in (spec.fno or {}).get("underlyings", []):
        if u["symbol"] == (spec.signal_symbol or "").upper():
            return u["security_id"]
    return ""


def build_config(spec: GateSpec, settings: Settings, capital: Decimal,
                 fno_defaults: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[str]]:
    """Validated backtest config for the spec, and the symbols whose bars the run loads from the store. F&O fields the
    spec leaves unset (margins, expiry exits, spread ticks) take `fno_defaults` (Settings), as a dashboard run does."""
    from . import backtest as bt
    from .universes import load_point_in_time

    common = {"strategy_id": spec.strategy, "timeframe": spec.timeframe, "from": spec.from_.isoformat(),
              "to": spec.to.isoformat(), "initial_capital": str(capital), "slippage_bps": spec.slippage_bps,
              "allow_overnight": True, "benchmark": spec.benchmark or None, "params": dict(spec.fixed_params)}
    if spec.sleeve == "equity":
        universe = load_point_in_time(settings.data_dir, spec.universe)
        symbols = sorted(set(universe.members_over(spec.from_, spec.to)))
        body = {**common, "symbols": [{"symbol": s} for s in symbols], "universe": {"name": spec.universe}}
    else:
        sym = (spec.signal_symbol or "").upper()
        symbols = [sym]
        body = {**common, "symbols": [{"symbol": sym, "segment": "IDX_I", "instrument": "INDEX",
                                       "security_id": _signal_security_id(spec)}], "fno": spec.fno}
    config = bt.validate_request(body, enforce_limits=False)
    config.pop("include_provisional", None)  # M32.7: a gate runs on official bars only, whatever the body says
    if config.get("fno") and fno_defaults:
        config["fno"] = bt.resolve_fno(config["fno"], fno_defaults, settings.data_dir)
    return config, symbols


def _limits(job: GateJob, db: Database) -> tuple[Decimal, float, float]:
    capital = job.capital if job.capital is not None else app_settings.sleeve_capital(db, job.spec.sleeve)
    stop = job.sleeve_stop_pct if job.sleeve_stop_pct is not None else app_settings.sleeve_stop_pct(db, job.spec.sleeve)
    dd = job.dd_limit_pct if job.dd_limit_pct is not None else round(stop * DD_SHARE_OF_STOP, 4)
    return capital, dd, stop


def coverage_inputs(spec: GateSpec, data_dir: Path, probes_path: Path | None = None):
    """CoverageInputs for an F&O spec: the latest `fno-coverage-<UL>-<date>.json` per underlying; an underlying lacks a
    report only when the probe file has probes for this strategy (otherwise there is nothing to look up)."""
    from ..data.fno_coverage import DEFAULT_PROBES, load_probes
    from ..research.strategy_gate import CoverageInputs

    probes = [p for p in load_probes(probes_path or DEFAULT_PROBES) if p.strategy == spec.strategy]
    reports, missing = [], []
    for u in (spec.fno or {}).get("underlyings", []):
        found = sorted((DataLayout(data_dir).reports()).glob(f"fno-coverage-{u['symbol']}-*.json"))
        if found:
            reports.append(json.loads(found[-1].read_text(encoding="utf-8")))
        elif probes:
            missing.append(u["symbol"])
    return CoverageInputs(strategy=spec.strategy, reports=reports, fixed=dict(spec.fixed_params), missing_reports=missing)


def _ledger_base(spec: GateSpec, capital: Decimal, spec_hash: str | None) -> dict[str, Any]:
    # equity rows keep the M20 shape so an unchanged run hashes as before (the trial count depends on it)
    base: dict[str, Any] = {"strategy": spec.strategy, "universe": spec.universe, "from": str(spec.from_), "to": str(spec.to),
                            "capital": str(capital), "benchmark": spec.benchmark, "slippage_bps": spec.slippage_bps,
                            "fixed_params": dict(spec.fixed_params)}
    if spec.sleeve == "fno":
        base.update({"fno": spec.fno, "signal_symbol": spec.signal_symbol, "timeframe": spec.timeframe})
    if spec_hash:
        base["prereg_hash"] = spec_hash[:12]
    if spec.underlying:
        base["underlying"] = spec.underlying
    return base


def _jsonable(row: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for k, v in row.items():
        if hasattr(v, "isoformat"):
            v = v.isoformat()
        elif isinstance(v, float):
            v = None if math.isnan(v) else round(v, 6)
        out[k] = v
    return out


def equity_points(returns, capital: float, max_points: int = 500) -> list[list[Any]]:
    """The stitched out-of-sample equity as [[date, rupees]] (one point per day, thinned to at most `max_points`)."""
    import pandas as pd

    if returns is None or len(returns) == 0:
        return []
    eq = capital * (1.0 + returns.astype(float)).cumprod()
    daily = eq.groupby(pd.DatetimeIndex(eq.index).date).last()
    step = max(1, -(-len(daily) // max_points))
    picked = daily.iloc[::step]
    if picked.index[-1] != daily.index[-1]:
        picked = pd.concat([picked, daily.iloc[-1:]])
    return [[d.isoformat(), round(float(v), 2)] for d, v in picked.items()]


def data_hash(data: dict[str, Any]) -> str:
    """Fingerprint of the bars a gate ran on: per symbol its length, first and last stamp and last close."""
    import hashlib

    parts = []
    for sym in sorted(data):
        f = data[sym]
        if f is None or len(f) == 0:
            parts.append(f"{sym}:0")
            continue
        parts.append(f"{sym}:{len(f)}:{f.index[0]}:{f.index[-1]}:{float(f['close'].iloc[-1]):.6f}")
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


TRADE_COLUMNS = ("symbol", "side", "quantity", "entry_ts", "exit_ts", "entry_price", "exit_price", "gross_pnl", "costs", "net_pnl",
                 "reason")


def selected_trades(runner: Any, params: dict[str, Any], folder: Path) -> tuple[Path, dict[str, Any]]:
    """M30.3: the selected parameters' trades over the full research window (one more engine run) as `trades.csv`, and
    their gross P&L, costs and net P&L, for the library detail page."""
    result = runner.full_result(params)
    trades = result.trades
    cols = [c for c in TRADE_COLUMNS if c in trades.columns]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "trades.csv"
    trades[cols].to_csv(path, index=False)
    def total(col: str) -> float:
        return round(float(trades[col].sum()), 2) if col in trades.columns and len(trades) else 0.0
    return path, {"trades": len(trades), "gross_pnl": total("gross_pnl"), "costs": total("costs"), "net_pnl": total("net_pnl")}


def run_strategy_gate(job: GateJob, settings: Settings | None = None) -> dict[str, Any]:
    """Run the gate for `job`; returns the summary the CLI prints (verdict, checks, trials, report path)."""
    from ..research.ledger import ResearchLedger
    from ..research.strategy_gate import GateConfig, run_gate
    from ..research.stress import SHOCKS, StressInputs, largest_gaps
    from . import strategy_test as st

    settings = settings or Settings.load()
    spec = job.spec
    db = Database(settings.data_dir / "algo.db")
    capital, dd_limit, sleeve_stop = _limits(job, db)
    config, symbols = build_config(spec, settings, capital, fno_defaults=app_settings.get_defaults(db)["fno"])
    print(f"loading {len(symbols)} symbol(s){' + F&O contracts' if spec.sleeve == 'fno' else ''}…", file=sys.stderr)
    timeline_symbol = (spec.signal_symbol or "").upper() if spec.sleeve == "fno" else None
    before = peak_rss_bytes()
    try:
        runner = st.StrategyRunner(config, settings, timeline_symbol=timeline_symbol)
    except AppError as exc:
        what = f"the signal index {timeline_symbol}" if timeline_symbol else f"universe {spec.universe}"
        raise ValueError(f"cannot load {what} for {spec.from_}..{spec.to}: {exc}") from exc
    missing = sorted(set(symbols) - set(runner.data))
    if timeline_symbol and timeline_symbol in missing:
        raise ValueError(f"no {spec.timeframe} bars for the signal index {timeline_symbol} over {spec.from_}..{spec.to}")
    research = Path(job.research_dir)
    bars, ram = bars_bytes(runner.data), total_ram_bytes()
    copy_bytes = max(bars, peak_rss_bytes() - before)
    workers = workers_for_memory(job.workers, copy_bytes, ram)
    how = f"{workers} worker(s)" if workers > 1 else "in this process (no pool)"
    print(f"memory: {copy_bytes / 1024**3:.2f} GB per copy ({bars / 1024**3:.2f} GB of it bars), "
          f"{ram / 1024**3:.0f} GB RAM -> {how}{f' of {job.workers} asked' if workers < job.workers else ''}",
          file=sys.stderr)
    grid_points = math.prod(len(v) for v in spec.grid.values())
    # the grid; per fold the grid on its training span and the chosen point; the 2x-cost run; the shocks (at most)
    progress = Progress(grid_points * (1 + spec.folds) + spec.folds + 1 + len(SHOCKS))

    def counted(fn):
        def run_one(*args, **kwargs):
            out = fn(*args, **kwargs)
            progress.done()
            return out
        return run_one

    pool_cm = (ProcessPoolExecutor(max_workers=workers, initializer=st.pool_init, initargs=(config, timeline_symbol))
               if workers > 1 else nullcontext(None))
    with pool_cm as pool:
        def run_many(calls):
            job.cancel_check()
            print(f"  {len(calls)} runs…", file=sys.stderr, flush=True)
            fn = st.pool_run if pool is not None else (lambda c: runner.run(*c))
            return run_calls(fn, calls, pool, progress)

        ledger = ResearchLedger(research / "ledger.md")
        prior = ledger.trials(job.prereg)
        gap_data = {timeline_symbol: runner.data[timeline_symbol]} if timeline_symbol else runner.data
        stress = StressInputs(shock_run=counted(lambda p, shock: runner.run(p, None, None, None, 1.0, shock)),
                              gaps=largest_gaps(gap_data), sleeve_stop_pct=sleeve_stop)
        config = GateConfig(capital=runner.capital, folds=spec.folds, train_ratio=spec.train_ratio,
                            purge_bars=spec.purge_bars, prior_trials=prior + job.prior_trials, dd_limit_pct=dd_limit,
                            min_bets=spec.min_bets if spec.min_bets is not None else 0, bet_days=spec.bet_days,
                            sleeve=spec.sleeve, min_trades=spec.min_trades)
        report = run_gate(counted(runner.run), spec.grid, runner.timeline, config=config, run_many=run_many,
                          stress=stress,
                          coverage=coverage_inputs(spec, settings.data_dir) if spec.sleeve == "fno" else None)

    window = f"{spec.from_}..{spec.to}"
    base = _ledger_base(spec, capital, job.spec_hash)
    for g in report.grid_results:
        ledger.record(job.prereg, {**base, "params": g["params"]}, job.what_changed or "grid point (full window)",
                      window, f"Sharpe {g['sharpe']:.3f}, return {g['return_pct']:.1f} %, max DD {g['max_dd_pct']:.1f} %",
                      "trial")
    ledger.record(job.prereg, {**base, "params": report.selected},
                  f"§6.2 gate: {spec.folds}-fold walk-forward, selected = folds' mode", window,
                  "; ".join([f"{k} {'pass' if c.passed else ('n/t' if c.passed is None else 'FAIL')}"
                             for k, c in report.checks.items()]
                            + ([f"refused {len(report.refused)} grid point(s) for data coverage"] if report.refused else [])),
                  report.verdict.lower())
    n = len({r["config"] for r in ledger.rows(job.prereg)})
    tail = f"{spec.underlying}-" if spec.underlying else ""
    path = research / "reports" / f"{job.prereg}-strategy-{spec.strategy}-{tail}{n:03d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    if spec.sleeve == "equity":
        scope = f"Universe `{spec.universe}` ({len(symbols)} members over the window, {len(missing)} without bars)"
    else:
        uls = ", ".join(u["symbol"] for u in spec.fno["underlyings"])
        parts = []
        if spec.fno.get("options", True):
            parts.append(f"{spec.fno['expiry_kind']} options, ATM±{spec.fno['offsets']}, {spec.fno['interval']}-min contracts")
        if spec.fno.get("futures"):
            parts.append(f"futures ({spec.fno.get('futures_source') or 'dhan'})")
        scope = f"F&O sleeve: {uls} {' + '.join(parts)}; signal and timeline from {timeline_symbol} {spec.timeframe}"
    head = [f"# {job.prereg}: {spec.strategy} — requirements §6.2", "",
            (f"- {scope}, {window}, capital ₹{capital} ({'Settings ' + spec.sleeve + ' sleeve' if job.capital is None else 'given'}), "
             f"benchmark {spec.benchmark or 'none'}, slippage {spec.slippage_bps} bps"),
            f"- Hold-out from {spec.holdout_start}: not read. Grid `{json.dumps(spec.grid)}`; fixed params `{json.dumps(spec.fixed_params)}`",
            (f"- Run from the prereg's gate-spec (hash `{job.spec_hash[:12]}`)" if job.spec_hash
             else "- Run from command-line flags (prereg has no gate-spec)"),
            f"- Max drawdown limit {dd_limit:g} % (⅔ of the {sleeve_stop:g} % sleeve stop unless given)",
            f"- Walk-forward: rolling, {spec.folds} folds, train ratio {spec.train_ratio}, purge {spec.purge_bars} bars",
            (f"- Trials: {report.n_trials} = {len(report.grid_results)} grid points + "
             f"{prior} earlier ledger trials of this prereg + {job.prior_trials} signal-stage trials"), ""]
    path.write_text("\n".join(head) + report.to_markdown(), encoding="utf-8")
    trades_path, costs = selected_trades(runner, report.selected, Path(settings.data_dir) / "research" / "gates" / path.stem)
    # M23.1: the stitched OOS returns, keyed by the §6.2 row's config hash (what a tested deployment carries): the band
    from ..research.ledger import config_hash
    from .edge_monitor import save_oos_returns

    pass_hash = config_hash({**base, "params": report.selected})
    oos_path = save_oos_returns(settings.data_dir, pass_hash, report.oos_returns) if len(report.oos_returns) else None
    return {"verdict": report.verdict, "selected": report.selected, "trials": report.n_trials,
            "checks": {k: {"value": c.value if not isinstance(c.value, float) else round(c.value, 4), "passed": c.passed,
                           "label": c.label, "threshold": c.threshold, "note": c.note}
                       for k, c in report.checks.items()},
            "warnings": runner.warnings, "trades_path": str(trades_path), "costs": costs,
            "missing_symbols": len(missing), "report": str(path), "data_hash": data_hash(runner.data),
            "folds": [_jsonable(f) for f in report.folds], "grid": [_jsonable(g) for g in report.grid_results],
            "oos_equity": equity_points(report.oos_returns, float(capital)),
            "config_hash": pass_hash, "oos_returns_path": str(oos_path) if oos_path else None}
