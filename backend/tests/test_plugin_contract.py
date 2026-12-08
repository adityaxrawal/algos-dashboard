"""Quality bar for EVERY registered plugin (STRATEGY_PLUGIN_CONTRACT §Quality bar) — new plugins are picked up
automatically via the registry; a plugin without a committed golden fixture fails here by design."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies import registry
from algo_dashboard.types import Instrument, Segment

registry.discover()
PLUGINS = [i for i in registry.ids() if i != "null-strat"]  # tests register their own throwaway strategies too
FIX = Path(__file__).parent / "fixtures"
INST = {"SYN": Instrument(security_id="1", symbol="SYN", segment=Segment.NSE_EQ, instrument_type="EQUITY")}
ZERO = CostModel(**{f: 0.0 for f in CostModel.__dataclass_fields__})


def _n_bars(pid: str) -> int:
    """Contract data covers the plugin's declared warm-up with room to trade (at least 140 bars)."""
    cls = registry.get(pid)
    warmup = getattr(cls, "warmup_bars", 0)
    return max(140, (warmup if isinstance(warmup, int) else 0) + 100)


def _bars(seed: int, n: int = 140) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 + np.cumsum(rng.normal(0.05, 1.5, n))  # slight up-drift: trend-gated plugins get to trade
    open_ = np.concatenate([[close[0]], close[:-1]])
    df = pd.DataFrame({"open": open_, "high": np.maximum(open_, close) + 1, "low": np.minimum(open_, close) - 1,
                       "close": close, "volume": 1_000_000.0}, index=pd.bdate_range("2025-01-01", periods=n, tz="UTC"))
    df.index.name = "timestamp"
    return df


def _data(pid: str, seed: int) -> tuple[dict, dict[str, pd.DataFrame]]:
    """(instruments, data): a plugin that trades something else than one equity symbol (e.g. an index signal and its
    option chain, M28) supplies its own synthetic `contract_data(seed)`; the first data key is the signal series."""
    cls = registry.get(pid)
    maker = getattr(cls, "contract_data", None)
    if maker is not None:
        return maker(seed)
    return INST, {"SYN": _bars(seed, _n_bars(pid))}


def _mutate_after(data: dict[str, pd.DataFrame], cut: pd.Timestamp) -> dict[str, pd.DataFrame]:
    out = {}
    for sym, df in data.items():
        m = df.copy()
        later = m.index > cut
        cols = ["open", "high", "low", "close"]
        m.loc[later, cols] = m.loc[later, cols].to_numpy() * 3.0 + 17.0
        out[sym] = m
    return out


def _make(pid: str):
    cls = registry.get(pid)
    return cls(**cls.params_model().model_dump())  # defaults must always construct a working instance


def _run(pid: str, insts: dict, data: dict[str, pd.DataFrame]):
    s = _make(pid)
    seen: list = []
    orig = s.on_bar
    sig = next(iter(data))

    def spy(ctx):
        seen.append((ctx.now, len(ctx.history[sig]), float(ctx.history[sig]["close"].iloc[-1])))
        return orig(ctx)

    s.on_bar = spy  # type: ignore[method-assign]
    eng = BacktestEngine(insts, cost_model=ZERO, starting_capital=1_000_000.0, allow_overnight=True, allow_short_options=True)
    return seen, eng.run(s, data, benchmark=data[sig])  # the signal bars stand in for a benchmark


@pytest.mark.parametrize("pid", PLUGINS)
def test_params_model_and_metadata(pid):
    cls = registry.get(pid)
    assert getattr(cls, "params_model", None) is not None, "plugins must declare a Pydantic params_model"
    schema = cls.params_model.model_json_schema()
    assert schema["properties"], "the parameter form is rendered from this schema"
    for attr in ("name", "version", "summary"):
        assert getattr(cls, attr, ""), f"missing {attr}"


@pytest.mark.parametrize("pid", PLUGINS)
def test_deterministic(pid):
    insts, data = _data(pid, 1)
    _, a = _run(pid, insts, data)
    _, b = _run(pid, insts, data)
    pd.testing.assert_frame_equal(a.trades, b.trades)
    pd.testing.assert_series_equal(a.equity, b.equity)


@pytest.mark.parametrize("pid", PLUGINS)
def test_no_lookahead(pid):
    insts, data = _data(pid, 2)
    sig = data[next(iter(data))]
    cut = sig.index[len(sig) - 50]
    s1, r1 = _run(pid, insts, data)
    s2, r2 = _run(pid, insts, _mutate_after(data, cut))
    k = sum(1 for now, *_ in s1 if now <= cut)
    assert k and s1[:k] == s2[:k]
    e1, e2 = r1.equity[r1.equity.index <= cut], r2.equity[r2.equity.index <= cut]
    pd.testing.assert_series_equal(e1, e2)


@pytest.mark.parametrize("pid", PLUGINS)
def test_has_committed_golden_fixture(pid):
    stem = pid.replace("-", "_")
    assert (FIX / f"golden_{stem}_expected.json").exists(), (
        f"quality bar #4: commit tests/fixtures/golden_{stem}_expected.json (hand-verifiable data + expected trades)"
    )


@pytest.mark.parametrize("pid", PLUGINS)
def test_intents_are_valid(pid):
    s = _make(pid)
    got: list = []
    orig = s.on_bar
    def collect(ctx):
        out = orig(ctx)
        got.extend(out)
        return out

    s.on_bar = collect  # type: ignore[method-assign]
    insts, data = _data(pid, 3)
    sig = next(iter(data))
    BacktestEngine(insts, cost_model=ZERO, starting_capital=1_000_000.0, allow_overnight=True,
                   allow_short_options=True).run(s, data, benchmark=data[sig])
    assert got, f"{pid} produced no intents on the contract data"
    for it in got:
        assert it.symbol in insts
        inst = insts[it.symbol]
        assert isinstance(it.quantity, int) and it.quantity > 0 and it.quantity % inst.lot_size == 0
        for px in (it.limit_price, it.stop_price):
            assert px is None or (px > 0 and round(px / inst.tick_size) * inst.tick_size == pytest.approx(px, abs=1e-9))


def test_json_fixtures_parse():
    for f in FIX.glob("golden_*_expected.json"):
        assert isinstance(json.loads(f.read_text()), dict)
