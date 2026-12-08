"""Synthetic index + option chain for plugin contract and golden tests (M28). Never used on research data.

The chain looks like Dhan's rolling-option cache: contracts are fixed-strike symbols that have a bar only while their
strike is inside ATM ± `offsets` at that bar, and every bar carries `spot`, `iv` and `strike`. Premiums are Black-Scholes
(zero rate) at the bar's index open/high/low/close, so a hand check needs only the index path and the formula.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from ...backtest.options_model import bs_price
from ...data.fno_reference import format_option_symbol
from ...types import Instrument, Segment

IST = "Asia/Kolkata"
_CLOSE = time(15, 30)


def index_bars(days: list[date] | pd.DatetimeIndex, closes: list[list[float]] | None = None, *, minutes: int = 5,
               bars_per_day: int = 75, start: float = 22_000.0, seed: int = 0, vol: float = 0.0012,
               overnight_gap: float = 0.0) -> pd.DataFrame:
    """Index OHLC bars from 09:15, one list of closes per day (open = previous close, high/low = +/- 0.02 %) or a seeded
    random walk. Volume 0, as Dhan's index bars."""
    rng = np.random.default_rng(seed)
    rows, stamps, last = [], [], start
    for i, d in enumerate(pd.DatetimeIndex(days).date if not isinstance(days, list) else days):
        if i and overnight_gap and closes is None:
            last *= float(np.exp(rng.normal(0, overnight_gap)))  # the day opens away from yesterday's close
        day_closes = closes[i] if closes is not None else list(last * np.exp(np.cumsum(rng.normal(0, vol, bars_per_day))))
        for j, c in enumerate(day_closes):
            o = last
            rows.append((o, max(o, c) * 1.0002, min(o, c) * 0.9998, c, 0.0))
            stamps.append(pd.Timestamp(datetime.combine(d, time(9, 15)) + timedelta(minutes=minutes * j), tz=IST))
            last = c
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=pd.DatetimeIndex(stamps))


def weekly_expiry(d: date, weekday: int = 3) -> date:
    return d + timedelta(days=(weekday - d.weekday()) % 7)


def _years(ts: pd.Timestamp, expiry: date) -> float:
    end = pd.Timestamp(datetime.combine(expiry, _CLOSE), tz=IST)
    return max((end - ts).total_seconds() / (365 * 86_400), 1e-6)


def option_chain(index: pd.DataFrame, underlying: str = "NIFTY", *, step: int = 50, offsets: int = 10, lot: int = 75,
                 iv: float = 14.0, expiry_weekday: int = 3, expiries_ahead: int = 2,
                 premium_round: float = 0.05) -> tuple[dict[str, Instrument], dict[str, pd.DataFrame]]:
    """Instruments and bars of every CE/PE strike within ATM ± offsets at each index bar, for the next `expiries_ahead`
    weekly expiries on or after each day."""
    rows: dict[str, list] = {}
    meta: dict[str, tuple[date, float, str]] = {}
    sigma = iv / 100.0
    for ts, bar in index.iterrows():
        first = weekly_expiry(ts.date(), expiry_weekday)
        exps = [first + timedelta(days=7 * k) for k in range(expiries_ahead)]
        atm = round(bar["close"] / step) * step
        for e in exps:
            t = _years(ts, e)
            for k in range(-offsets, offsets + 1):
                strike = float(atm + k * step)
                for typ in ("CE", "PE"):
                    px = {c: bs_price(float(bar[c]), strike, t, 0.0, sigma, typ) for c in ("open", "high", "low", "close")}
                    o, c = px["open"], px["close"]
                    hi, lo = max(px.values()), min(px.values())
                    r = lambda v: max(round(round(v / premium_round) * premium_round, 2), premium_round)
                    sym = format_option_symbol(underlying, e, strike, typ)
                    meta[sym] = (e, strike, typ)
                    rows.setdefault(sym, []).append((ts, r(o), r(hi), r(lo), r(c), 1000.0, 10_000.0, iv, float(bar["close"]), strike))
    insts, frames = {}, {}
    for sym, rs in rows.items():
        e, _, _ = meta[sym]
        insts[sym] = Instrument("", sym, Segment.NSE_FNO, "OPTIDX", lot_size=lot, underlying=underlying.upper(), expiry=e)
        df = pd.DataFrame(rs, columns=["ts", "open", "high", "low", "close", "volume", "oi", "iv", "spot", "strike"]).set_index("ts")
        df.index.name = "timestamp"
        frames[sym] = df
    return insts, frames


def index_instrument(underlying: str = "NIFTY", security_id: str = "13") -> Instrument:
    return Instrument(security_id, underlying.upper(), Segment.IDX_I, "INDEX", lot_size=1)


def index_with_chain(days: list[date], closes: list[list[float]] | None = None, *, underlying: str = "NIFTY", seed: int = 0,
                     overnight_gap: float = 0.0, **chain_kw) -> tuple[dict[str, Instrument], dict[str, pd.DataFrame]]:
    """The index (signal) plus its option chain, ready for BacktestEngine(instruments).run(strategy, data)."""
    idx = index_bars(days, closes, seed=seed, overnight_gap=overnight_gap)
    insts, frames = option_chain(idx, underlying, **chain_kw)
    return {underlying.upper(): index_instrument(underlying), **insts}, {underlying.upper(): idx, **frames}


