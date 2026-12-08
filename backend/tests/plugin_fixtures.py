"""Hand-built index paths for the M28 golden tests: every bar is written out, so the signal times can be checked by eye.
Premiums come from `_shared/synthetic.option_chain` (Black-Scholes at the index open/close, IV 14 %, zero rate)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pandas as pd

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies._shared.synthetic import (
    IST,
    index_instrument,
    option_chain,
)

ZERO = CostModel(**{f: 0.0 for f in CostModel.__dataclass_fields__})


def day_bars(d: date, ohlc: list[tuple[float, float, float, float]], flat_until: time = time(15, 25), start=time(9, 15)) -> pd.DataFrame:
    """5-min bars from 09:15 with the given OHLC, then flat bars (at the last close) up to `flat_until`."""
    ohlc = list(ohlc)
    rows, stamps = list(ohlc), []
    t = datetime.combine(d, start)
    last = ohlc[-1][3]
    while (t + timedelta(minutes=5 * len(rows))).time() <= flat_until:
        rows.append((last, last, last, last))
    for i in range(len(rows)):
        stamps.append(pd.Timestamp(t + timedelta(minutes=5 * i), tz=IST))
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=pd.DatetimeIndex(stamps))
    df["volume"] = 0.0
    return df


def run(strategy, index: pd.DataFrame, underlying="NIFTY", capital=1_000_000.0, offsets=4, **chain_kw):
    insts, frames = option_chain(index, underlying, offsets=offsets, **chain_kw)
    insts = {underlying: index_instrument(underlying), **insts}
    data = {underlying: index, **frames}
    eng = BacktestEngine(insts, cost_model=ZERO, starting_capital=capital, allow_overnight=True, allow_short_options=True)
    return eng.run(strategy, data)


def trade_rows(result) -> list[dict]:
    cols = ["symbol", "side", "quantity", "entry_ts", "exit_ts", "entry_price", "exit_price", "net_pnl"]
    out: list[dict] = []
    if result.trades.empty:
        return out
    for r in result.trades[cols].to_dict("records"):
        r["entry_ts"], r["exit_ts"] = str(r["entry_ts"]), str(r["exit_ts"])
        r["entry_price"], r["exit_price"], r["net_pnl"] = (round(float(r[k]), 2) for k in ("entry_price", "exit_price", "net_pnl"))
        r["side"] = str(getattr(r["side"], "value", r["side"]))
        r["quantity"] = int(r["quantity"])
        out.append(r)
    return out
