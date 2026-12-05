"""Notebook helper — explore from Jupyter with the SAME engine, cost model and data as the dashboard.

    from algo_dashboard.research import notebook as nb
    run = nb.backtest("my-strategy", ["RELIANCE"], "2023-01-01", "2024-12-31", params={...})
    run.summary(); nb.plot_equity(run)

It calls the platform's own request validation, data loader, cost model and engine (services/backtest.py) — there is no second
implementation to drift. Runs are EXPLORATORY: nothing is written (no run id, no hashes). Promote a finding by repeating it in
F4 / F12, which persist the reproducible record. Needs bars already fetched (F6 or `algod fetch-history`); never calls the broker
for orders. matplotlib / jupyter are optional extras (`pip install matplotlib jupyter`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from ..backtest.engine import BacktestResult
from ..config import Settings
from ..db import Database
from ..services import backtest as bt


@dataclass
class NotebookRun:
    result: BacktestResult
    config: dict[str, Any]
    warnings: list[str] = field(default_factory=list)

    @property
    def metrics(self) -> dict[str, Any]:
        return self.result.summary()

    def summary(self) -> pd.Series:
        return pd.Series(self.metrics, name=self.config["strategy_id"])

    @property
    def trades(self) -> pd.DataFrame:
        return self.result.trades

    @property
    def equity(self) -> pd.Series:
        return self.result.equity


def _config(strategy_id: str, symbols: list[str], start: str, end: str, params: dict[str, Any] | None, timeframe: str, overrides: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {
        "strategy_id": strategy_id, "symbols": [{"symbol": s} for s in symbols], "from": start, "to": end,
        "timeframe": timeframe, "params": dict(params or {}), **overrides,
    }
    return bt.validate_request(body)


def _env() -> tuple[Settings, Database]:
    settings = Settings.load()
    return settings, Database(settings.data_dir / "algo.db")


def bars(symbols: list[str], timeframe: str = "daily", start: str | None = None, end: str | None = None) -> dict[str, pd.DataFrame]:
    """Stored OHLCV per symbol (split-adjusted prices as stored), optionally clipped to [start, end]."""
    from ..data.store import BarStore

    store = BarStore(Settings.load().data_dir)
    out: dict[str, pd.DataFrame] = {}
    for sym in symbols:
        frame = store.load(sym.upper(), timeframe)
        if frame is None or frame.empty:
            continue
        if start:
            frame = frame[frame.index >= pd.Timestamp(start, tz=frame.index.tz)]
        if end:
            frame = frame[frame.index < pd.Timestamp(end, tz=frame.index.tz) + pd.Timedelta(days=1)]
        out[sym.upper()] = frame
    return out


def backtest(strategy_id: str, symbols: list[str], start: str, end: str, params: dict[str, Any] | None = None, timeframe: str = "daily", **overrides: Any) -> NotebookRun:
    """Run one backtest exactly as BT-01 would. `overrides` are any other BT-01 fields (sizing, fill_model, slippage_bps, risk, …)."""
    from ..strategies import registry

    registry.discover()  # the API does this at startup; a notebook process must do it itself
    config = _config(strategy_id, symbols, start, end, params, timeframe, overrides)
    settings, db = _env()
    inputs = bt.load_run_inputs(config, settings, db)
    strategy = bt._build_strategy(config)
    engine = bt.build_engine(config, inputs.instruments, bt.build_cost_model(config), universe=bt.build_universe(config, inputs.data, settings.data_dir),
                             settlement_closes=inputs.settlement_closes)
    result = engine.run(strategy, inputs.data)
    return NotebookRun(result, config, bt.run_warnings(result, list(inputs.warnings)))


def research(kind: str, strategy_id: str, symbols: list[str], start: str, end: str, **body: Any) -> dict[str, Any]:
    """Optimiser / walk-forward as F12 runs it (kind = 'optimize' | 'walk_forward'; pass `param_ranges`, `objective`, `method`, `params` (fixed strategy params) etc. as RES-01 documents). Persists its artifact like F12."""
    from ..services import research as rs
    from ..strategies import registry

    registry.discover()
    base = {"strategy_id": strategy_id, "symbols": [{"symbol": s} for s in symbols], "from": start, "to": end,
            "timeframe": body.pop("timeframe", "daily"), "params": body.pop("params", {})}
    request = {"kind": kind, "base": base, **body}
    return rs.run_research(lambda msg, pct=None: None, request)


def plot_equity(run: NotebookRun):
    """Equity curve with drawdown shading; returns the matplotlib Figure."""
    try:
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise ImportError("plot_equity needs matplotlib: pip install matplotlib") from exc
    eq = run.equity.astype(float)
    dd = eq / eq.cummax() - 1.0
    fig, (top, bottom) = plt.subplots(2, 1, figsize=(10, 6), sharex=True, gridspec_kw={"height_ratios": [3, 1]})
    top.plot(eq.index, eq.values)
    top.set_title(f"{run.config['strategy_id']} — equity")
    bottom.fill_between(dd.index, dd.values, 0, alpha=0.4)
    bottom.set_title("drawdown")
    fig.tight_layout()
    return fig
