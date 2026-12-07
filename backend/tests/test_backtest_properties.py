"""M4 AC: engine property tests — no lookahead, equity identity,
fills inside bar range, costs >= 0, determinism."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies import Strategy
from algo_dashboard.types import Instrument, OrderIntent, ProductType, Segment, Side

INST = {"SYN": Instrument(security_id="1", symbol="SYN", segment=Segment.NSE_EQ, instrument_type="EQUITY")}


def _bars(seed: int, n: int = 60) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2025-01-01", periods=n, tz="UTC")
    close = 100 + np.cumsum(rng.normal(0, 1.5, n))
    open_ = np.concatenate([[close[0]], close[:-1]]) + rng.normal(0, 0.3, n)
    high = np.maximum(open_, close) + rng.uniform(0.1, 1.0, n)
    low = np.minimum(open_, close) - rng.uniform(0.1, 1.0, n)
    df = pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": rng.integers(1000, 5000, n)},
        index=idx,
    )
    df.index.name = "timestamp"
    return df


class RecordingStrategy(Strategy):
    """Trades on a close-vs-SMA rule and records what it saw on each bar."""

    def __init__(self) -> None:
        self.seen: list[tuple[pd.Timestamp, int, float]] = []  # (now, len(history), last close)
        self._pos = False

    def on_bar(self, ctx) -> list[OrderIntent]:
        h = ctx.history["SYN"]
        self.seen.append((ctx.now, len(h), float(h["close"].iloc[-1])))
        if len(h) < 5:
            return []
        sma = float(h["close"].iloc[-5:].mean())
        close = float(h["close"].iloc[-1])
        if not self._pos and close > sma:
            self._pos = True
            return [OrderIntent(symbol="SYN", side=Side.BUY, quantity=10, product=ProductType.CNC, tag="t")]
        if self._pos and close < sma:
            self._pos = False
            return [OrderIntent(symbol="SYN", side=Side.SELL, quantity=10, product=ProductType.CNC, tag="t")]
        return []


def _run(df: pd.DataFrame, costs: CostModel | None = None):
    strat = RecordingStrategy()
    eng = BacktestEngine(INST, cost_model=costs or CostModel(), starting_capital=1_000_000.0, allow_overnight=True)
    return strat, eng.run(strat, {"SYN": df})


@pytest.mark.parametrize("seed", [1, 7, 42])
def test_no_lookahead_future_bars_do_not_change_past_decisions(seed):
    """Mutating bars after index k must not change anything observed up to k."""
    df = _bars(seed)
    k = 35
    strat_a, res_a = _run(df)

    mutated = df.copy()
    mutated.iloc[k + 1 :, mutated.columns.get_indexer(["open", "high", "low", "close"])] *= 3.0
    strat_b, res_b = _run(mutated)

    # what the strategy saw through bar k is identical
    assert strat_a.seen[: k + 1] == strat_b.seen[: k + 1]
    # and so are the trades that completed before the mutation point
    cutoff = df.index[k]
    ta = res_a.trades[pd.to_datetime(res_a.trades["exit_ts"], utc=True) <= cutoff].reset_index(drop=True)
    tb = res_b.trades[pd.to_datetime(res_b.trades["exit_ts"], utc=True) <= cutoff].reset_index(drop=True)
    pd.testing.assert_frame_equal(ta, tb)
    # equity through bar k is identical
    pd.testing.assert_series_equal(res_a.equity.iloc[: k + 1], res_b.equity.iloc[: k + 1])


@pytest.mark.parametrize("seed", [1, 7, 42])
def test_history_never_includes_future_bars(seed):
    df = _bars(seed)
    strat, _ = _run(df)
    for now, n_hist, last_close in strat.seen:
        pos = df.index.get_loc(now)
        assert n_hist == pos + 1, "history must be exactly the prefix up to and including the current bar"
        assert last_close == pytest.approx(float(df["close"].iloc[pos]))


@pytest.mark.parametrize("seed", [1, 7, 42])
def test_fills_inside_bar_range_and_costs_non_negative(seed):
    df = _bars(seed)
    _, res = _run(df, CostModel(slippage_pct=0.0))
    assert len(res.fills) > 0
    for _, f in res.fills.iterrows():
        ts = pd.Timestamp(f["ts"])
        ts = ts.tz_convert("UTC") if ts.tzinfo else ts.tz_localize("UTC")
        # find the bar the fill happened on (bar timestamps are UTC midnights; match by date)
        bar = df[df.index.normalize() == ts.normalize()]
        if bar.empty:
            bar = df.loc[[df.index[df.index.get_indexer([ts], method="nearest")[0]]]]
        lo, hi = float(bar["low"].iloc[0]), float(bar["high"].iloc[0])
        assert lo - 1e-9 <= float(f["price"]) <= hi + 1e-9, (f.to_dict(), lo, hi)
        assert float(f["costs"]) >= 0.0
    assert (res.trades["costs"].astype(float) >= 0).all()


@pytest.mark.parametrize("seed", [1, 7, 42])
def test_equity_identity_final_equity_is_capital_plus_net_pnl(seed):
    df = _bars(seed)
    _, res = _run(df)
    capital = 1_000_000.0
    open_positions = [p for p in res.final_positions.values() if p.is_open]
    if not open_positions:
        assert float(res.equity.iloc[-1]) == pytest.approx(capital + float(res.trades["net_pnl"].sum()), abs=0.01)
        assert res.final_cash == pytest.approx(float(res.equity.iloc[-1]), abs=0.01)
    # equity is finite everywhere and starts at capital
    assert np.isfinite(res.equity.to_numpy(dtype=float)).all()
    assert float(res.equity.iloc[0]) == pytest.approx(capital, abs=1.0)


def test_engine_is_deterministic():
    df = _bars(11)
    _, r1 = _run(df)
    _, r2 = _run(df)
    assert r1.equity.equals(r2.equity)
    assert r1.trades.equals(r2.trades)
    assert r1.fills.equals(r2.fills)
