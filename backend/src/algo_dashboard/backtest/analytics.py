"""Post-run analytics (M10): rolling risk, benchmark-relative stats, regime attribution, MAE/MFE, cost attribution.

All functions are pure and deterministic. `daily_ret` series are fractional DAILY returns (0.01 = 1 %); Sharpe-style
figures subtract `rf_daily` so they agree with the platform's Sharpe (6.5 % risk-free proxy by default).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from .metrics import DEFAULT_RISK_FREE_ANNUAL, TRADING_DAYS_PER_YEAR

_ANN = math.sqrt(TRADING_DAYS_PER_YEAR)
_RF = DEFAULT_RISK_FREE_ANNUAL / TRADING_DAYS_PER_YEAR
MIN_BENCH_DAYS = 20
CHARGE_KEYS = ("brokerage", "stt", "transaction", "sebi", "ipft", "dp_charge", "gst", "stamp")


def _day_index(s: pd.Series) -> pd.Series:
    """Series re-indexed on tz-naive calendar dates so strategy and benchmark series line up."""
    idx = pd.DatetimeIndex(s.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    out = s.copy()
    out.index = idx.normalize()
    return out[~out.index.duplicated(keep="last")]


def _f(x: Any) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


# ---- rolling ---------------------------------------------------------------------------------


def rolling_metrics(daily_ret: pd.Series, window: int = 63, rf_daily: float = _RF) -> list[dict[str, Any]]:
    """Rolling annualised Sharpe and volatility over `window` days; [] until a full window exists."""
    r = pd.Series(daily_ret, dtype="float64")
    if window < 2 or len(r) < window:
        return []
    mean = r.rolling(window).mean()
    sd = r.rolling(window).std(ddof=1)
    out: list[dict[str, Any]] = []
    for ts, m, s in zip(r.index, mean, sd, strict=True):
        if math.isnan(m) or math.isnan(s):
            continue
        sharpe = ((m - rf_daily) / s * _ANN) if s > 1e-15 else 0.0
        out.append({"ts": pd.Timestamp(ts).isoformat(), "sharpe": float(sharpe), "vol_pct": float(s * _ANN * 100)})
    return out


# ---- benchmark-relative --------------------------------------------------------------------------


def benchmark_relative(strat: pd.Series, bench: pd.Series, rf_daily: float = _RF) -> dict[str, Any] | None:
    both = pd.concat([_day_index(strat), _day_index(bench)], axis=1, join="inner").dropna()
    if len(both) < MIN_BENCH_DAYS:
        return None
    s, b = both.iloc[:, 0].to_numpy(float), both.iloc[:, 1].to_numpy(float)
    var_b = float(np.var(b, ddof=1))
    beta = float(np.cov(s, b, ddof=1)[0, 1] / var_b) if var_b > 1e-18 else None
    alpha = (float(np.mean(s - rf_daily) - beta * np.mean(b - rf_daily)) * TRADING_DAYS_PER_YEAR * 100) if beta is not None else None
    sd_s, sd_b = float(np.std(s, ddof=1)), float(np.sqrt(var_b))
    corr = float(np.corrcoef(s, b)[0, 1]) if sd_s > 1e-15 and sd_b > 1e-15 else None
    active = s - b
    te = float(np.std(active, ddof=1)) * _ANN
    ir = float(np.mean(active) * TRADING_DAYS_PER_YEAR / te) if te > 1e-9 else None
    up, down = b > 0, b < 0
    return {
        "n_days": len(both),
        "beta": beta,
        "alpha_annual_pct": alpha,
        "correlation": corr,
        "tracking_error_pct": te * 100,
        "information_ratio": ir,
        "up_capture": float(np.mean(s[up]) / np.mean(b[up])) if up.any() else None,
        "down_capture": float(np.mean(s[down]) / np.mean(b[down])) if down.any() else None,
    }


# ---- regimes ---------------------------------------------------------------------------------------


def _regime_row(dimension: str, regime: str, r: pd.Series) -> dict[str, Any]:
    sd = float(r.std(ddof=1)) if len(r) > 1 else 0.0
    return {
        "dimension": dimension, "regime": regime, "days": len(r),
        "mean_daily_pct": float(r.mean() * 100),
        "ann_sharpe": float(r.mean() / sd * _ANN) if len(r) >= 5 and sd > 1e-15 else None,
        "total_return_pct": float(((1 + r).prod() - 1) * 100),
        "win_day_pct": float((r > 0).mean() * 100),
    }


def regime_breakdown(strat: pd.Series, bench_close: pd.Series, vol_window: int = 20, trend_window: int = 100) -> list[dict[str, Any]]:
    """Strategy returns grouped by market regime read from the benchmark: trend (above/below its SMA) and
    volatility (rolling vol above/below its own median). Only days where both are defined are classified."""
    close = _day_index(pd.Series(bench_close, dtype="float64")).dropna()
    ret = close.pct_change()
    vol = ret.rolling(vol_window).std(ddof=1)
    sma = close.rolling(trend_window).mean()
    frame = pd.concat([_day_index(strat).rename("s"), close.rename("c"), sma.rename("sma"), vol.rename("vol")], axis=1, join="inner").dropna()
    if frame.empty:
        return []
    bull = frame["c"] > frame["sma"]
    high = frame["vol"] > frame["vol"].median()
    rows: list[dict[str, Any]] = []
    for dim, regimes in (("trend", (("bull", bull), ("bear", ~bull))), ("volatility", (("high_vol", high), ("low_vol", ~high)))):
        for name, mask in regimes:
            if mask.any():
                rows.append(_regime_row(dim, name, frame.loc[mask, "s"]))
    return rows


# ---- MAE / MFE ---------------------------------------------------------------------------------------


def _align(ts: Any, index: pd.DatetimeIndex) -> pd.Timestamp:
    t = pd.Timestamp(ts)
    if index.tz is not None and t.tzinfo is None:
        return t.tz_localize(index.tz)
    if index.tz is None and t.tzinfo is not None:
        return t.tz_localize(None)
    return t


def trade_excursions(trades: pd.DataFrame, bars: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Adds mae_pct / mfe_pct (max adverse / favourable move from entry, % of entry price, over the bars from the
    entry bar to the exit bar inclusive) and capture_pct (realised move as % of the favourable move). NaN when the
    symbol has no bars in the trade's window."""
    out = trades.copy()
    mae, mfe, cap = [], [], []
    for row in trades.to_dict("records"):
        frame = bars.get(str(row["symbol"]))
        entry = float(row["entry_price"])
        res = (np.nan, np.nan, np.nan)
        if frame is not None and len(frame) and entry > 0:
            lo, hi = _align(row["entry_ts"], frame.index), _align(row["exit_ts"], frame.index)
            sel = frame.loc[(frame.index >= lo) & (frame.index <= hi)]
            if len(sel):
                long = str(row["side"]).upper().endswith("BUY")
                hi_p, lo_p = float(sel["high"].max()), float(sel["low"].min())
                adverse = (entry - lo_p) if long else (hi_p - entry)
                favourable = (hi_p - entry) if long else (entry - lo_p)
                realised = ((float(row["exit_price"]) - entry) if long else (entry - float(row["exit_price"]))) / entry * 100
                m_a, m_f = max(adverse, 0.0) / entry * 100, max(favourable, 0.0) / entry * 100
                res = (m_a, m_f, (realised / m_f * 100) if m_f > 0 else np.nan)
        mae.append(res[0])
        mfe.append(res[1])
        cap.append(res[2])
    out["mae_pct"], out["mfe_pct"], out["capture_pct"] = mae, mfe, cap
    return out


