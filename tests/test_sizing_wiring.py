"""M8 — sizing config reaches strategies through the request, the engine and the live/paper loop."""

from __future__ import annotations

import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.backtest.repro import compute_config_hash
from algo_dashboard.errors import AppError
from algo_dashboard.services.backtest import validate_request
from algo_dashboard.sizing import SizingConfig
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import OrderIntent, Side


class SizedBuy(Strategy):
    """Enters once on bar 3 with whatever the platform's sizing says."""

    name = "test-sized-buy"

    def on_bar(self, ctx):
        if len(ctx.history_of("TEST")) == 3 and not ctx.position("TEST").is_open:
            qty = ctx.size("TEST")
            if qty > 0:
                return [OrderIntent("TEST", Side.BUY, qty, tag="s1", reason="sized entry")]
        return []


def _body(**over) -> dict:
    body = {
        "strategy_id": "x",
        "symbols": [{"symbol": "GOLD"}],
        "timeframe": "daily",
        "from": "2025-02-03",
        "to": "2025-02-14",
    }
    body.update(over)
    return body


def test_engine_hands_sizing_to_strategy(daily_frame, equity_instrument):
    engine = BacktestEngine(
        {"TEST": equity_instrument},
        CostModel(slippage_pct=0.0),
        starting_capital=1_000_000,
        sizing=SizingConfig("fixed_notional", 50_000),
    )
    result = engine.run(SizedBuy(), {"TEST": daily_frame})
    fill = result.fills.iloc[0]
    assert int(fill["quantity"]) == int(50_000 // float(daily_frame["close"].iloc[2]))


def test_engine_without_sizing_keeps_one_lot_fallback(daily_frame, equity_instrument):
    engine = BacktestEngine({"TEST": equity_instrument}, CostModel(slippage_pct=0.0), starting_capital=1_000_000)
    result = engine.run(SizedBuy(), {"TEST": daily_frame})
    assert int(result.fills.iloc[0]["quantity"]) == equity_instrument.lot_size


def test_request_normalises_default_and_explicit_sizing():
    assert validate_request(_body())["sizing"] == SizingConfig().to_dict()
    cfg = validate_request(_body(sizing={"mode": "pct_equity", "value": 7.5}))["sizing"]
    assert cfg == {"mode": "pct_equity", "value": 7.5, "max_position_pct": 100.0, "vol_lookback": 20}


@pytest.mark.parametrize(
    "bad",
    [{"mode": "kelly", "value": 1}, {"mode": "pct_equity", "value": 250}, "fixed", {"mode": "fixed_qty", "extra": 1}],
)
def test_request_rejects_invalid_sizing(bad):
    with pytest.raises(AppError) as exc:
        validate_request(_body(sizing=bad))
    assert exc.value.error_code == "INVALID_PARAMS"


def test_sizing_changes_the_config_hash():
    a = validate_request(_body(sizing={"mode": "fixed_qty", "value": 10}))
    b = validate_request(_body(sizing={"mode": "fixed_qty", "value": 11}))
    assert compute_config_hash(a) != compute_config_hash(b)


# ---- deployments (paper + live share the loop) ------------------------------


def test_deployment_stores_and_returns_sizing(tmp_path):
    from pydantic import BaseModel

    from algo_dashboard.db import Database
    from algo_dashboard.services.deployments import DeploymentService
    from algo_dashboard.strategies import registry

    class _P(BaseModel):
        pass

    class Null(Strategy):
        name = "sizing-null"
        version = "1.0.0"
        summary = "does nothing"
        params_model = _P

        def on_bar(self, ctx):
            return []

    registry.unregister("sizing-null")
    registry.register("sizing-null", Null)
    svc = DeploymentService(Database(tmp_path / "algo.db"), lambda dep: None, heartbeat_s=0.05)
    try:
        base = {"strategy_id": "sizing-null", "mode": "paper", "instrument_ids": ["1"], "capital": "100000"}
        assert svc.create(dict(base))["sizing"] == SizingConfig().to_dict()
        chosen = svc.create({**base, "sizing": {"mode": "risk_per_trade", "value": 0.5}})
        assert chosen["sizing"]["mode"] == "risk_per_trade" and chosen["sizing"]["value"] == 0.5
        assert svc.get(chosen["deployment_id"])["sizing"] == chosen["sizing"]
        with pytest.raises(AppError) as exc:
            svc.create({**base, "sizing": {"mode": "yolo", "value": 1}})
        assert exc.value.error_code == "INVALID_PARAMS"
    finally:
        svc.shutdown()
        registry.unregister("sizing-null")


def test_paper_loop_strategy_gets_the_configured_size(tmp_path):
    from datetime import datetime, timedelta

    from algo_dashboard.execution.feed import FakeQuoteFeed
    from algo_dashboard.execution.journal import TradeJournal
    from algo_dashboard.execution.notify import Notifier
    from algo_dashboard.execution.paper import PaperBroker
    from algo_dashboard.execution.runner import LoopConfig, TradingLoop
    from algo_dashboard.types import Instrument, Segment

    class SizedFirstBar(Strategy):
        name = "sized-first-bar"

        def __init__(self):
            self.done = False

        def on_bar(self, ctx):
            if self.done:
                return []
            self.done = True
            return [OrderIntent("TEST", Side.BUY, ctx.size("TEST"), tag="t", reason="sized")]

    def _ticking_clock():
        state = {"t": datetime(2024, 6, 3, 9, 25)}

        def clock():
            cur = state["t"]
            state["t"] = cur + timedelta(minutes=5)
            return cur

        return clock

    inst = Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
    loop = TradingLoop(
        strategy=SizedFirstBar(),
        broker=PaperBroker(starting_capital=100_000, cost_model=CostModel(slippage_pct=0.0)),
        feed=FakeQuoteFeed({"TEST": 100.0}),
        instruments={"TEST": inst},
        config=LoopConfig(
            strategy_name="t", mode="paper", max_iterations=3, poll_seconds=0,
            sizing={"mode": "fixed_notional", "value": 20_000},
        ),
        cost_model=CostModel(slippage_pct=0.0),
        starting_capital=100_000,
        journal=TradeJournal(tmp_path / "journal"),
        notifier=Notifier(),
        clock=_ticking_clock(),
    )
    loop.run()
    fills = TradeJournal(tmp_path / "journal").fills()
    assert int(fills.iloc[0]["quantity"]) == 200
