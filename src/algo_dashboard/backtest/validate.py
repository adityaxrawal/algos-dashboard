"""Out-of-sample validation harness: regime breakdowns + stability report.

Usage (after real data is in the BarStore — `algod fetch-history`):

    algod validate --strategy s3-momentum --symbols ... --benchmark NIFTY

Produces per-regime metrics (bull/bear by benchmark 50-day MA, calm/volatile by
median 20-day realized vol) and the train/test walk-forward stability. Nothing
here acquires data — that remains the operator's step (see docs/04-validation.md).
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from ..types import Instrument
from .compare import run_one, selection_score, walk_forward
from .costs import CostModel
from .engine import BacktestResult
from .metrics import Metrics


@dataclass
class RegimeReport:
    regime: str
    n_trades: int
    net_pnl: float
    metrics: Metrics
    win_rate_pct: float | None = None
    profit_factor: float | None = None
    expectancy_inr: float | None = None
    avg_win_inr: float | None = None
    avg_loss_inr: float | None = None
    avg_holding_days: float | None = None

    def as_dict(self) -> dict:
        if self.regime == "all":
            d = self.metrics.as_dict()
            d.update({"regime": self.regime, "net_pnl": round(self.net_pnl, 2)})
            return d
        return {
            "regime": self.regime,
            "n_trades": int(self.n_trades),
            "net_pnl": round(self.net_pnl, 2),
            "win_rate_pct": round(self.win_rate_pct or 0.0, 4),
            "profit_factor": (
                round(self.profit_factor, 4)
                if self.profit_factor is not None and self.profit_factor != float("inf")
                else self.profit_factor
            ),
            "expectancy_inr": round(self.expectancy_inr or 0.0, 4),
            "avg_win_inr": round(self.avg_win_inr or 0.0, 4),
            "avg_loss_inr": round(self.avg_loss_inr or 0.0, 4),
            "avg_holding_days": round(self.avg_holding_days or 0.0, 4),
        }


def benchmark_regimes(benchmark: pd.DataFrame) -> pd.Series:
    """Label each bar 'bull'/'bear' (vs 50-day MA) and 'calm'/'volatile'
    (vs median 20-day realized vol). Returns a MultiIndex-free string label."""
    close = benchmark["close"]
    ma50 = close.rolling(50).mean()
    ret = close.pct_change()
    vol20 = ret.rolling(20).std()
    vol_med = vol20.expanding().median()  # causal: only past values

    trend = pd.Series("bull", index=close.index).where(close >= ma50, "bear")
    vol_regime = pd.Series("calm", index=close.index).where(vol20 <= vol_med, "volatile")
    labels = trend + "/" + vol_regime
    return labels.where(ma50.notna() & vol20.notna(), "warmup")


def _trades_in_window(trades: pd.DataFrame, start, end) -> pd.DataFrame:
    if trades.empty:
        return trades
    exits = pd.to_datetime(trades["exit_ts"])
    return trades[(exits >= start) & (exits <= end)]


def _to_ist_index(idx: pd.DatetimeIndex) -> pd.DatetimeIndex:
    if getattr(idx, "tz", None) is None:
        return idx.tz_localize("Asia/Kolkata")
    return idx.tz_convert("Asia/Kolkata")


def regime_breakdown(
    strategy_factory,
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    benchmark: pd.DataFrame,
    cost_model: CostModel | None = None,
    capital: float = 300_000.0,
    risk_factory=None,
    universe=None,
    benchmark_symbol: str = "NIFTY",
    result: BacktestResult | None = None,
) -> list[RegimeReport]:
    """Bucket trades by benchmark regime at exit (reuses `result` when supplied)."""
    if result is None:
        result = run_one(
            "validate", strategy_factory(), data, instruments, cost_model, capital,
            risk=risk_factory() if risk_factory else None,
            universe=universe,
            benchmark=benchmark,
            benchmark_symbol=benchmark_symbol,
        )
    labels = benchmark_regimes(benchmark)

    reports: list[RegimeReport] = []
    all_trades = result.trades
    if all_trades.empty:
        return [RegimeReport("all", 0, 0.0, result.metrics)]

    if labels.empty:
        regime_labels = ["warmup"] * len(all_trades)
    else:
        lbl_idx = _to_ist_index(pd.DatetimeIndex(labels.index))
        exits_idx = _to_ist_index(pd.DatetimeIndex(pd.to_datetime(all_trades["exit_ts"])))
        pos = lbl_idx.searchsorted(exits_idx, side="right") - 1
        lbl_vals = labels.to_numpy()
        regime_labels = [str(lbl_vals[i]) if i >= 0 else "warmup" for i in pos]

    all_trades = all_trades.copy()
    all_trades["regime"] = regime_labels
    for regime, grp in all_trades.groupby("regime"):
        wins = grp[grp["net_pnl"] > 0]
        losses = grp[grp["net_pnl"] <= 0]
        n = len(grp)
        gross_win = float(wins["net_pnl"].sum())
        gross_loss = float(-losses["net_pnl"].sum())
        pf = (gross_win / gross_loss) if gross_loss > 0 else (float("inf") if gross_win > 0 else 0.0)
        holding = float(
            ((pd.to_datetime(grp["exit_ts"]) - pd.to_datetime(grp["entry_ts"])).dt.total_seconds() / 86400).mean()
        )
        reports.append(RegimeReport(
            regime=str(regime),
            n_trades=n,
            net_pnl=float(grp["net_pnl"].sum()),
            metrics=result.metrics,
            win_rate_pct=len(wins) / n * 100.0 if n else 0.0,
            profit_factor=pf,
            expectancy_inr=float(grp["net_pnl"].mean()) if n else 0.0,
            avg_win_inr=float(wins["net_pnl"].mean()) if len(wins) else 0.0,
            avg_loss_inr=float(losses["net_pnl"].mean()) if len(losses) else 0.0,
            avg_holding_days=holding,
        ))
    reports.insert(0, RegimeReport("all", len(all_trades), float(all_trades["net_pnl"].sum()), result.metrics))
    return reports


def validation_report(
    strategy_factory,
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    benchmark: pd.DataFrame,
    train_slice: tuple[str, str],
    test_slice: tuple[str, str],
    cost_model: CostModel | None = None,
    capital: float = 300_000.0,
    risk_factory=None,
    universe=None,
    benchmark_symbol: str = "NIFTY",
) -> dict:
    """The full pre-deployment report: regimes + walk-forward stability."""
    result = run_one(
        "validate", strategy_factory(), data, instruments, cost_model, capital,
        risk=risk_factory() if risk_factory else None,
        universe=universe,
        benchmark=benchmark,
        benchmark_symbol=benchmark_symbol,
    )
    years = (
        max((result.equity.index[-1] - result.equity.index[0]).total_seconds() / (365.25 * 86400.0), 1e-9)
        if len(result.equity) >= 2
        else 0.0
    )
    regimes = regime_breakdown(
        strategy_factory, data, instruments, benchmark, cost_model, capital,
        risk_factory=risk_factory, universe=universe, benchmark_symbol=benchmark_symbol,
        result=result,
    )
    wf = walk_forward(
        strategy_factory, data, instruments, train_slice, test_slice, cost_model, capital,
        risk_factory=risk_factory, universe=universe, benchmark=benchmark, benchmark_symbol=benchmark_symbol,
    )
    return {
        "overall": result.metrics.as_dict(),
        "selection_score": round(selection_score(result.metrics, years, capital), 4),
        "regimes": [r.as_dict() for r in regimes],
        "walk_forward": wf,
        "n_trades": int(result.metrics.n_trades),
        "verdict": _verdict(result.metrics, wf),
    }


def cost_stress_report(
    strategy_factory,
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    cost_model: CostModel | None = None,
    slippage_multipliers: tuple[float, ...] = (1.0, 2.0, 3.0),
    capital: float = 300_000.0,
    risk_factory=None,
    universe=None,
    benchmark: pd.DataFrame | None = None,
    benchmark_symbol: str = "NIFTY",
) -> list[dict]:
    """Evaluate strategy sensitivity across slippage multipliers (1x, 2x, 3x)."""
    base = cost_model or CostModel()
    rows: list[dict] = []
    for mult in slippage_multipliers:
        stressed = replace(
            base,
            slippage_pct=base.slippage_pct * mult,
            slippage_ticks=base.slippage_ticks * mult,
        )
        res = run_one(
            f"stress-{mult}x", strategy_factory(), data, instruments, stressed, capital,
            risk=risk_factory() if risk_factory else None,
            universe=universe,
            benchmark=benchmark,
            benchmark_symbol=benchmark_symbol,
        )
        rows.append({
            "slippage_mult": mult,
            "total_return_pct": round(res.metrics.total_return_pct, 4),
            "sharpe": round(res.metrics.sharpe, 4),
            "expectancy_inr": round(res.metrics.expectancy_inr, 2),
            "n_trades": int(res.metrics.n_trades),
            "total_costs_inr": round(res.metrics.total_costs_inr, 2),
        })
    return rows


def parameter_sensitivity(
    strategy_builder,
    param_grid: list[dict],
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    cost_model: CostModel | None = None,
    capital: float = 300_000.0,
    risk_factory=None,
    universe=None,
) -> list[dict]:
    """Run a parameter perturbation grid and report score/return/Sharpe stability."""
    rows: list[dict] = []
    for params in param_grid:
        res = run_one(
            "param", strategy_builder(params), data, instruments, cost_model, capital,
            risk=risk_factory() if risk_factory else None, universe=universe,
        )
        years = (
            max((res.equity.index[-1] - res.equity.index[0]).total_seconds() / (365.25 * 86400.0), 1e-9)
            if len(res.equity) >= 2
            else 0.0
        )
        score = selection_score(res.metrics, years, capital)
        rows.append({
            "params": dict(params),
            "score": round(float(score) if np.isfinite(score) else 0.0, 4),
            "total_return_pct": round(res.metrics.total_return_pct, 4),
            "sharpe": round(res.metrics.sharpe, 4),
            "max_drawdown_pct": round(res.metrics.max_drawdown_pct, 4),
            "n_trades": int(res.metrics.n_trades),
        })
    return rows


def _verdict(metrics: Metrics, wf: dict) -> str:
    """Crude gate for the operator to interpret — not a substitute for judgment."""
    if metrics.n_trades < 60:
        return "INSUFFICIENT TRADES (<60): gather more history before judging"
    if wf.get("stability", 0) < 0.5:
        return "UNSTABLE: test-period score is <50% of train — do not deploy"
    if metrics.expectancy_inr <= 0:
        return "NEGATIVE EXPECTANCY: discard or redesign"
    if metrics.profit_factor < 1.1:
        return "MARGINAL: profit factor < 1.1 after costs — paper trade only"
    return "CANDIDATE: paper trade for >=20 sessions before live"
