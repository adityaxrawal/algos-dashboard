"""ORB performance analytics — deterministic, independently testable money math.

CAGR methodology (approved Q12):
- compound: (final_equity / initial_capital) ** (1/years) - 1
- years = elapsed CALENDAR time of the equity curve / 365.25
- spans < 30 calendar days -> `cagr_pct=None`, `cagr_status="not_meaningful"`
- final equity <= 0 -> `cagr_pct=-100.0`, `cagr_status="blowup"`
No cash flows: capital is fixed at the start (time-weighted). Never fabricated:
every figure derives from the supplied equity curve / trade log.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

SECONDS_PER_YEAR = 365.25 * 86400.0
MIN_CAGR_SPAN_DAYS = 30


def cagr(equity: pd.Series, starting_capital: float) -> tuple[float | None, str]:
    """(cagr_pct, status). status: 'ok' | 'not_meaningful' | 'blowup'."""
    if equity.empty or starting_capital <= 0:
        return None, "not_meaningful"
    final = float(equity.iloc[-1])
    span = pd.Timestamp(equity.index[-1]) - pd.Timestamp(equity.index[0])
    if span < pd.Timedelta(days=MIN_CAGR_SPAN_DAYS):
        return None, "not_meaningful"
    if final <= 0:
        return -100.0, "blowup"
    years = span.total_seconds() / SECONDS_PER_YEAR
    value = (final / starting_capital) ** (1.0 / years) - 1.0
    return float(value * 100.0), "ok"


def drawdown_stats(equity: pd.Series, starting_capital: float) -> dict:
    """Max drawdown %/INR from the equity curve with the starting capital as base."""
    if equity.empty:
        return {"max_drawdown_pct": 0.0, "max_drawdown_inr": 0.0}
    series = equity.astype(float)
    if starting_capital > 0 and float(series.iloc[0]) != float(starting_capital):
        base = pd.Series([float(starting_capital)], index=[series.index[0] - pd.Timedelta(nanoseconds=1)])
        series = pd.concat([base, series])
    peak = series.cummax()
    dd = series - peak
    return {
        "max_drawdown_pct": float((dd / peak).min() * 100.0),
        "max_drawdown_inr": float(dd.min()),
    }


def trade_stats(trades: pd.DataFrame) -> dict:
    """Win rate / PF / expectancy / payoff / streaks on round-turn trades."""
    if trades is None or trades.empty:
        return {
            "n_trades": 0, "win_rate_pct": 0.0, "profit_factor": 0.0,
            "expectancy_inr": 0.0, "avg_win_inr": 0.0, "avg_loss_inr": 0.0,
            "payoff_ratio": 0.0, "gross_profit_inr": 0.0, "gross_loss_inr": 0.0,
            "best_trade_inr": 0.0, "worst_trade_inr": 0.0,
            "max_consec_wins": 0, "max_consec_losses": 0,
        }
    pnls = trades["net_pnl"].astype(float)
    wins = pnls[pnls > 0]
    losses = pnls[pnls <= 0]
    gross_win = float(wins.sum())
    gross_loss = float(-losses.sum())
    avg_win = float(wins.mean()) if len(wins) else 0.0
    avg_loss = float(losses.mean()) if len(losses) else 0.0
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
    return {
        "n_trades": int(len(trades)),
        "win_rate_pct": float(len(wins) / len(trades) * 100.0),
        "profit_factor": (gross_win / gross_loss) if gross_loss > 0 else (float("inf") if gross_win > 0 else 0.0),
        "expectancy_inr": float(pnls.mean()),
        "avg_win_inr": avg_win,
        "avg_loss_inr": avg_loss,
        "payoff_ratio": (avg_win / abs(avg_loss)) if avg_loss < 0 else (float("inf") if avg_win > 0 else 0.0),
        "gross_profit_inr": gross_win,
        "gross_loss_inr": gross_loss,
        "best_trade_inr": float(pnls.max()),
        "worst_trade_inr": float(pnls.min()),
        "max_consec_wins": max_w,
        "max_consec_losses": max_l,
    }


def r_multiples(trades: pd.DataFrame) -> list[float]:
    """Realized R per trade = net_pnl / (init_risk_per_unit x qty)."""
    out: list[float] = []
    if trades is None or trades.empty:
        return out
    if not {"meta_init_risk", "quantity", "net_pnl"}.issubset(trades.columns):
        return out
    for _, row in trades.iterrows():
        init_risk = float(row.get("meta_init_risk") or 0.0)
        qty = float(row.get("quantity") or 0.0)
        denom = init_risk * qty
        out.append(float(row["net_pnl"]) / denom if denom > 0 else 0.0)
    return out


def period_breakdowns(trades: pd.DataFrame, equity: pd.Series, starting_capital: float) -> dict:
    """Daily / monthly / yearly performance tables + monthly return matrix."""
    empty = {"by_day": [], "by_month": [], "by_year": [], "monthly_returns": []}
    if trades is None or trades.empty:
        return empty
    work = trades.copy()
    exit_ts = pd.to_datetime(work["exit_ts"])
    if getattr(exit_ts.dt, "tz", None) is not None:
        exit_ts = exit_ts.dt.tz_convert("Asia/Kolkata")
    work["_date"] = exit_ts.dt.date
    work["_month"] = exit_ts.dt.strftime("%Y-%m")
    work["_year"] = exit_ts.dt.year.astype(str)

    def _rows(col: str) -> list[dict]:
        rows = []
        for key, sub in work.groupby(col, sort=True):
            pnls = sub["net_pnl"].astype(float)
            rows.append({
                "bucket": str(key),
                "n_trades": int(len(sub)),
                "net_pnl": round(float(pnls.sum()), 2),
                "win_rate_pct": round(float((pnls > 0).mean() * 100.0), 1),
            })
        return rows

    # monthly returns from end-of-month equity (compounded on the curve)
    monthly_returns: list[dict] = []
    if equity is not None and not equity.empty:
        eod = equity.astype(float).resample("1ME").last().dropna()
        prev = starting_capital
        for ts, val in eod.items():
            monthly_returns.append({
                "month": pd.Timestamp(ts).strftime("%Y-%m"),
                "ending_equity": round(float(val), 2),
                "return_pct": round((float(val) / prev - 1.0) * 100.0, 4) if prev > 0 else 0.0,
            })
            prev = float(val)

    return {
        "by_day": _rows("_date"),
        "by_month": _rows("_month"),
        "by_year": _rows("_year"),
        "monthly_returns": monthly_returns,
    }


def daily_risk_metrics(equity: pd.Series, risk_free_annual: float = 0.065) -> dict:
    """Sharpe / Sortino / annualized vol on DAILY equity returns (252 periods).

    Sortino uses the full-sample semi-deviation below the per-period MAR.
    """
    empty = {"sharpe": 0.0, "sortino": 0.0, "annualized_vol_pct": 0.0}
    if equity is None or equity.empty:
        return empty
    eod = equity.astype(float).resample("1D").last().dropna()
    rets = eod.pct_change().dropna()
    if len(rets) < 2:
        return empty
    mar = risk_free_annual / 252.0
    excess = rets - mar
    std = float(rets.std())
    sharpe = float(excess.mean() / std * math.sqrt(252.0)) if std > 0 else 0.0
    downside_sq = np.minimum(0.0, excess.to_numpy(dtype=float)) ** 2
    semi = float(np.sqrt(downside_sq.mean()))
    sortino = float(excess.mean() / semi * math.sqrt(252.0)) if semi > 0 else 0.0
    return {
        "sharpe": round(sharpe, 4),
        "sortino": round(sortino, 4),
        "annualized_vol_pct": round(float(std * math.sqrt(252.0) * 100.0), 4),
    }


def risk_sizing_analytics(trades: pd.DataFrame) -> dict:
    """Per-trade risk budget usage and realized R distribution."""
    rs = r_multiples(trades)
    per_trade = []
    if trades is not None and not trades.empty:
        cols = [c for c in ("tag", "side", "quantity", "meta_init_risk", "meta_risk_inr",
                            "meta_per_unit_risk", "meta_or_width", "net_pnl") if c in trades.columns]
        for _, row in trades[cols].iterrows():
            item = {c: (float(row[c]) if isinstance(row[c], (int, float)) else row[c]) for c in cols}
            init_risk = float(row.get("meta_init_risk") or 0.0)
            qty = float(row.get("quantity") or 0.0)
            denom = init_risk * qty
            item["realized_r"] = float(row["net_pnl"]) / denom if denom > 0 else 0.0
            per_trade.append(item)
    return {
        "per_trade": per_trade,
        "avg_realized_r": round(float(sum(rs) / len(rs)), 4) if rs else 0.0,
        "total_realized_r": round(float(sum(rs)), 4) if rs else 0.0,
    }


def compute_report(
    equity: pd.Series,
    trades: pd.DataFrame,
    starting_capital: float,
    *,
    skip_counts: dict | None = None,
    is_modelled: bool = False,
) -> dict:
    """Full ORB analytics report (single dict served to the dashboard)."""
    equity = equity.dropna() if equity is not None else pd.Series(dtype="float64")
    trades = trades if trades is not None else pd.DataFrame()
    cagr_pct, cagr_status = cagr(equity, starting_capital)
    dd = drawdown_stats(equity, starting_capital)
    stats = trade_stats(trades)
    final_equity = float(equity.iloc[-1]) if not equity.empty else float(starting_capital)
    total_pnl = final_equity - float(starting_capital)
    total_costs = float(trades["costs"].sum()) if not trades.empty and "costs" in trades.columns else 0.0
    turnover = 0.0
    if not trades.empty and {"entry_price", "exit_price", "quantity"}.issubset(trades.columns):
        turnover = float(
            ((trades["entry_price"].astype(float) + trades["exit_price"].astype(float))
             * trades["quantity"].astype(float)).sum()
        )
    profit_factor = stats["profit_factor"]
    return {
        "starting_capital": float(starting_capital),
        "final_equity": round(final_equity, 2),
        "absolute_pnl_inr": round(total_pnl, 2),
        "total_return_pct": round((final_equity / starting_capital - 1.0) * 100.0, 4) if starting_capital > 0 else 0.0,
        "noncompounded_return_pct": round((final_equity / starting_capital - 1.0) * 100.0, 4) if starting_capital > 0 else 0.0,
        "cagr_pct": (round(cagr_pct, 4) if cagr_pct is not None else None),
        "cagr_status": cagr_status,
        **daily_risk_metrics(equity),
        **dd,
        **{k: (round(v, 4) if isinstance(v, float) and math.isfinite(v) else v) for k, v in stats.items()},
        "profit_factor": (round(profit_factor, 4) if isinstance(profit_factor, float) and math.isfinite(profit_factor) else profit_factor),
        "total_costs_inr": round(total_costs, 2),
        "turnover_inr": round(turnover, 2),
        "cost_drag_pct": round(total_costs / starting_capital * 100.0, 4) if starting_capital > 0 else 0.0,
        **period_breakdowns(trades, equity, starting_capital),
        "risk_sizing": risk_sizing_analytics(trades),
        "skipped_trades": dict(skip_counts or {}),
        "is_modelled": bool(is_modelled),
    }
