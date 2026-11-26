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


def atr(frame: pd.DataFrame, period: int = 14) -> pd.Series:
    prev_close = frame["close"].shift(1)
    tr = pd.concat(
        [
            frame["high"] - frame["low"],
            (frame["high"] - prev_close).abs(),
            (frame["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()


def true_range(frame: pd.DataFrame) -> pd.Series:
    prev_close = frame["close"].shift(1)
    return pd.concat(
        [
            frame["high"] - frame["low"],
            (frame["high"] - prev_close).abs(),
            (frame["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)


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

    docs/02-strategies.md specifies "Keltner (20, 1.5xATR)" without pinning the
    midline; we use EMA(20) + Wilder ATR to match the TTM Squeeze definition.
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


def rolling_rank(series: pd.Series, window: int) -> pd.Series:
    """Cross-sectional-style percentile rank over a rolling window (0..1)."""
    return series.rolling(window).apply(lambda s: s.rank(pct=True).iloc[-1], raw=False)
