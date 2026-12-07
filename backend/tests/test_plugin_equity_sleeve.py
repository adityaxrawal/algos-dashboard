"""equity-sleeve plugin (prereg eq-sleeve): golden run, gates, caps, schedule, state, paper mode."""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies.equity_sleeve import EquitySleeve
from algo_dashboard.strategies.equity_sleeve.strategy import EquitySleeveParams
from algo_dashboard.types import Instrument, ProductType, Segment, Side

FIX = Path(__file__).parent / "fixtures" / "golden_equity_sleeve_expected.json"
ZERO = CostModel(**{f: 0.0 for f in CostModel.__dataclass_fields__})


def _stepped(n: int, step: float, start: str = "2024-01-01", volume: float = 1e6) -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=n, tz="Asia/Kolkata")
    k = np.arange(n)
    close = 100 * step ** ((k + 1) // 2)
    open_ = np.concatenate([[close[0]], close[:-1]])
    return pd.DataFrame({"open": open_, "high": np.maximum(open_, close), "low": np.minimum(open_, close),
                         "close": close, "volume": volume}, index=idx)


def _noisy(n: int, drift: float, seed: int, start: str = "2024-01-01", volume: float = 1e6) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(start, periods=n, tz="Asia/Kolkata")
    close = 100 * np.exp(np.cumsum(rng.normal(drift, 0.01, n)))
    open_ = np.concatenate([[close[0]], close[:-1]])
    return pd.DataFrame({"open": open_, "high": np.maximum(open_, close) * 1.002,
                         "low": np.minimum(open_, close) * 0.998, "close": close, "volume": volume}, index=idx)


def _inst(data):
    return {s: Instrument(security_id=str(i), symbol=s, segment=Segment.NSE_EQ, instrument_type="EQUITY")
            for i, s in enumerate(data)}


def _run(data, benchmark=None, **params):
    s = EquitySleeve(**params)
    eng = BacktestEngine(_inst(data), cost_model=ZERO, starting_capital=1_000_000.0, allow_overnight=True)
    return s, eng.run(s, data, **({"benchmark": benchmark} if benchmark is not None else {}))


def test_params_reject_unknown_signals_and_render_schema():
    assert EquitySleeveParams.model_json_schema()["properties"]["n_names"]["default"] == 10
    with pytest.raises(ValidationError, match="unknown signal"):
        EquitySleeveParams(signals="momentum-12-1,no-such-signal")
    assert EquitySleeveParams(signals=" momentum-12-1 , low-vol-252 ").signals == "momentum-12-1,low-vol-252"


def test_defaults_match_the_preregistration():
    p = EquitySleeveParams()
    assert (p.signals, p.rebalance, p.n_names, p.buffer, p.regime_sma, p.name_cap, p.industry_cap, p.min_position,
            p.min_traded_value, p.band) == ("momentum-12-1,low-vol-252,high-52w", "monthly", 10, 1.5, 200, 0.15, 0.30,
                                            25_000, 5e7, 0.25)


def test_golden_run():
    exp = json.loads(FIX.read_text())
    data = {s: _stepped(exp["rows"], step, exp["start"]) for s, step in exp["steps"].items()}
    _, res = _run(data, **exp["params"])
    assert len(res.trades) == len(exp["trades"])
    for (_, t), want in zip(res.trades.iterrows(), exp["trades"], strict=True):
        assert (t["symbol"], t["side"], int(t["quantity"])) == (want["symbol"], want["side"], want["quantity"])
        assert float(t["entry_price"]) == pytest.approx(want["entry_price"], abs=1e-6)
        assert float(t["exit_price"]) == pytest.approx(want["exit_price"], abs=1e-6)
        assert float(t["net_pnl"]) == pytest.approx(want["net_pnl"], abs=1e-3)
    assert float(res.equity.iloc[-1]) == pytest.approx(exp["final_equity"], abs=1e-3)


def test_regime_gate_sells_everything_when_the_benchmark_is_below_its_average():
    n = 300
    data = {"UP": _stepped(n, 1.004), "DOWN": _stepped(n, 0.998)}
    bench = _stepped(n, 1.001)
    bench.iloc[275:, :4] = bench.iloc[275:, :4].to_numpy() * 0.8  # a crash after the first buy (row 262)
    _, res = _run(data, benchmark=bench, signals="momentum-12-1", n_names=1, buffer=1.0, regime_sma=20,
                  industry_cap=1.0)
    assert len(res.trades) == 1 and res.trades.iloc[0]["reason"] != "end-of-backtest"
    assert pd.Timestamp(res.trades.iloc[0]["exit_ts"]) <= pd.Timestamp("2025-02-04", tz="Asia/Kolkata")
    assert res.skipped_trades.get("regime_closed", 0) >= 1


def test_regime_gate_without_a_benchmark_does_not_trade():
    data = {"UP": _stepped(300, 1.004), "DOWN": _stepped(300, 0.998)}
    _, res = _run(data, signals="momentum-12-1", n_names=1)
    assert res.trades.empty and res.skipped_trades.get("regime_unknown", 0) >= 1


def test_liquidity_gate_excludes_thinly_traded_names():
    data = {"UP": _stepped(300, 1.004, volume=10.0), "DOWN": _stepped(300, 0.998)}
    _, res = _run(data, signals="momentum-12-1", n_names=1, regime_sma=0, industry_cap=1.0)
    assert set(res.trades["symbol"]) == {"DOWN"}  # the best name is untradeable; the only liquid one is held


def test_industry_cap_limits_one_industry():
    syms = ["HDFCBANK", "ICICIBANK", "SBIN", "TCS"]  # three Financial Services names, one IT (industries.py)
    data = {s: _noisy(300, 0.001, seed=i) for i, s in enumerate(syms)}
    _, res = _run(data, signals="momentum-12-1", n_names=4, regime_sma=0, name_cap=0.6, industry_cap=0.30)
    first = res.trades.groupby("symbol").first()
    value = first["quantity"] * first["entry_price"]
    banks = value[value.index.isin(syms[:3])].sum()
    assert banks <= 0.30 * 1_000_000 * 0.99 + 1e-6
    assert "TCS" in value.index and value["TCS"] > banks / 3


def test_orders_are_cnc_market_and_sells_come_first():
    data = {f"S{i}": _noisy(320, 0.0005 * (i - 3), seed=10 + i) for i in range(8)}
    s = EquitySleeve(signals="momentum-12-1", n_names=3, buffer=1.0, regime_sma=0, name_cap=0.4, industry_cap=1.0,
                     band=0.0, min_position=0)
    seen: list = []
    orig = s.on_bar

    def spy(ctx):
        out = orig(ctx)
        seen.append(out)
        return out

    s.on_bar = spy  # type: ignore[method-assign]
    BacktestEngine(_inst(data), cost_model=ZERO, starting_capital=1_000_000.0, allow_overnight=True).run(s, data)
    batches = [b for b in seen if b]
    assert batches
    for batch in batches:
        assert all(it.product == ProductType.CNC and it.limit_price is None for it in batch)
        sides = [it.side for it in batch]
        assert sides == sorted(sides, key=lambda x: x != Side.SELL)  # every SELL before any BUY


def test_a_month_end_the_calendar_does_not_know_is_rebalanced_on_the_next_bar():
    """Before 2021 the calendar has no holidays: drop the real last trading day of a month from the data (as an
    unlisted holiday would) and the plugin must still rebalance, one bar late, and say so."""
    n = 320
    data = {"UP": _stepped(n, 1.004, start="2014-01-01"), "DOWN": _stepped(n, 0.998, start="2014-01-01")}
    gap = pd.Timestamp("2015-01-30", tz="Asia/Kolkata")  # Friday: last weekday of January 2015
    data = {s: f[f.index != gap] for s, f in data.items()}
    _, res = _run(data, signals="momentum-12-1", n_names=1, buffer=1.0, regime_sma=0, industry_cap=1.0, band=0.0)
    assert res.skipped_trades.get("rebalance_late", 0) == 1


def test_state_round_trips():
    s = EquitySleeve()
    s._prev_period, s._done_period = (2024, 5), (2024, 4)
    t = EquitySleeve()
    t.load_state(json.loads(json.dumps(s.dump_state())))
    assert (t._prev_period, t._done_period) == ((2024, 5), (2024, 4))


def test_runs_in_paper_mode(tmp_path):
    from test_deployments import _Feed, _seed_instrument, _session_clock

    from algo_dashboard.db import Database
    from algo_dashboard.execution.paper_worker import PaperWorker

    db = Database(tmp_path / "algo.db")
    _seed_instrument(db)
    dep = {
        "deployment_id": "dep-eqs", "strategy_id": "equity-sleeve", "mode": "paper",
        "params": {"signals": "momentum-12-1", "n_names": 1, "regime_sma": 0},
        "instrument_ids": ["NSE_EQ|GOLD|EQUITY|99|||"], "capital": "300000", "session": {}, "risk": {},
    }
    w = PaperWorker(dep, db=db, feed=_Feed(), journal_root=tmp_path / "j", poll_seconds=0.02, clock=_session_clock)
    assert all(c["passed"] for c in w.preflight())
    w.start()
    time.sleep(0.3)
    assert w.alive()
    w.stop()
