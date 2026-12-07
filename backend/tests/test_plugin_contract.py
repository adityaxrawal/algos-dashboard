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


def _make(pid: str):
    cls = registry.get(pid)
    return cls(**cls.params_model().model_dump())  # defaults must always construct a working instance


def _run(pid: str, df: pd.DataFrame):
    s = _make(pid)
    seen: list = []
    orig = s.on_bar

    def spy(ctx):
        seen.append((ctx.now, len(ctx.history["SYN"]), float(ctx.history["SYN"]["close"].iloc[-1])))
        return orig(ctx)

    s.on_bar = spy  # type: ignore[method-assign]
    eng = BacktestEngine(INST, cost_model=ZERO, starting_capital=1_000_000.0, allow_overnight=True)
    return seen, eng.run(s, {"SYN": df}, benchmark=df)  # the same bars stand in for a benchmark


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
    df = _bars(1, _n_bars(pid))
    _, a = _run(pid, df)
    _, b = _run(pid, df)
    pd.testing.assert_frame_equal(a.trades, b.trades)
    pd.testing.assert_series_equal(a.equity, b.equity)


@pytest.mark.parametrize("pid", PLUGINS)
def test_no_lookahead(pid):
    df = _bars(2, _n_bars(pid))
    k = len(df) - 50
    mutated = df.copy()
    mutated.iloc[k + 1 :, :4] = mutated.iloc[k + 1 :, :4].to_numpy() * 3.0 + 17.0
    s1, r1 = _run(pid, df)
    s2, r2 = _run(pid, mutated)
    assert s1[: k + 1] == s2[: k + 1]
    pd.testing.assert_series_equal(r1.equity.iloc[: k + 1], r2.equity.iloc[: k + 1])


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
    df = _bars(3, _n_bars(pid))
    BacktestEngine(INST, cost_model=ZERO, starting_capital=1_000_000.0, allow_overnight=True).run(s, {"SYN": df},
                                                                                                 benchmark=df)
    lot = INST["SYN"].lot_size
    assert got, f"{pid} produced no intents on the contract data"
    for it in got:
        assert isinstance(it.quantity, int) and it.quantity > 0 and it.quantity % lot == 0
        assert it.symbol in INST
        for px in (it.limit_price, it.stop_price):
            assert px is None or (px > 0 and round(px / INST["SYN"].tick_size) * INST["SYN"].tick_size == pytest.approx(px, abs=1e-9))


def test_json_fixtures_parse():
    for f in FIX.glob("golden_*_expected.json"):
        assert isinstance(json.loads(f.read_text()), dict)
