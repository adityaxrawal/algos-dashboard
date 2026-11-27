"""Out-of-sample validation harness: regime breakdowns + stability report.

Usage (after real data is in the BarStore — `algod fetch-history`):

    algod validate --strategy s3-momentum --symbols ... --benchmark NIFTY

Produces per-regime metrics (bull/bear by benchmark 50-day MA, calm/volatile by
median 20-day realized vol) and the train/test walk-forward stability. Nothing
here acquires data — that remains the operator's step (see docs/04-validation.md).
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from ..types import Instrument
from .compare import run_one, selection_score, walk_forward
from .costs import CostModel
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


def regime_breakdown(
    strategy_factory,
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    benchmark: pd.DataFrame,
    cost_model: CostModel | None = None,
    capital: float = 300_000.0,
    risk_factory=None,
    universe=None,
) -> list[RegimeReport]:
    """Run the strategy once, bucket its trades by the benchmark regime at exit."""
    result = run_one(
        "validate", strategy_factory(), data, instruments, cost_model, capital,
        risk=risk_factory() if risk_factory else None,
        universe=universe,
    )
    labels = benchmark_regimes(benchmark)

    reports: list[RegimeReport] = []
    all_trades = result.trades
    if all_trades.empty:
        return [RegimeReport("all", 0, 0.0, result.metrics)]

    exits = pd.to_datetime(all_trades["exit_ts"])
    # regime label: last benchmark bar at or before the exit
    def _label(ts: pd.Timestamp) -> str:
        prior = labels.loc[:ts]
        return str(prior.iloc[-1]) if len(prior) else "warmup"

    all_trades = all_trades.copy()
    all_trades["regime"] = [_label(ts) for ts in exits]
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
) -> dict:
    """The full pre-deployment report: regimes + walk-forward stability."""
    result = run_one(
        "validate", strategy_factory(), data, instruments, cost_model, capital,
        risk=risk_factory() if risk_factory else None,
        universe=universe,
    )
    years = max((result.equity.index[-1] - result.equity.index[0]).days / 365.25, 1e-9)
    regimes = regime_breakdown(
        strategy_factory, data, instruments, benchmark, cost_model, capital,
        risk_factory=risk_factory, universe=universe,
    )
    wf = walk_forward(
        strategy_factory, data, instruments, train_slice, test_slice, cost_model, capital,
        risk_factory=risk_factory, universe=universe,
    )
    return {
        "overall": result.metrics.as_dict(),
        "selection_score": round(selection_score(result.metrics, years, capital), 4),
        "regimes": [r.as_dict() for r in regimes],
        "walk_forward": wf,
        "n_trades": int(result.metrics.n_trades),
        "verdict": _verdict(result.metrics, wf),
    }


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
