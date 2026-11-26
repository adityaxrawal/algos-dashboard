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
from .engine import BacktestEngine, BacktestResult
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
    return max((equity.index[-1] - equity.index[0]).days / 365.25, 1e-9)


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
    capital: float = 300_000.0,
) -> BacktestResult:
    engine = BacktestEngine(instruments, cost_model=cost_model, starting_capital=capital)
    return engine.run(strategy, data)


def compare(
    strategies: dict[str, Callable[[], object]],
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    cost_model: CostModel | None = None,
    capital: float = 300_000.0,
) -> pd.DataFrame:
    """Run every strategy factory over the same data; return a ranked DataFrame."""
    rows: list[dict] = []
    for name, factory in strategies.items():
        result = run_one(name, factory(), data, instruments, cost_model, capital)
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
    capital: float = 300_000.0,
) -> dict:
    """Report train vs test metrics with identical parameters (stability check).

    Parameters are never fitted here — this answers "does the rule hold out of
    sample?", not "what are the best parameters?".
    """
    def _slice_data(sl) -> dict[str, pd.DataFrame]:
        if isinstance(sl, tuple):
            start, end = sl
            return {s: f.loc[start:end] for s, f in data.items()}
        return {s: f.iloc[sl] for s, f in data.items()}

    train_data, test_data = _slice_data(train_slice), _slice_data(test_slice)
    train = run_one("train", strategy_factory(), train_data, instruments, cost_model, capital)
    test = run_one("test", strategy_factory(), test_data, instruments, cost_model, capital)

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
