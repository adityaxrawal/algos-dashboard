"""Performance metrics for backtest results.

Sharpe/Sortino are computed on **daily** returns regardless of the bar
timeframe: intraday equity curves are resampled to end-of-day equity first,
so a 5-minute strategy is directly comparable to a daily one. Sortino uses the
standard full-sample semi-deviation below the minimum acceptable return (MAR),
not the sample std of the negative returns only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

TRADING_DAYS_PER_YEAR = 252
DEFAULT_RISK_FREE_ANNUAL = 0.065  # ~Indian 91-day T-bill yield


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
    calmar_ratio: float = 0.0
    annualized_vol_pct: float = 0.0
    avg_win_inr: float = 0.0
    avg_loss_inr: float = 0.0
    payoff_ratio: float = 0.0
    recovery_factor: float = 0.0
    max_consec_wins: int = 0
    max_consec_losses: int = 0
    total_costs_inr: float = 0.0
    alpha_annual_pct: float | None = None
    beta: float | None = None
    max_drawdown_duration_days: int = 0
    turnover_inr: float = 0.0
    cost_drag_pct: float = 0.0
    max_single_trade_profit_pct: float = 0.0
    max_single_day_profit_pct: float = 0.0
    best_trade_inr: float = 0.0
    worst_trade_inr: float = 0.0

    def as_dict(self) -> dict:
        return {
            k: (round(v, 4) if isinstance(v, float) and math.isfinite(v) else v)
            for k, v in self.__dict__.items()
        }


def max_drawdown(equity: pd.Series, starting_capital: float | None = None) -> tuple[float, float]:
    """Return (max drawdown %, max drawdown in INR)."""
    if equity.empty:
        return 0.0, 0.0
    if starting_capital is not None and starting_capital > 0 and float(equity.iloc[0]) != float(starting_capital):
        base = pd.Series([float(starting_capital)], index=[equity.index[0] - pd.Timedelta(nanoseconds=1)])
        series = pd.concat([base, equity.astype(float)])
    else:
        series = equity.astype(float)
    peak = series.cummax()
    dd = series - peak
    dd_pct = (dd / peak).replace([np.inf, -np.inf], 0.0).fillna(0.0)
    return float(dd_pct.min() * 100), float(dd.min())


def max_drawdown_duration_days(equity: pd.Series, starting_capital: float | None = None) -> int:
    """Longest underwater drawdown duration in calendar days from peak to recovery (or end)."""
    if equity.empty:
        return 0
    if starting_capital is not None and starting_capital > 0 and float(equity.iloc[0]) != float(starting_capital):
        base = pd.Series([float(starting_capital)], index=[equity.index[0] - pd.Timedelta(nanoseconds=1)])
        series = pd.concat([base, equity.astype(float)])
    else:
        series = equity.astype(float)
    peak_val = float(series.iloc[0])
    peak_ts = pd.Timestamp(series.index[0])
    max_days = 0
    in_dd = False
    for ts, val in zip(series.index, series.to_numpy(dtype=float)):
        ts_p = pd.Timestamp(ts)
        if val >= peak_val:
            if in_dd:
                max_days = max(max_days, int((ts_p - peak_ts).total_seconds() // 86400))
            peak_val = float(val)
            peak_ts = ts_p
            in_dd = False
        else:
            in_dd = True
            max_days = max(max_days, int((ts_p - peak_ts).total_seconds() // 86400))
    return max_days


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


def daily_returns(equity: pd.Series, starting_capital: float | None = None) -> pd.Series:
    """Standardized daily returns: end-of-day equity, pct_change.

    If `starting_capital` is given and Day 0's closing equity already differs
    from `starting_capital`, Day 0's return vs `starting_capital` is included.
    """
    eod = equity.resample("1D").last().dropna()
    if eod.empty:
        return pd.Series(dtype="float64")
    rets = eod.pct_change().dropna()
    if starting_capital is not None and starting_capital > 0 and not math.isclose(
        float(eod.iloc[0]), float(starting_capital), rel_tol=1e-12, abs_tol=1e-12
    ):
        day0_ret = pd.Series([float(eod.iloc[0]) / float(starting_capital) - 1.0], index=[eod.index[0]])
        rets = pd.concat([day0_ret, rets])
    return rets


def _streaks(pnls: pd.Series) -> tuple[int, int]:
    max_w = max_l = cur_w = cur_l = 0
    for val in pnls:
        if val > 0:
            cur_w += 1
            cur_l = 0
            max_w = max(max_w, cur_w)
        else:
            cur_l += 1
            cur_w = 0
            max_l = max(max_l, cur_l)
    return max_w, max_l


def compute_metrics(
    equity: pd.Series,
    trades: pd.DataFrame,
    starting_capital: float,
    risk_free_annual: float = DEFAULT_RISK_FREE_ANNUAL,
    invested: pd.Series | None = None,
    benchmark_equity: pd.Series | None = None,
    fills: pd.DataFrame | None = None,
) -> Metrics:
    """Compute headline metrics from an equity curve and a round-turn trade log.

    `risk_free_annual` defaults to the Indian 91-day T-bill proxy (6.5%).
    `invested` (optional): per-bar capital tied in positions for true capital utilization.
    `benchmark_equity` (optional): benchmark curve for daily CAPM alpha/beta.
    """
    equity = equity.dropna()
    if equity.empty:
        return Metrics(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)

    # risk-adjusted metrics standardized to daily returns (any timeframe)
    daily = daily_returns(equity, starting_capital=starting_capital)
    mar_daily = risk_free_annual / TRADING_DAYS_PER_YEAR
    ann_vol = float(daily.std() * np.sqrt(TRADING_DAYS_PER_YEAR) * 100) if len(daily) >= 2 else 0.0

    span = equity.index[-1] - equity.index[0]
    years = span.total_seconds() / (365.25 * 86400.0)
    total_return = equity.iloc[-1] / starting_capital - 1.0 if starting_capital > 0 else 0.0
    if starting_capital <= 0 or span < pd.Timedelta(days=30):
        # Short span (<30 calendar days): CAGR annualization is misleading/explosive
        cagr = 0.0
    elif equity.iloc[-1] <= 0:
        # Blowup: equity <= 0 means -100% total return (avoid NaN/RuntimeWarning from negative base power)
        cagr = -1.0
    else:
        cagr = (float(equity.iloc[-1]) / starting_capital) ** (1.0 / years) - 1.0
    dd_pct, dd_inr = max_drawdown(equity, starting_capital=starting_capital)
    dd_dur_days = max_drawdown_duration_days(equity, starting_capital=starting_capital)
    calmar = (float(cagr * 100) / abs(dd_pct)) if abs(dd_pct) > 0 else 0.0
    net_total_inr = float(equity.iloc[-1] - starting_capital)
    recovery = (net_total_inr / abs(dd_inr)) if abs(dd_inr) > 0 else 0.0

    n_trades = len(trades)
    turnover_inr = 0.0
    max_single_trade_pct = 0.0
    max_single_day_pct = 0.0
    best_trade_inr = 0.0
    worst_trade_inr = 0.0
    if fills is not None and not fills.empty and {"price", "quantity"}.issubset(fills.columns):
        turnover_inr = float((fills["price"].astype(float) * fills["quantity"].astype(float)).sum())

    if n_trades > 0:
        wins = trades[trades["net_pnl"] > 0]
        losses = trades[trades["net_pnl"] <= 0]
        win_rate = len(wins) / n_trades * 100
        gross_win = float(wins["net_pnl"].sum())
        gross_loss = float(-losses["net_pnl"].sum())
        profit_factor = (gross_win / gross_loss) if gross_loss > 0 else float("inf") if gross_win > 0 else 0.0
        expectancy = float(trades["net_pnl"].mean())
        best_trade_inr = float(trades["net_pnl"].max())
        worst_trade_inr = float(trades["net_pnl"].min())
        avg_win = float(wins["net_pnl"].mean()) if len(wins) else 0.0
        avg_loss = float(losses["net_pnl"].mean()) if len(losses) else 0.0
        payoff = (avg_win / abs(avg_loss)) if avg_loss < 0 else (float("inf") if avg_win > 0 else 0.0)
        max_w, max_l = _streaks(trades["net_pnl"])
        total_costs = float(trades["costs"].sum()) if "costs" in trades.columns else 0.0
        holding = float(
            ((pd.to_datetime(trades["exit_ts"]) - pd.to_datetime(trades["entry_ts"])).dt.total_seconds() / 86400).mean()
        )
        if turnover_inr == 0.0 and {"entry_price", "exit_price", "quantity"}.issubset(trades.columns):
            turnover_inr = float(
                ((trades["entry_price"].astype(float) + trades["exit_price"].astype(float)) * trades["quantity"].astype(float)).sum()
            )
        if net_total_inr > 0:
            max_trade_pnl = float(trades["net_pnl"].max())
            max_single_trade_pct = max(0.0, max_trade_pnl / net_total_inr * 100.0)
            exit_dates = pd.to_datetime(trades["exit_ts"]).dt.date
            daily_trade_pnl = trades.groupby(exit_dates)["net_pnl"].sum()
            max_day_pnl = float(daily_trade_pnl.max()) if not daily_trade_pnl.empty else 0.0
            max_single_day_pct = max(0.0, max_day_pnl / net_total_inr * 100.0)
    else:
        win_rate = profit_factor = expectancy = holding = avg_win = avg_loss = payoff = total_costs = 0.0
        max_w = max_l = 0
    cost_drag_pct = (total_costs / starting_capital * 100.0) if starting_capital > 0 else 0.0

    # Exposure: true capital utilization when `invested` is supplied; otherwise
    # O(N_bars + N_trades log N_bars) active-interval coverage.
    exposure = 0.0
    if invested is not None and len(equity) > 0:
        aligned = invested.reindex(equity.index).fillna(0.0)
        util = (aligned / equity.replace(0, np.nan)).clip(lower=0.0, upper=1.0).fillna(0.0)
        exposure = float(util.mean() * 100.0)
    elif n_trades > 0 and len(equity) > 0:
        idx = equity.index
        diff = np.zeros(len(idx) + 1, dtype=int)
        for entry_ts, exit_ts in zip(pd.to_datetime(trades["entry_ts"]), pd.to_datetime(trades["exit_ts"])):
            lo = int(idx.searchsorted(entry_ts, side="left"))
            hi = int(idx.searchsorted(exit_ts, side="left"))
            if hi > lo:
                diff[lo] += 1
                diff[hi] -= 1
        active = np.cumsum(diff[:-1]) > 0
        exposure = float(active.mean() * 100.0)

    alpha_ann: float | None = None
    beta_val: float | None = None
    if benchmark_equity is not None and not benchmark_equity.dropna().empty:
        bench_daily = daily_returns(benchmark_equity.dropna())
        p_norm = daily.copy()
        p_norm.index = (
            p_norm.index.tz_convert("Asia/Kolkata").tz_localize(None)
            if getattr(p_norm.index, "tz", None) is not None
            else p_norm.index
        ).normalize()
        b_norm = bench_daily.copy()
        b_norm.index = (
            b_norm.index.tz_convert("Asia/Kolkata").tz_localize(None)
            if getattr(b_norm.index, "tz", None) is not None
            else b_norm.index
        ).normalize()
        joined = pd.concat([p_norm.rename("p"), b_norm.rename("b")], axis=1, sort=True).dropna()
        if len(joined) >= 2:
            var_b = float(joined["b"].var(ddof=1))
            if var_b > 0:
                cov_pb = float(joined["p"].cov(joined["b"]))
                beta_val = cov_pb / var_b
                alpha_daily = (float(joined["p"].mean()) - mar_daily) - beta_val * (float(joined["b"].mean()) - mar_daily)
                alpha_ann = alpha_daily * TRADING_DAYS_PER_YEAR * 100.0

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
        calmar_ratio=float(calmar),
        annualized_vol_pct=ann_vol,
        avg_win_inr=avg_win,
        avg_loss_inr=avg_loss,
        payoff_ratio=float(payoff),
        recovery_factor=float(recovery),
        max_consec_wins=max_w,
        max_consec_losses=max_l,
        total_costs_inr=total_costs,
        alpha_annual_pct=alpha_ann,
        beta=beta_val,
        max_drawdown_duration_days=int(dd_dur_days),
        turnover_inr=float(turnover_inr),
        cost_drag_pct=float(cost_drag_pct),
        max_single_trade_profit_pct=float(max_single_trade_pct),
        max_single_day_profit_pct=float(max_single_day_pct),
        best_trade_inr=float(best_trade_inr),
        worst_trade_inr=float(worst_trade_inr),
    )


def _group_stats(df: pd.DataFrame, col_series: pd.Series) -> list[dict]:
    if df.empty:
        return []
    out: list[dict] = []
    for key, sub in df.groupby(col_series, sort=True):
        pnls = sub["net_pnl"].astype(float)
        wins = pnls[pnls > 0]
        out.append({
            "bucket": str(key),
            "n_trades": len(sub),
            "win_rate_pct": round(float(len(wins) / len(sub) * 100.0), 1),
            "net_pnl": round(float(pnls.sum()), 2),
            "expectancy_inr": round(float(pnls.mean()), 2),
        })
    return out


def extended_trade_analytics(
    trades: pd.DataFrame,
    equity: pd.Series | None = None,
    *,
    expiry_dates: set | None = None,
) -> dict:
    """Monthly/weekday/side/branch/expiry breakdowns and worst 10 trades."""
    if trades is None or trades.empty:
        return {
            "by_month": [],
            "by_weekday": [],
            "by_side": [],
            "by_branch": [],
            "expiry_vs_non_expiry": [],
            "worst_10_trades": [],
        }
    work = trades.copy()
    exit_ts = pd.to_datetime(work["exit_ts"])
    if getattr(exit_ts.dt, "tz", None) is not None:
        exit_ts_ist = exit_ts.dt.tz_convert("Asia/Kolkata")
    else:
        exit_ts_ist = exit_ts
    work["_month"] = exit_ts_ist.dt.strftime("%Y-%m")
    work["_weekday"] = exit_ts_ist.dt.day_name()
    work["_side"] = work["side"].astype(str) if "side" in work.columns else "BUY"
    if "branch" in work.columns:
        work["_branch"] = work["branch"].astype(str)
    else:
        work["_branch"] = np.where(work["_side"] == "SELL", "short", "long")

    exp_set = {pd.Timestamp(d).date() for d in (expiry_dates or set())}
    work["_is_expiry"] = np.where(exit_ts_ist.dt.date.isin(exp_set), "expiry", "non_expiry")

    worst_cols = [c for c in ("symbol", "side", "entry_ts", "exit_ts", "quantity", "entry_price", "exit_price", "costs", "net_pnl", "reason") if c in work.columns]
    worst = (
        work.sort_values("net_pnl", ascending=True)
        .head(10)[worst_cols]
        .copy()
    )
    for c in ("entry_ts", "exit_ts"):
        if c in worst.columns:
            worst[c] = worst[c].astype(str)
    for c in ("entry_price", "exit_price", "costs", "net_pnl"):
        if c in worst.columns:
            worst[c] = worst[c].astype(float).round(2)

    return {
        "by_month": _group_stats(work, work["_month"]),
        "by_weekday": _group_stats(work, work["_weekday"]),
        "by_side": _group_stats(work, work["_side"]),
        "by_branch": _group_stats(work, work["_branch"]),
        "expiry_vs_non_expiry": _group_stats(work, work["_is_expiry"]) if exp_set else [],
        "worst_10_trades": worst.to_dict(orient="records"),
    }


def bootstrap_ci(
    pnls,
    *,
    n_boot: int = 1000,
    seed: int = 42,
) -> dict:
    """95% bootstrap confidence intervals for trade expectancy, profit factor, and win rate."""
    arr = np.asarray(pnls, dtype=float)
    arr = arr[np.isfinite(arr)]
    n = len(arr)
    if n < 2:
        val = float(arr[0]) if n == 1 else 0.0
        return {
            "n_trades": int(n),
            "n_boot": int(n_boot),
            "seed": int(seed),
            "expectancy_ci_95": [round(val, 2), round(val, 2)],
            "profit_factor_ci_95": [0.0, 0.0],
            "win_rate_ci_95": [100.0 if val > 0 else 0.0, 100.0 if val > 0 else 0.0],
        }
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(n_boot, n))
    samples = arr[idx]
    exp_means = samples.mean(axis=1)
    win_rates = (samples > 0).mean(axis=1) * 100.0
    pos = np.where(samples > 0, samples, 0.0).sum(axis=1)
    neg = np.where(samples <= 0, -samples, 0.0).sum(axis=1)
    pf = np.where(neg > 0, pos / np.maximum(neg, 1e-12), np.where(pos > 0, 999.0, 0.0))

    return {
        "n_trades": int(n),
        "n_boot": int(n_boot),
        "seed": int(seed),
        "expectancy_ci_95": [round(float(np.percentile(exp_means, 2.5)), 2), round(float(np.percentile(exp_means, 97.5)), 2)],
        "profit_factor_ci_95": [round(float(np.percentile(pf, 2.5)), 2), round(float(np.percentile(pf, 97.5)), 2)],
        "win_rate_ci_95": [round(float(np.percentile(win_rates, 2.5)), 1), round(float(np.percentile(win_rates, 97.5)), 1)],
    }
