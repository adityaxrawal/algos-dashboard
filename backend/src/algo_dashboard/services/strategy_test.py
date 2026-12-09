"""Engine runner for ``algod strategy-test`` (requirements §6.2 via ``research/strategy_gate.py``).

One :class:`StrategyRunner` per process holds the loaded bars, instruments and benchmark of a validated backtest
config and runs any parameter set over any window of them. :func:`pool_init` / :func:`pool_run` let a process pool
do the same in parallel (each worker loads the bars once). Generic: works for any registered strategy.
"""

from __future__ import annotations

from dataclasses import fields, replace
from typing import Any

import numpy as np
import pandas as pd

from ..backtest.costs import CostModel
from ..config import Settings
from ..db import Database
from ..research.strategy_gate import RunOutcome, session_returns
from ..research.stress import shock_data
from ..strategies import registry
from . import backtest as bt
from .research import _slice

_NOT_SCALED = {"gst_pct"}  # a tax rate on charges: doubling the charges already doubles it


def scaled_costs(model: CostModel, mult: float) -> CostModel:
    """Every charge rate, flat charge and slippage × ``mult`` (cost stress, QS-VAL-03)."""
    if mult == 1.0:
        return model
    return replace(model, **{f.name: getattr(model, f.name) * mult for f in fields(model)
                             if f.name not in _NOT_SCALED and isinstance(getattr(model, f.name), int | float)
                             and not isinstance(getattr(model, f.name), bool)})


def union_timeline(frames: list[pd.DataFrame]) -> pd.DatetimeIndex:
    """Every timestamp of every frame once, sorted, in the frames' timezone. Done on int64 nanoseconds: a Python set of
    Timestamps for ~644 stocks x ~70k 5-min bars took ~8 GB and ~2 min per process."""
    indexes = [df.index for df in frames if len(df.index)]
    if not indexes:
        return pd.DatetimeIndex([])
    tz, unit = indexes[0].tz, indexes[0].unit
    ns = np.unique(np.concatenate([ix.as_unit("ns").asi8 for ix in indexes]))  # asi8 is UTC for tz-aware indexes
    out = pd.DatetimeIndex(ns.view("datetime64[ns]"))
    out = out.tz_localize("UTC").tz_convert(tz) if tz is not None else out
    return out.as_unit(unit)


class StrategyRunner:
    def __init__(self, config: dict[str, Any], settings: Settings | None = None, timeline_symbol: str | None = None) -> None:
        registry.discover()
        self.config = config
        self.settings = settings or Settings.load()
        inputs = bt.load_run_inputs(config, self.settings, Database(self.settings.data_dir / "algo.db"))
        self.data, self.instruments = inputs.data, inputs.instruments
        self.warnings = list(inputs.warnings)
        self.benchmark = bt.load_benchmark(config, self.settings)
        self.cost_model = bt.build_cost_model(config)
        self.capital = float(config["initial_capital"])
        # an F&O run walks forward on its signal index's bars, not the union of hundreds of contract series (M27.6)
        frames = [self.data[timeline_symbol]] if timeline_symbol in self.data else list(self.data.values())
        self.timeline = union_timeline(frames)

    def run(self, params: dict[str, Any], start=None, end=None, trade_start=None, cost_mult: float = 1.0,
            shock: tuple[pd.Timestamp, float] | None = None) -> RunOutcome:
        """``shock`` = (at, pct): every series gaps by ``pct`` at ``at`` and stays there (QS-RISK-06 gap shock)."""
        cfg = {**self.config, "params": {**(self.config.get("params") or {}), **params}}
        source = self.data if shock is None else shock_data(self.data, *shock)
        data = _slice(source, start, end)
        engine = bt.build_engine(cfg, self.instruments, scaled_costs(self.cost_model, cost_mult),
                                 universe=bt.build_universe(cfg, data, self.settings.data_dir))
        bench = {} if self.benchmark is None else {"benchmark": self.benchmark, "benchmark_symbol": cfg["benchmark"]}
        result = engine.run(bt._build_strategy(cfg), data, trade_start=trade_start, **bench)
        equity = result.equity.astype(float)
        # one return per IST session, stamped at its last bar (metrics.daily_returns re-buckets to UTC days, which
        # would shift daily bars stamped 18:30 UTC against the walk-forward boundaries); the first against the capital
        returns = session_returns(equity, self.capital)
        trades = result.trades[["entry_ts", "exit_ts"]].copy() if len(result.trades) else pd.DataFrame(
            columns=["entry_ts", "exit_ts"])
        return RunOutcome(returns=returns, equity=equity, trades=trades)


    def full_result(self, params: dict[str, Any], trade_start=None):
        """The engine's full result (trades with gross/costs/net) for one parameter set over the whole window; with
        `trade_start` the bars before it only warm the strategy up (the §6.3 hold-out run)."""
        cfg = {**self.config, "params": {**(self.config.get("params") or {}), **params}}
        engine = bt.build_engine(cfg, self.instruments, self.cost_model, universe=bt.build_universe(cfg, self.data, self.settings.data_dir))
        bench = {} if self.benchmark is None else {"benchmark": self.benchmark, "benchmark_symbol": cfg["benchmark"]}
        return engine.run(bt._build_strategy(cfg), self.data, trade_start=trade_start, **bench)


_RUNNER: StrategyRunner | None = None


def pool_init(config: dict[str, Any], timeline_symbol: str | None = None) -> None:
    global _RUNNER
    _RUNNER = StrategyRunner(config, timeline_symbol=timeline_symbol)


def pool_run(call: tuple) -> RunOutcome:
    assert _RUNNER is not None, "pool_init was not called in this worker"
    return _RUNNER.run(*call)