def daily_index(closes: list[float] | None = None, *, start: str = "2024-01-01", periods: int = 300, seed: int = 0,
                vol: float = 0.01, drift: float = 0.0, base: float = 22000.0) -> pd.DataFrame:
    """Daily index bars stamped at IST midnight (like the daily BarStore). `closes` given = exact closes; open = the
    previous close, high/low = max/min(open, close) -/+ 0.2 %."""
    days = pd.bdate_range(start, periods=len(closes) if closes is not None else periods)
    if closes is None:
        rng = np.random.default_rng(seed)
        closes = list(base * np.exp(np.cumsum(rng.normal(drift, vol, len(days)))))
    c = np.asarray(closes, dtype=float)
    o = np.concatenate([[c[0]], c[:-1]])
    idx = pd.DatetimeIndex(days).tz_localize("Asia/Kolkata")
    df = pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.002, "low": np.minimum(o, c) * 0.998, "close": c,
                       "volume": 0.0}, index=idx)
    df.index.name = "timestamp"
    return df


def last_thursday(year: int, month: int) -> date:
    d = (pd.Timestamp(year=year, month=month, day=1) + pd.offsets.MonthEnd(0)).date()
    while d.weekday() != 3:
        d -= pd.Timedelta(days=1)
    return d


def futures_chain(index: pd.DataFrame, underlying: str = "NIFTY", *, lot: int = 75, premium: float = 0.0,
                  months_listed: int = 3, margin_pct: float = 0.12) -> tuple[dict[str, Instrument], dict[str, pd.DataFrame]]:
    """Monthly index futures (last Thursday) copying the index bars + `premium` points, each listed for the
    `months_listed` months up to and including its expiry, as in NSE's F&O bhavcopy."""
    from ...data.fno_reference import format_future_symbol

    days = index.index
    first, last = days[0].date(), days[-1].date()
    insts: dict[str, Instrument] = {}
    frames: dict[str, pd.DataFrame] = {}
    end = (pd.Timestamp(last) + pd.DateOffset(months=months_listed)).date()
    for per in pd.period_range(first, end, freq="M"):
        e = last_thursday(per.year, per.month)
        listed_from = (pd.Timestamp(e) - pd.DateOffset(months=months_listed)).date()
        mask = (days.date > listed_from) & (days.date <= e)
        if mask.any():
            sym = format_future_symbol(underlying, e)
            f = index.loc[mask, ["open", "high", "low", "close", "volume"]].copy()
            f[["open", "high", "low", "close"]] += premium
            insts[sym] = Instrument("", sym, Segment.NSE_FNO, "FUTIDX", lot_size=lot, underlying=underlying.upper(), expiry=e,
                                    margin_pct=margin_pct)
            frames[sym] = f
    return insts, frames


def stock_bars(symbols: list[str], days: int = 22, *, seed: int = 0, start: str = "2025-01-01", base: float = 1000.0,
               vol: float = 0.003, volume: float = 50_000.0, in_play: float = 4.0, drift: float = 0.0006,
               overnight_gap: float = 0.004) -> tuple[dict[str, Instrument], dict[str, pd.DataFrame]]:
    """5-min NSE_EQ stock bars (09:15-15:25) with volume: a seeded random walk per symbol. On each day one symbol is "in
    play": its opening bars trade `in_play` x the usual volume and it trends (signed `drift` per bar) for the day."""
    rng = np.random.default_rng(seed)
    sessions = [d.date() for d in pd.bdate_range(start, periods=days)]
    insts: dict[str, Instrument] = {}
    frames: dict[str, pd.DataFrame] = {}
    hot = {d: symbols[int(rng.integers(len(symbols)))] for d in sessions}
    sign = {d: float(rng.choice([-1.0, 1.0])) for d in sessions}
    for k, sym in enumerate(symbols):
        last = base * (1 + 0.1 * k)
        rows, stamps = [], []
        for d in sessions:
            last *= float(np.exp(rng.normal(0, overnight_gap)))
            is_hot = hot[d] == sym
            mu = sign[d] * drift if is_hot else 0.0
            closes = last * np.exp(np.cumsum(rng.normal(mu, vol, 75)))
            for j, c in enumerate(closes):
                o = last
                v = volume * float(rng.lognormal(0, 0.3)) * (in_play if is_hot and j < 6 else 1.0) * (2.0 if j == 0 else 1.0)
                rows.append((o, max(o, c) * 1.0005, min(o, c) * 0.9995, float(c), round(v)))
                stamps.append(pd.Timestamp(datetime.combine(d, time(9, 15)) + timedelta(minutes=5 * j), tz=IST))
                last = float(c)
        df = pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=pd.DatetimeIndex(stamps))
        df.index.name = "timestamp"
        frames[sym] = df
        insts[sym] = Instrument(str(100 + k), sym, Segment.NSE_EQ, "EQUITY")
    return insts, frames