def excursion_summary(ex: pd.DataFrame) -> dict[str, Any]:
    if ex is None or ex.empty or "mae_pct" not in ex:
        return {"n_trades": 0, "median_mae_pct": None, "median_mfe_pct": None, "median_capture_pct": None, "winners_mae_p90_pct": None}
    ok = ex[ex["mae_pct"].notna()]
    if ok.empty:
        return {"n_trades": 0, "median_mae_pct": None, "median_mfe_pct": None, "median_capture_pct": None, "winners_mae_p90_pct": None}
    winners = ok[ok["net_pnl"] > 0] if "net_pnl" in ok else ok.iloc[0:0]
    cap = ok["capture_pct"].dropna()
    return {
        "n_trades": len(ok),
        "median_mae_pct": _f(ok["mae_pct"].median()),
        "median_mfe_pct": _f(ok["mfe_pct"].median()),
        "median_capture_pct": _f(cap.median()) if len(cap) else None,  # median: tiny favourable moves make the mean explode
        # how far winners went against you before working: a stop tighter than this would have cut 90 % of them
        "winners_mae_p90_pct": _f(np.percentile(winners["mae_pct"], 90)) if len(winners) else None,
    }


# ---- cost attribution -----------------------------------------------------------------------------------


def expected_shortfall_95(daily_returns: pd.Series) -> float | None:
    """Historical 95% Expected Shortfall (CVaR) of daily returns, returned as positive % loss."""
    clean = daily_returns.dropna()
    if len(clean) == 0:
        return None
    q05 = float(np.percentile(clean, 5))
    tail = clean[clean <= q05]
    if len(tail) == 0:
        return None
    return round(max(0.0, -float(tail.mean()) * 100.0), 4)


def _dec_money(v: float) -> str:
    from decimal import Decimal

    return f"{Decimal(str(v)):.2f}"


def cost_attribution(fills: pd.DataFrame, trades: pd.DataFrame) -> dict[str, Any]:
    """Frictionless P&L -> slippage -> charges -> net. `ideal_pnl` needs fills that recorded their reference price."""
    by_type = {k: _dec_money(float(fills[k].sum())) for k in CHARGE_KEYS if k in fills.columns}
    charges = float(fills["costs"].sum()) if "costs" in fills.columns else float(sum(float(v) for v in by_type.values()))
    gross = float(trades["gross_pnl"].sum()) if "gross_pnl" in trades.columns and len(trades) else 0.0
    net = float(trades["net_pnl"].sum()) if "net_pnl" in trades.columns and len(trades) else 0.0
    slippage = None
    if {"ref_price", "price", "quantity", "side"} <= set(fills.columns) and fills["ref_price"].notna().any():
        f = fills[fills["ref_price"].notna()]
        sign = np.where(f["side"].astype(str).str.upper().str.endswith("BUY"), 1.0, -1.0)
        slippage = float((sign * (f["price"] - f["ref_price"]) * f["quantity"]).sum())
    ideal = (gross + slippage) if slippage is not None else None
    friction = ((slippage + charges) / abs(ideal) * 100) if (ideal is not None and abs(ideal) > 1e-9) else None
    return {
        "gross_pnl": _dec_money(gross), "net_pnl": _dec_money(net), "charges_total": _dec_money(charges), "charges_by_type": by_type,
        "slippage_cost": _dec_money(slippage) if slippage is not None else None,
        "ideal_pnl": _dec_money(ideal) if ideal is not None else None,
        "friction_pct_of_ideal": friction,
        "n_fills": len(fills),
    }
