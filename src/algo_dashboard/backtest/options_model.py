"""Black-Scholes modelled option bars (strictly labelled `MODELLED` and excluded from deploy gate).

Per Master Build Prompt §3 & §16:
- If Dhan `/charts/rollingoption` cannot supply historical option premiums for a date range,
  strategies never synthesize premiums silently.
- Any Black-Scholes modelled option series produced here carries `is_modelled=True`,
  `label="MODELLED"`, `gate_eligible=False`, and is rejected by `evaluate_deployment_gate()`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

_INV_SQRT2 = 1.0 / math.sqrt(2.0)


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x * _INV_SQRT2))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def bs_price(
    spot: float,
    strike: float,
    t_years: float,
    rate: float,
    sigma: float,
    option_type: str = "CE",
) -> float:
    """European Black-Scholes option price (call='CE', put='PE')."""
    if spot <= 0 or strike <= 0:
        return 0.0
    is_call = option_type.upper() in ("CE", "CALL", "C")
    if t_years <= 0 or sigma <= 0:
        intrinsic = max(spot - strike, 0.0) if is_call else max(strike - spot, 0.0)
        return float(intrinsic)
    sqrt_t = math.sqrt(t_years)
    d1 = (math.log(spot / strike) + (rate + 0.5 * sigma * sigma) * t_years) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    disc = math.exp(-rate * t_years)
    if is_call:
        return float(max(spot * _norm_cdf(d1) - strike * disc * _norm_cdf(d2), 0.0))
    return float(max(strike * disc * _norm_cdf(-d2) - spot * _norm_cdf(-d1), 0.0))


IV_LO, IV_HI = 0.01, 5.0  # 1% .. 500% annualised: outside this the quote is not a usable price for a vol


def implied_vol(
    price: float,
    spot: float,
    strike: float,
    t_years: float,
    rate: float,
    option_type: str = "CE",
    tol: float = 1e-6,
) -> float | None:
    """Black-Scholes implied volatility by bisection (price is monotone in sigma). `None` when the price is at/below the
    discounted intrinsic floor or above the IV_HI price, when inputs are degenerate, or at expiry — callers then fall
    back to an assumed sigma and say so."""
    if price <= 0 or spot <= 0 or strike <= 0 or t_years <= 0:
        return None
    lo_p = bs_price(spot, strike, t_years, rate, IV_LO, option_type)
    hi_p = bs_price(spot, strike, t_years, rate, IV_HI, option_type)
    if not (lo_p < price < hi_p):
        return None
    lo, hi = IV_LO, IV_HI
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if bs_price(spot, strike, t_years, rate, mid, option_type) < price:
            lo = mid
        else:
            hi = mid
        if hi - lo < tol:
            break
    return 0.5 * (lo + hi)


def bs_greeks(
    spot: float,
    strike: float,
    t_years: float,
    rate: float,
    sigma: float,
    option_type: str = "CE",
) -> dict[str, float]:
    """Compute price + Black-Scholes delta, gamma, annualized theta, and vega (per 1% IV)."""
    is_call = option_type.upper() in ("CE", "CALL", "C")
    price = bs_price(spot, strike, t_years, rate, sigma, option_type)
    if spot <= 0 or strike <= 0 or t_years <= 0 or sigma <= 0:
        delta = (1.0 if spot > strike else 0.0) if is_call else (-1.0 if spot < strike else 0.0)
        return {"price": price, "delta": delta, "gamma": 0.0, "theta_day": 0.0, "vega_1pct": 0.0}
    sqrt_t = math.sqrt(t_years)
    d1 = (math.log(spot / strike) + (rate + 0.5 * sigma * sigma) * t_years) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    pdf = _norm_pdf(d1)
    disc = math.exp(-rate * t_years)
    delta = _norm_cdf(d1) if is_call else (_norm_cdf(d1) - 1.0)
    gamma = pdf / (spot * sigma * sqrt_t)
    if is_call:
        theta_ann = -(spot * pdf * sigma) / (2.0 * sqrt_t) - rate * strike * disc * _norm_cdf(d2)
    else:
        theta_ann = -(spot * pdf * sigma) / (2.0 * sqrt_t) + rate * strike * disc * _norm_cdf(-d2)
    vega_1pct = spot * pdf * sqrt_t / 100.0
    return {
        "price": float(price),
        "delta": float(delta),
        "gamma": float(gamma),
        "theta_day": float(theta_ann / 365.25),
        "vega_1pct": float(vega_1pct),
    }


def strike_step_for(symbol: str) -> int:
    sym = symbol.upper()
    if "BANKNIFTY" in sym or "SENSEX" in sym:
        return 100
    return 50


def atm_strike(spot: float, step: int = 50) -> int:
    return int(round(spot / step) * step)


def next_expiry_date(d: date, symbol: str = "NIFTY", expiry_weekday: int | None = None) -> date:
    """Estimate next expiry weekday (default Thursday=3; NIFTY Tuesday=1 when configured)."""
    target_wd = expiry_weekday if expiry_weekday is not None else 1 if "NIFTY" in symbol.upper() and "BANK" not in symbol.upper() else 3
    days_ahead = (target_wd - d.weekday()) % 7
    return d + timedelta(days=days_ahead)


@dataclass(frozen=True)
class OptionSeriesResult:
    bars: pd.DataFrame
    symbol: str
    option_type: str
    label: str = "MODELLED"
    is_modelled: bool = True
    gate_eligible: bool = False
    disclaimer: str = (
        "MODELLED Black-Scholes option premiums computed from underlying spot/futures bars; "
        "NOT historical Dhan option quotes and strictly excluded from deployment gate."
    )


def build_modelled_option_bars(
    underlying_bars: pd.DataFrame,
    symbol: str,
    option_type: str = "CE",
    *,
    step: int | None = None,
    risk_free_rate: float = 0.065,
    iv: float | None = None,
    vol_window: int = 20,
    min_iv: float = 0.12,
    tick_size: float = 0.05,
) -> OptionSeriesResult:
    """Price OHLC option bars via Black-Scholes on daily ATM rolling strikes.

    Every resulting series is tagged `label="MODELLED"`, `is_modelled=True`, `gate_eligible=False`.
    """
    if underlying_bars.empty:
        return OptionSeriesResult(
            bars=underlying_bars.copy(),
            symbol=f"{symbol}-MODELLED-{option_type.upper()}",
            option_type=option_type.upper(),
        )

    opt_type = option_type.upper()
    step_sz = step or strike_step_for(symbol)
    closes = underlying_bars["close"].astype(float)
    opens = underlying_bars["open"].astype(float)
    highs = underlying_bars["high"].astype(float)
    lows = underlying_bars["low"].astype(float)

    # Causal rolling realized volatility proxy annualized if constant IV not supplied
    if iv is not None:
        sigmas = np.full(len(underlying_bars), float(iv), dtype=float)
    else:
        log_ret = np.log(closes / closes.shift(1)).replace([np.inf, -np.inf], np.nan)
        bars_per_day = max(len(underlying_bars) / max(len(set(underlying_bars.index.date)), 1), 1.0)
        ann_factor = math.sqrt(252.0 * bars_per_day)
        roll_vol = log_ret.rolling(max(vol_window, 5), min_periods=2).std().bfill().fillna(0.01) * ann_factor
        sigmas = np.maximum(roll_vol.to_numpy(dtype=float), min_iv)

    n = len(underlying_bars)
    out_open = np.empty(n, dtype=float)
    out_high = np.empty(n, dtype=float)
    out_low = np.empty(n, dtype=float)
    out_close = np.empty(n, dtype=float)
    strikes = np.empty(n, dtype=int)

    day_strike: dict[date, int] = {}
    day_expiry: dict[date, date] = {}
    is_call = opt_type in ("CE", "CALL", "C")

    def _snap(val: float) -> float:
        return max(round(round(val / tick_size) * tick_size, 2), tick_size)

    for i, ts in enumerate(underlying_bars.index):
        d = ts.date()
        if d not in day_strike:
            day_strike[d] = atm_strike(float(opens.iloc[i]), step=step_sz)
            day_expiry[d] = next_expiry_date(d, symbol)
        k = day_strike[d]
        exp = day_expiry[d]
        strikes[i] = k
        dte = max((exp - d).days, 0) + max(15.5 - (ts.hour + ts.minute / 60.0), 0.25) / 24.0
        t_yr = max(dte / 365.25, 1.0 / (365.25 * 24.0))
        sig = float(sigmas[i])

        p_o = _snap(bs_price(float(opens.iloc[i]), k, t_yr, risk_free_rate, sig, opt_type))
        p_c = _snap(bs_price(float(closes.iloc[i]), k, t_yr, risk_free_rate, sig, opt_type))
        u_h, u_l = float(highs.iloc[i]), float(lows.iloc[i])
        p_hi_u = _snap(bs_price(u_h, k, t_yr, risk_free_rate, sig, opt_type))
        p_lo_u = _snap(bs_price(u_l, k, t_yr, risk_free_rate, sig, opt_type))
        hi = max(p_o, p_c, p_hi_u if is_call else p_lo_u)
        lo = min(p_o, p_c, p_lo_u if is_call else p_hi_u)
        out_open[i] = p_o
        out_high[i] = hi
        out_low[i] = lo
        out_close[i] = p_c

    bars = pd.DataFrame(
        {
            "open": out_open,
            "high": out_high,
            "low": out_low,
            "close": out_close,
            "volume": underlying_bars["volume"].astype(float).to_numpy()
            if "volume" in underlying_bars.columns
            else np.ones(n, dtype=float),
            "strike": strikes,
            "is_modelled": np.ones(n, dtype=bool),
        },
        index=underlying_bars.index,
    )
    return OptionSeriesResult(
        bars=bars,
        symbol=f"{symbol}-MODELLED-{opt_type}",
        option_type=opt_type,
    )
