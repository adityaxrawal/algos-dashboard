"""Indicator helpers on OHLCV DataFrames. No lookahead: all rolling stats use past-only windows."""

from __future__ import annotations

import numpy as np
import pandas as pd


def ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def sma(series: pd.Series, window: int) -> pd.Series:
    return series.rolling(window).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def true_range(frame: pd.DataFrame) -> pd.Series:
    h = frame["high"].to_numpy(dtype=float)
    l = frame["low"].to_numpy(dtype=float)
    c = frame["close"].to_numpy(dtype=float)
    prev_c = np.empty_like(c)
    prev_c[0] = np.nan
    prev_c[1:] = c[:-1]
    tr = np.fmax(h - l, np.fmax(np.abs(h - prev_c), np.abs(l - prev_c)))
    return pd.Series(tr, index=frame.index)


def atr(frame: pd.DataFrame, period: int = 14) -> pd.Series:
    return true_range(frame).ewm(alpha=1 / period, adjust=False).mean()


def adx(frame: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder ADX."""
    up = frame["high"].diff()
    down = -frame["low"].diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=frame.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=frame.index)
    tr = true_range(frame).ewm(alpha=1 / period, adjust=False).mean()
    plus_di = 100 * plus_dm.ewm(alpha=1 / period, adjust=False).mean() / tr
    minus_di = 100 * minus_dm.ewm(alpha=1 / period, adjust=False).mean() / tr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(alpha=1 / period, adjust=False).mean()


def bollinger(close: pd.Series, window: int = 20, num_std: float = 2.0) -> pd.DataFrame:
    mid = sma(close, window)
    std = close.rolling(window).std()
    return pd.DataFrame({"mid": mid, "upper": mid + num_std * std, "lower": mid - num_std * std})


def keltner(frame: pd.DataFrame, window: int = 20, atr_mult: float = 1.5) -> pd.DataFrame:
    """Keltner Channels with EMA(20) midline (classic TTM Squeeze convention).

    A spec of "Keltner (20, 1.5xATR)" does not pin the midline; we use EMA(20) + Wilder ATR to match the
    TTM Squeeze definition.
    """
    mid = ema(frame["close"], window)
    rng = atr(frame, window) * atr_mult
    return pd.DataFrame({"mid": mid, "upper": mid + rng, "lower": mid - rng})


def vwap_session(frame: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Session VWAP and its rolling standard deviation band width (per day).

    Causal (no look-ahead): zero-volume bars fall back to their own typical
    price — never to a later bar's VWAP. The band is the expanding RMS of
    (close - vwap) within each session, computed with vectorized cumsums.
    """
    typical = (frame["high"] + frame["low"] + frame["close"]) / 3.0
    vol = frame["volume"].astype(float)
    groups = pd.Series(frame.index.date, index=frame.index).values

    pv = (typical * vol).groupby(groups).cumsum()
    vv = vol.groupby(groups).cumsum()
    # fillna(typical) is same-row fallback -> strictly causal (vs the old bfill)
    vwap = (pv / vv).fillna(typical)

    dev = (frame["close"] - vwap) ** 2
    cum = dev.groupby(groups).cumsum()
    count = dev.groupby(groups).cumcount() + 1
    band_std = np.sqrt(cum / count)
    return vwap, band_std.fillna(0.0)


def squeeze_on(frame: pd.DataFrame, bb_window: int = 20, bb_std: float = 2.0, kc_window: int = 20, kc_mult: float = 1.5) -> pd.Series:
    """True when Bollinger Bands sit inside Keltner Channels (volatility compression)."""
    bb = bollinger(frame["close"], bb_window, bb_std)
    kc = keltner(frame, kc_window, kc_mult)
    return (bb["upper"] < kc["upper"]) & (bb["lower"] > kc["lower"])


def supertrend(frame: pd.DataFrame, period: int = 10, mult: float = 3.0) -> pd.DataFrame:
    """Supertrend on Wilder ATR (M27.4): columns `supertrend` (the trailing line) and `direction` (+1 up, -1 down).

    hl2 = (high + low) / 2; basic bands hl2 -/+ mult x ATR. The lower band only rises while the previous close stayed above
    it, the upper band only falls while the previous close stayed below it. Direction flips down when the close falls below
    the lower band and up when it rises above the upper band; the line is the lower band in an uptrend, else the upper.
    The first `period - 1` bars are NaN (ATR warm-up); the first valid bar starts up if close >= hl2. Causal."""
    n = len(frame)
    line = np.full(n, np.nan)
    direction = np.full(n, np.nan)
    if n < period:
        return pd.DataFrame({"supertrend": line, "direction": direction}, index=frame.index)
    h = frame["high"].to_numpy(dtype=float)
    l = frame["low"].to_numpy(dtype=float)
    c = frame["close"].to_numpy(dtype=float)
    a = atr(frame, period).to_numpy(dtype=float)
    hl2 = (h + l) / 2.0
    ub_basic, lb_basic = hl2 + mult * a, hl2 - mult * a
    f = period - 1
    ub, lb, d = ub_basic[f], lb_basic[f], 1.0 if c[f] >= hl2[f] else -1.0
    line[f], direction[f] = (lb if d > 0 else ub), d
    for i in range(f + 1, n):
        ub = ub_basic[i] if (ub_basic[i] < ub or c[i - 1] > ub) else ub
        lb = lb_basic[i] if (lb_basic[i] > lb or c[i - 1] < lb) else lb
        if d > 0 and c[i] < lb:
            d = -1.0
        elif d < 0 and c[i] > ub:
            d = 1.0
        line[i], direction[i] = (lb if d > 0 else ub), d
    return pd.DataFrame({"supertrend": line, "direction": direction}, index=frame.index)


def supertrend_session(frame: pd.DataFrame, period: int = 10, mult: float = 3.0) -> pd.DataFrame:
    """Supertrend restarted every session (ATR and bands from that day's bars only; NaN for its first period - 1 bars)."""
    if frame.empty:
        return pd.DataFrame({"supertrend": [], "direction": []}, index=frame.index, dtype=float)
    days = pd.Series(frame.index.date, index=frame.index)
    return pd.concat([supertrend(part, period, mult) for _, part in frame.groupby(days.values, sort=True)]).reindex(frame.index)


def vwap_z(frame: pd.DataFrame, window: int = 20) -> pd.Series:
    """(close - session VWAP) / rolling std of that deviation over the last `window` bars (current bar included; past
    only). NaN until `window` deviations exist or when their std is zero."""
    vwap, _ = vwap_session(frame)
    dev = frame["close"].astype(float) - vwap
    sd = dev.rolling(window, min_periods=window).std(ddof=0)
    return dev / sd.replace(0.0, np.nan)
