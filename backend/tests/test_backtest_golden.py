"""M4 AC: golden backtest on hand-verifiable data vs committed expectations.

The fixture (tests/fixtures/golden_backtest_expected.json) was computed by
hand from the engine's documented contract (signal at bar t close → fill at
bar t+1 open, zero costs, zero slippage) — see its `description`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from pydantic import BaseModel, Field

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.services.backtest import run_backtest, trade_breakdowns
from algo_dashboard.strategies import Strategy, registry
from algo_dashboard.types import OrderIntent, ProductType, Side

FIXTURE = Path(__file__).parent / "fixtures" / "golden_backtest_expected.json"
ZERO_COSTS = {f: 0.0 for f in CostModel.__dataclass_fields__}


class GoldenParams(BaseModel):
    entry_close: float = Field(102.0)
    exit_close: float = Field(105.0)
    qty: int = Field(10, gt=0)


class GoldenFlipStrategy(Strategy):
    """One-shot flip: buy at/above entry_close, sell at/above exit_close."""

    name = "golden-flip"
    version = "1.0.0"
    summary = "Hand-verifiable golden strategy (test fixture)."
    params_model = GoldenParams

    def __init__(self, entry_close: float = 102.0, exit_close: float = 105.0, qty: int = 10) -> None:
        self.entry_close = float(entry_close)
        self.exit_close = float(exit_close)
        self.qty = int(qty)
        self._entered = False
        self._holding = False

    def on_bar(self, ctx) -> list[OrderIntent]:
        sym = next(iter(ctx.history))
        close = float(ctx.history[sym]["close"].iloc[-1])
        if not self._entered and close >= self.entry_close:
            self._entered = True
            self._holding = True
            return [OrderIntent(symbol=sym, side=Side.BUY, quantity=self.qty, product=ProductType.CNC, tag="g")]
        if self._holding and close >= self.exit_close:
            self._holding = False
            return [OrderIntent(symbol=sym, side=Side.SELL, quantity=self.qty, product=ProductType.CNC, tag="g")]
        return []


@pytest.fixture()
def golden_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("ALGO_DATA_DIR", str(data_dir))
    monkeypatch.setenv("DHAN_CLIENT_ID", "x")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "yyyyyyyy")
    registry.register("golden-flip", GoldenFlipStrategy)

    # GOLDEN BARS: open_k = prev close, close_k = 100 + k (10 weekdays from 2025-02-03)
    n = 10
    idx = pd.bdate_range("2025-02-03", periods=n, tz="UTC")
    closes = [100.0 + k for k in range(n)]
    opens = [100.0] + closes[:-1]
    df = pd.DataFrame(
        {
            "open": opens,
            "high": [max(o, c) + 1 for o, c in zip(opens, closes)],
            "low": [min(o, c) - 1 for o, c in zip(opens, closes)],
            "close": closes,
            "volume": [1000.0] * n,
        },
        index=idx,
    )
    df.index.name = "timestamp"
    out = data_dir / "daily"
    out.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out / "GOLD.parquet")

    yield tmp_path
    registry.unregister("golden-flip")


def _run(data_dir: Path) -> dict:
    params = {
        "strategy_id": "golden-flip",
        "symbols": [{"symbol": "GOLD", "segment": "NSE_EQ", "instrument": "EQUITY", "security_id": "99"}],
        "timeframe": "daily",
        "from": "2025-02-03",
        "to": "2025-02-14",
        "initial_capital": "100000",
        "slippage_bps": 0,
        "params": {"entry_close": 102, "exit_close": 105, "qty": 10},
        "cost_overrides": dict(ZERO_COSTS),
    }
    return run_backtest(lambda _m, _p=None: None, params)


def test_golden_backtest_matches_committed_expectations(golden_env):
    expected = json.loads(FIXTURE.read_text())
    data_dir = golden_env / "data"
    result = _run(data_dir)
    run_id = result["run_id"]

    # --- trades (exact, hand-computed) ---
    trades = pd.read_csv(data_dir / "backtests" / f"{run_id}-trades.csv")
    assert len(trades) == expected["n_trades"], trades.to_dict("records")
    row = trades.iloc[0]
    exp_trade = expected["trades"][0]
    assert row["symbol"] == exp_trade["symbol"]
    assert row["side"] == exp_trade["side"]
    assert int(row["quantity"]) == exp_trade["quantity"]
    assert float(row["entry_price"]) == pytest.approx(exp_trade["entry_price"])
    assert float(row["exit_price"]) == pytest.approx(exp_trade["exit_price"])
    assert float(row["gross_pnl"]) == pytest.approx(exp_trade["gross_pnl"])
    assert float(row["costs"]) == pytest.approx(exp_trade["costs"])
    assert float(row["net_pnl"]) == pytest.approx(exp_trade["net_pnl"])

    # --- equity curve (exact, hand-computed) ---
    eq = pd.read_csv(data_dir / "backtests" / f"{run_id}-equity.csv", index_col=0)["equity"]
    curve = expected["equity_curve"]
    assert float(eq.iloc[0]) == pytest.approx(curve["first"])
    assert float(eq.iloc[-1]) == pytest.approx(curve["last"])
    assert float(eq.min()) == pytest.approx(curve["min"])
    assert float(eq.max()) == pytest.approx(curve["max"])

    # --- final cash settles to capital + net pnl ---
    assert result["metrics"] is not None
    assert float(eq.iloc[-1]) == pytest.approx(expected["final_equity"])

    # --- breakdown ---
    trade_records = json.loads(trades.to_json(orient="records", date_format="iso"))
    breakdown = trade_breakdowns(trade_records)
    assert breakdown["by_year"] == expected["breakdown_by_year"]

    # --- reproducibility hashes present ---
    assert len(result["config_hash"]) == 64
    assert len(result["data_version_hash"]) == 64
    assert result["code_git_hash"]
