"""Strategy comparison and walk-forward stability checks.

Implements the selection protocol from docs/02-strategies.md: run every strategy
with identical cost settings, rank by net expectancy x trade frequency penalised
by drawdown, and check that the edge is not an in-sample artefact by reporting
train vs test windows separately.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd

from ..types import Instrument
from .costs import CostModel
from .engine import BacktestEngine, BacktestResult, RiskGate
from .metrics import Metrics


@dataclass
class ComparisonRow:
    strategy: str
    metrics: Metrics
    years: float
    score: float

    def as_dict(self) -> dict:
        d = self.metrics.as_dict()
        d.update({"strategy": self.strategy, "years": round(self.years, 2), "score": round(self.score, 4)})
        return d


def _years_of(equity: pd.Series) -> float:
    if len(equity) < 2:
        return 0.0
    return max((equity.index[-1] - equity.index[0]).total_seconds() / (365.25 * 86400.0), 1e-9)


def selection_score(metrics: Metrics, years: float, starting_capital: float = 100_000.0) -> float:
    """Net expectancy per trade scaled by trade frequency, penalised by max DD.

    score = (expectancy / starting_capital) * trades_per_year / (1 + |max_dd_pct|/100)

    Normalized by the actual starting capital so scores are comparable across
    instruments (a NIFTY lot and one equity share are not the same size).
    """
    if metrics.n_trades == 0 or years <= 0 or starting_capital <= 0:
        return 0.0
    trades_per_year = metrics.n_trades / years
    dd_penalty = 1.0 + abs(metrics.max_drawdown_pct) / 100.0
    expectancy_norm = metrics.expectancy_inr / starting_capital
    return expectancy_norm * trades_per_year / dd_penalty


def run_one(
    name: str,
    strategy,
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    cost_model: CostModel | None = None,
    capital: float = 1_000_000.0,
    risk: RiskGate | None = None,
    universe=None,
    trade_start: pd.Timestamp | str | None = None,
    benchmark: pd.DataFrame | None = None,
    benchmark_symbol: str = "NIFTY",
    enforce_max_hold: bool | None = None,
    force_intraday_squareoff: bool = True,
) -> BacktestResult:
    """Run one strategy; `enforce_max_hold=None` derives it from the strategy's
    declared timeframe (daily = swing = capped, intraday = never capped —
    aligning validation/comparison with the plain backtest paths)."""
    if enforce_max_hold is None:
        spec = getattr(strategy, "spec", None)
        enforce_max_hold = bool(spec is not None and spec.timeframe == "daily")
    engine = BacktestEngine(
        instruments,
        cost_model=cost_model,
        starting_capital=capital,
        risk=risk,
        universe=universe,
        enforce_max_hold=enforce_max_hold,
        force_intraday_squareoff=force_intraday_squareoff,
    )
    return engine.run(
        strategy, data, trade_start=trade_start, benchmark=benchmark, benchmark_symbol=benchmark_symbol
    )


def compare(
    strategies: dict[str, Callable[[], object]],
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    cost_model: CostModel | None = None,
    capital: float = 1_000_000.0,
    risk_factory: Callable[[], RiskGate] | None = None,
    universe=None,
    benchmark: pd.DataFrame | None = None,
    benchmark_symbol: str = "NIFTY",
    enforce_max_hold: bool | None = None,
) -> pd.DataFrame:
    """Run every strategy factory over the same data; return a ranked DataFrame.

    `enforce_max_hold=None` derives the flag per strategy (see `run_one`).
    """
    rows: list[dict] = []
    for name, factory in strategies.items():
        risk = risk_factory() if risk_factory else None
        result = run_one(
            name, factory(), data, instruments, cost_model, capital,
            risk=risk, universe=universe, benchmark=benchmark, benchmark_symbol=benchmark_symbol,
            enforce_max_hold=enforce_max_hold,
        )
        years = _years_of(result.equity)
        row = ComparisonRow(strategy=name, metrics=result.metrics, years=years,
                            score=selection_score(result.metrics, years, capital))
        rows.append(row.as_dict())
    frame = pd.DataFrame(rows).sort_values("score", ascending=False).reset_index(drop=True)
    return frame


def walk_forward(
    strategy_factory: Callable[[], object],
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    train_slice: slice | tuple[str, str],
    test_slice: slice | tuple[str, str],
    cost_model: CostModel | None = None,
    capital: float = 1_000_000.0,
    risk_factory: Callable[[], RiskGate] | None = None,
    universe=None,
    warmup_days: int = 90,
    benchmark: pd.DataFrame | None = None,
    benchmark_symbol: str = "NIFTY",
) -> dict:
    """Report train vs test metrics with identical parameters (stability check).

    Parameters are never fitted here — this answers "does the rule hold out of
    sample?", not "what are the best parameters?". The test window receives a
    pre-test warmup buffer (`warmup_days` calendar days) for indicator lookbacks,
    while trading and equity evaluation begin strictly at `test_slice` start.
    """
    def _slice_data(sl, pre_days: int = 0) -> tuple[dict[str, pd.DataFrame], pd.Timestamp | None]:
        if isinstance(sl, tuple):
            start, end = sl
            start_ts = pd.Timestamp(start)
            buf_start = (start_ts - pd.Timedelta(days=pre_days)).strftime("%Y-%m-%d") if pre_days else start
            return {s: f.loc[buf_start:end] for s, f in data.items()}, (start_ts if pre_days else None)
        if pre_days and isinstance(sl, slice):
            start_i = max(0, (sl.start or 0) - pre_days)
            sliced = {s: f.iloc[start_i:sl.stop] for s, f in data.items()}
            first_ts = next((f.index[sl.start] for f in data.values() if sl.start and len(f) > sl.start), None)
            return sliced, first_ts
        return {s: f.iloc[sl] for s, f in data.items()}, None

    train_data, _ = _slice_data(train_slice, pre_days=0)
    test_data, test_trade_start = _slice_data(test_slice, pre_days=warmup_days)
    train_bench = (
        benchmark.loc[train_slice[0] : train_slice[1]]
        if benchmark is not None and isinstance(train_slice, tuple)
        else benchmark
    )
    test_bench = None
    if benchmark is not None:
        if isinstance(test_slice, tuple):
            b_start = (pd.Timestamp(test_slice[0]) - pd.Timedelta(days=warmup_days)).strftime("%Y-%m-%d")
            test_bench = benchmark.loc[b_start : test_slice[1]]
        else:
            test_bench = benchmark
    train = run_one(
        "train", strategy_factory(), train_data, instruments, cost_model, capital,
        risk=risk_factory() if risk_factory else None, universe=universe,
        benchmark=train_bench, benchmark_symbol=benchmark_symbol,
    )
    test = run_one(
        "test", strategy_factory(), test_data, instruments, cost_model, capital,
        risk=risk_factory() if risk_factory else None, universe=universe,
        trade_start=test_trade_start, benchmark=test_bench, benchmark_symbol=benchmark_symbol,
    )

    train_years = _years_of(train.equity)
    test_years = _years_of(test.equity)
    return {
        "train": train.metrics.as_dict(),
        "test": test.metrics.as_dict(),
        "train_score": round(selection_score(train.metrics, train_years, capital), 4),
        "test_score": round(selection_score(test.metrics, test_years, capital), 4),
        "stability": round(
            (selection_score(test.metrics, test_years, capital) / selection_score(train.metrics, train_years, capital))
            if selection_score(train.metrics, train_years, capital) > 0 else 0.0,
            2,
        ),
    }


def rolling_walk_forward(
    strategy_factory: Callable[[], object],
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    *,
    train_months: int = 12,
    test_months: int = 3,
    step_months: int = 3,
    warmup_days: int = 90,
    cost_model: CostModel | None = None,
    capital: float = 1_000_000.0,
    risk_factory: Callable[[], RiskGate] | None = None,
    universe=None,
    benchmark: pd.DataFrame | None = None,
    benchmark_symbol: str = "NIFTY",
) -> dict:
    """Rolling walk-forward evaluation (e.g. 12m train / 3m OOS test windows)."""
    non_empty = [df.index for df in data.values() if not df.empty]
    if not non_empty:
        return {"windows": [], "n_windows": 0, "mean_stability": 0.0, "oos_total_trades": 0}
    start_ts = min(idx[0] for idx in non_empty)
    end_ts = max(idx[-1] for idx in non_empty)

    windows: list[dict] = []
    cur = pd.Timestamp(start_ts)
    end_bound = pd.Timestamp(end_ts)
    while True:
        train_end = cur + pd.DateOffset(months=train_months) - pd.Timedelta(days=1)
        test_start = train_end + pd.Timedelta(days=1)
        test_end = test_start + pd.DateOffset(months=test_months) - pd.Timedelta(days=1)
        if test_start >= end_bound:
            break
        actual_test_end = min(test_end, end_bound)
        wf = walk_forward(
            strategy_factory,
            data,
            instruments,
            (cur.strftime("%Y-%m-%d"), train_end.strftime("%Y-%m-%d")),
            (test_start.strftime("%Y-%m-%d"), actual_test_end.strftime("%Y-%m-%d")),
            cost_model=cost_model,
            capital=capital,
            risk_factory=risk_factory,
            universe=universe,
            warmup_days=warmup_days,
            benchmark=benchmark,
            benchmark_symbol=benchmark_symbol,
        )
        windows.append({
            "train_slice": [cur.strftime("%Y-%m-%d"), train_end.strftime("%Y-%m-%d")],
            "test_slice": [test_start.strftime("%Y-%m-%d"), actual_test_end.strftime("%Y-%m-%d")],
            **wf,
        })
        cur = cur + pd.DateOffset(months=step_months)
        if actual_test_end >= end_bound:
            break

    stabilities = [float(w["stability"]) for w in windows]
    oos_trades = sum(int(w["test"].get("n_trades", 0)) for w in windows)
    return {
        "windows": windows,
        "n_windows": len(windows),
        "mean_stability": round(sum(stabilities) / len(stabilities), 2) if stabilities else 0.0,
        "oos_total_trades": oos_trades,
    }
