"""Quality bar (STRATEGY_PLUGIN_CONTRACT) for the reference plugin: schema, determinism,
no lookahead, golden run, valid intents, and the same plugin in backtest / paper modes."""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies import registry
from algo_dashboard.strategies.reference_sma import ReferenceSma
from algo_dashboard.strategies.reference_sma.strategy import ReferenceSmaParams
from algo_dashboard.types import Instrument, ProductType, Segment, Side

FIX = Path(__file__).parent / "fixtures" / "golden_reference_sma_expected.json"
INST = {"SYN": Instrument(security_id="1", symbol="SYN", segment=Segment.NSE_EQ, instrument_type="EQUITY")}
ZERO = CostModel(**{f: 0.0 for f in CostModel.__dataclass_fields__})


def _bars(closes, start="2025-01-01") -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=len(closes), tz="UTC")
    close = np.array(closes, dtype=float)
    open_ = np.concatenate([[close[0]], close[:-1]])
    df = pd.DataFrame(
        {"open": open_, "high": np.maximum(open_, close) + 1, "low": np.minimum(open_, close) - 1,
         "close": close, "volume": 1000.0},
        index=idx,
    )
    df.index.name = "timestamp"
    return df


def _random_bars(seed: int, n: int = 120) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    return _bars(100 + np.cumsum(rng.normal(0, 1.5, n)))


class Spy(ReferenceSma):
    """Plugin + recording of what it saw and returned (the plugin code is unchanged)."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.seen: list[tuple[pd.Timestamp, int, float]] = []
        self.intents: list = []

    def on_bar(self, ctx):
        h = ctx.history["SYN"]
        self.seen.append((ctx.now, len(h), float(h["close"].iloc[-1])))
        out = super().on_bar(ctx)
        self.intents.extend(out)
        return out


def _run(df, **params):
    s = Spy(**{"fast": 2, "slow": 3, "qty": 10, "product": ProductType.CNC, **params})
    eng = BacktestEngine(INST, cost_model=ZERO, starting_capital=1_000_000.0, allow_overnight=True)
    return s, eng.run(s, {"SYN": df})


# 1 — params model validates and renders as JSON schema (STR-03)
def test_params_validate_and_render_schema():
    registry.discover()
    assert "reference-sma" in registry.ids()
    schema = ReferenceSmaParams.model_json_schema()
    assert {"fast", "slow", "qty", "product"} <= set(schema["properties"])
    assert schema["properties"]["fast"]["minimum"] == 2 and schema["properties"]["fast"]["default"] == 5
    with pytest.raises(ValueError):
        ReferenceSmaParams(fast=10, slow=10)  # slow must exceed fast
    with pytest.raises(ValueError):
        ReferenceSmaParams(qty=0)


# 2 — determinism
def test_determinism():
    df = _random_bars(1)
    _, a = _run(df)
    _, b = _run(df)
    pd.testing.assert_frame_equal(a.trades, b.trades)
    pd.testing.assert_series_equal(a.equity, b.equity)


# 3 — lookahead: changing future bars never changes what the plugin saw or did earlier
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_no_lookahead(seed):
    df = _random_bars(seed)
    k = 70
    mutated = df.copy()
    mutated.iloc[k + 1 :, :4] = mutated.iloc[k + 1 :, :4].to_numpy() * 3.0 + 17.0
    s1, r1 = _run(df)
    s2, r2 = _run(mutated)
    assert s1.seen[: k + 1] == s2.seen[: k + 1]
    pd.testing.assert_series_equal(r1.equity.iloc[: k + 1], r2.equity.iloc[: k + 1])


# 4 — golden run on hand-verifiable data
def test_golden_run():
    exp = json.loads(FIX.read_text())
    _, res = _run(_bars(exp["closes"]))
    assert len(res.trades) == 1
    t = res.trades.iloc[0]
    want = exp["trades"][0]
    assert (t["quantity"], float(t["entry_price"]), float(t["exit_price"]), float(t["net_pnl"])) == (
        want["quantity"], want["entry_price"], want["exit_price"], want["net_pnl"]
    )
    assert float(res.equity.iloc[-1]) == exp["final_equity"]


# 5 — intents are valid (qty positive int, lot multiple, long-only, market orders carry no prices)
@pytest.mark.parametrize("seed", range(5))
def test_intents_valid(seed):
    s, _ = _run(_random_bars(seed), qty=7)
    lot = INST["SYN"].lot_size
    held = 0
    assert s.intents, "seed produced no intents"
    for it in s.intents:
        assert isinstance(it.quantity, int) and it.quantity > 0 and it.quantity % lot == 0
        assert it.symbol in INST and it.limit_price is None and it.stop_price is None
        assert it.product in (ProductType.INTRADAY, ProductType.CNC)
        held += it.quantity if it.side == Side.BUY else -it.quantity
        assert held >= 0, "plugin must never go short"


# 6 — same plugin runs in paper mode (TradingLoop + PaperBroker via the deployment worker)
def test_runs_in_paper_mode(tmp_path):
    from test_deployments import _Feed, _seed_instrument, _session_clock

    from algo_dashboard.db import Database
    from algo_dashboard.execution.paper_worker import PaperWorker

    db = Database(tmp_path / "algo.db")
    _seed_instrument(db)
    dep = {
        "deployment_id": "dep-ref", "strategy_id": "reference-sma", "mode": "paper",
        "params": {"fast": 2, "slow": 3, "qty": 1, "product": "INTRADAY"},
        "instrument_ids": ["NSE_EQ|GOLD|EQUITY|99|||"], "capital": "100000", "session": {}, "risk": {},
    }
    w = PaperWorker(dep, db=db, feed=_Feed(), journal_root=tmp_path / "j", poll_seconds=0.02, clock=_session_clock)
    assert all(c["passed"] for c in w.preflight())
    w.start()
    time.sleep(0.3)
    assert w.alive()  # the plugin's on_bar ran inside the loop without crashing it
    w.stop()
