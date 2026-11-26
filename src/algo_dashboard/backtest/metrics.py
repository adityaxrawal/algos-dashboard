"""Performance metrics for backtest results.

Sharpe/Sortino are computed on **daily** returns regardless of the bar
timeframe: intraday equity curves are resampled to end-of-day equity first,
so a 5-minute strategy is directly comparable to a daily one. Sortino uses the
standard full-sample semi-deviation below the minimum acceptable return (MAR),
not the sample std of the negative returns only.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

TRADING_DAYS_PER_YEAR = 252


@dataclass
class Metrics:
    total_return_pct: float
    cagr_pct: float
    sharpe: float
    sortino: float
    max_drawdown_pct: float
    max_drawdown_inr: float
    win_rate_pct: float
    profit_factor: float
    expectancy_inr: float
    n_trades: int
    avg_holding_days: float
    exposure_pct: float

    def as_dict(self) -> dict:
        return {k: round(v, 4) if isinstance(v, float) else v for k, v in self.__dict__.items()}


def max_drawdown(equity: pd.Series) -> tuple[float, float]:
    """Return (max drawdown %, max drawdown in INR)."""
    peak = equity.cummax()
    dd = equity - peak
    dd_pct = (dd / peak).replace([np.inf, -np.inf], 0.0)
    return float(dd_pct.min() * 100), float(dd.min())


def sharpe_ratio(
    returns: pd.Series,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
    mar: float = 0.0,
) -> float:
    """(mean excess return / std of raw returns) * sqrt(periods_per_year).

    `mar` is the per-period minimum acceptable return (annual risk-free rate
    converted by the caller).
    """
    if len(returns) < 2 or returns.std() == 0:
        return 0.0
    excess = returns - mar
    return float(excess.mean() / returns.std() * np.sqrt(periods_per_year))


def sortino_ratio(
    returns: pd.Series,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
    mar: float = 0.0,
) -> float:
    """(mean excess return / downside semi-deviation) * sqrt(periods_per_year).

    Semi-deviation = sqrt( mean( min(0, r - mar)^2 ) ) over ALL periods
    (zero contributions from up-periods included in the denominator's N).
    """
    if len(returns) < 2:
        return 0.0
    excess = returns - mar
    downside_sq = np.minimum(0.0, excess.to_numpy(dtype=float)) ** 2
    semi = float(np.sqrt(downside_sq.mean()))
    if semi == 0:
        return 0.0
    return float(excess.mean() / semi * np.sqrt(periods_per_year))


def daily_returns(equity: pd.Series) -> pd.Series:
    """Standardized daily returns: end-of-day equity, pct_change."""
    eod = equity.resample("1D").last().dropna()
    return eod.pct_change().dropna()


def compute_metrics(
    equity: pd.Series,
    trades: pd.DataFrame,
    starting_capital: float,
    risk_free_annual: float = 0.0,
) -> Metrics:
    """Compute headline metrics from an equity curve and a round-turn trade log.

    `risk_free_annual` is the annual risk-free/MAR rate (e.g. 0.065 for the
    Indian 91-day T-bill). Default 0 keeps results self-comparable; pass the
    current T-bill yield for absolute Sharpe/Sortino figures.

    trades columns expected: symbol, net_pnl, entry_ts, exit_ts, quantity, entry_price.
    """
    equity = equity.dropna()
    if equity.empty:
        return Metrics(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)

    # risk-adjusted metrics standardized to daily returns (any timeframe)
    daily = daily_returns(equity)
    mar_daily = risk_free_annual / TRADING_DAYS_PER_YEAR

    days = (equity.index[-1] - equity.index[0]).days
    years = days / 365.25
    total_return = equity.iloc[-1] / starting_capital - 1.0
    if starting_capital > 0 and years >= 1 / 365:
        cagr = (equity.iloc[-1] / starting_capital) ** (1 / years) - 1.0
    else:
        # sub-day span: CAGR is not meaningful (and would overflow)
        cagr = 0.0
    dd_pct, dd_inr = max_drawdown(equity)

    n_trades = len(trades)
    if n_trades > 0:
        wins = trades[trades["net_pnl"] > 0]
        losses = trades[trades["net_pnl"] <= 0]
        win_rate = len(wins) / n_trades * 100
        gross_win = wins["net_pnl"].sum()
        gross_loss = -losses["net_pnl"].sum()
        profit_factor = (gross_win / gross_loss) if gross_loss > 0 else float("inf") if gross_win > 0 else 0.0
        expectancy = trades["net_pnl"].mean()
        holding = (
            (pd.to_datetime(trades["exit_ts"]) - pd.to_datetime(trades["entry_ts"])).dt.total_seconds() / 86400
        ).mean()
    else:
        win_rate = profit_factor = expectancy = holding = 0.0

    # Exposure: fraction of bars where any position was open (approx via trades windows)
    exposure = 0.0
    if n_trades > 0 and len(equity) > 0:
        covered = set()
        for _, t in trades.iterrows():
            window = equity.loc[t["entry_ts"] : t["exit_ts"]]
            covered.update(window.index)
        exposure = len(covered) / len(equity) * 100

    return Metrics(
        total_return_pct=float(total_return * 100),
        cagr_pct=float(cagr * 100),
        sharpe=sharpe_ratio(daily, mar=mar_daily),
        sortino=sortino_ratio(daily, mar=mar_daily),
        max_drawdown_pct=dd_pct,
        max_drawdown_inr=dd_inr,
        win_rate_pct=float(win_rate),
        profit_factor=float(profit_factor),
        expectancy_inr=float(expectancy),
        n_trades=int(n_trades),
        avg_holding_days=float(holding),
        exposure_pct=float(exposure),
    )
