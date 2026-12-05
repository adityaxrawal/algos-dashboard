"""M9 — optimizer / walk-forward service over the real engine (fixture strategy, synthetic bars)."""

from __future__ import annotations

import json
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest
from pydantic import BaseModel, Field

from algo_dashboard.errors import AppError
from algo_dashboard.services import research as rs
from algo_dashboard.strategies import Strategy, registry
from algo_dashboard.types import OrderIntent, ProductType, Side


class _MomParams(BaseModel):
    lookback: int = Field(5, ge=2, le=60)
    threshold: float = Field(0.0, ge=0, le=5)
    qty: int = Field(1500, gt=0)


class LookbackMom(Strategy):
    name = "rs-mom"
    version = "1.0.0"
    summary = "fixture: buy when close beats the close `lookback` bars ago by `threshold` %"
    params_model = _MomParams

    def __init__(self, lookback: int = 5, threshold: float = 0.0, qty: int = 1500) -> None:
        self.lookback, self.threshold, self.qty = int(lookback), float(threshold), int(qty)

    def on_bar(self, ctx):
        sym = next(iter(ctx.history))
        close = ctx.history[sym]["close"]
        if len(close) <= self.lookback:
            return []
        change = (float(close.iloc[-1]) / float(close.iloc[-1 - self.lookback]) - 1.0) * 100.0
        pos = ctx.position(sym)
        if not pos.is_open and change > self.threshold and not ctx.has_pending(sym):
            return [OrderIntent(sym, Side.BUY, self.qty, product=ProductType.CNC, tag="m", reason="mom up")]
        if pos.is_open and change < 0 and not ctx.has_pending(sym):
            return [OrderIntent(sym, Side.SELL, pos.quantity, product=ProductType.CNC, tag="m", reason="mom down")]
        return []


def _plant(data_dir, n=420, seed=4) -> None:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2024-01-01", periods=n, tz="UTC")
    close = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.012, n)))
    open_ = np.concatenate([[100.0], close[:-1]])
    df = pd.DataFrame(
        {"open": open_, "high": np.maximum(open_, close) * 1.003, "low": np.minimum(open_, close) * 0.997,
         "close": close, "volume": 100_000.0},
        index=idx,
    )
    df.index.name = "timestamp"
    out = data_dir / "daily"
    out.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out / "GOLD.parquet")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path / "data"))
    _plant(tmp_path / "data")
    registry.unregister("rs-mom")
    registry.register("rs-mom", LookbackMom)
    yield tmp_path
    registry.unregister("rs-mom")


BASE = {
    "strategy_id": "rs-mom",
    "symbols": [{"symbol": "GOLD"}],
    "timeframe": "daily",
    "from": "2024-01-01",
    "to": "2025-08-01",
    "initial_capital": "1000000",
    "slippage_bps": 0,
    "allow_overnight": True,
}
RANGES = {"lookback": {"min": 3, "max": 15, "step": 3}, "threshold": {"min": 0, "max": 2, "step": 1}}  # 5 x 3 = 15


def _body(kind="optimize", **over):
    body = {"kind": kind, "base": BASE, "param_ranges": RANGES, "objective": "sharpe", "seed": 5}
    body.update(over)
    return body


def _noop(_msg, _pct=None):
    return None


# ---- validation ---------------------------------------------------------------


def test_validation_normalises_and_rejects(env):
    ok = rs.validate_research_request(_body())
    assert ok["kind"] == "optimize" and ok["method"] == "grid" and ok["objective"] == "sharpe"
    assert ok["max_iterations"] == 200 and ok["holdout_pct"] == 0.0
    bad = [
        _body(kind="evolve"),
        _body(objective="vibes"),
        _body(param_ranges={}),
        _body(param_ranges={"nope": {"min": 1, "max": 2, "step": 1}}),  # not a strategy param
        _body(param_ranges={"lookback": {"min": 5, "max": 1, "step": 1}}),
        _body(method="annealing"),
        _body(max_iterations=0),
        _body(holdout_pct=60),
        _body("walk_forward", n_windows=1),
        _body("walk_forward", train_ratio=1.2),
        _body(base={**BASE, "strategy_id": "ghost"}),
    ]
    for body in bad:
        with pytest.raises(AppError) as exc:
            rs.validate_research_request(body)
        assert exc.value.error_code in ("INVALID_PARAMS", "PRECONDITION_FAILED"), body


# ---- optimizer -----------------------------------------------------------------


def test_optimize_runs_every_combo_and_reports_overfitting_stats(env):
    out = rs.run_research(_noop, _body(run_id="rs-test1"))
    assert out["kind"] == "optimize" and out["info"]["grid_size"] == 15 and len(out["trials"]) == 15
    objs = [t["objective"] for t in out["trials"] if t["objective"] is not None]
    assert out["best"]["objective"] == max(objs)
    assert set(out["best"]["params"]) == {"lookback", "threshold"}
    ov = out["overfitting"]
    assert 0.0 <= ov["deflated_sharpe"] <= 1.0 and ov["n_trials"] >= 2 and "expected_max_sharpe" in ov
    assert "pbo" in ov and "plateau_score" in ov
    assert set(out["sensitivity"]) == {"lookback", "threshold"}
    # the significance statistics use the same excess-of-risk-free returns as the Sharpe objective
    if out["best"]["objective"] < 0:
        assert ov["psr_vs_zero"] < 0.5
    for t in out["trials"]:
        assert {"params", "objective", "n_trades", "metrics", "error"} <= set(t)
    # artifact + hashes
    assert out["config_hash"] and out["run_id"] == "rs-test1"
    saved = json.loads((env / "data" / "research" / "rs-test1.json").read_text())
    assert saved["best"] == out["best"]


def test_optimize_is_deterministic(env):
    a = rs.run_research(_noop, _body(run_id="rs-a"))
    b = rs.run_research(_noop, _body(run_id="rs-b"))
    assert a["trials"] == b["trials"] and a["best"] == b["best"] and a["config_hash"] == b["config_hash"]


def test_optimize_samples_big_grids_and_survives_bad_combos(env):
    ranges = {"lookback": {"min": 2, "max": 60, "step": 1}, "threshold": {"min": 0, "max": 5, "step": 1}, "qty": {"values": [1500, 0]}}
    out = rs.run_research(_noop, _body(param_ranges=ranges, max_iterations=24, run_id="rs-big"))
    assert out["info"]["sampled"] is True and len(out["trials"]) == 24
    assert any(t["error"] for t in out["trials"])  # qty=0 violates gt=0 -> recorded, not fatal
    assert out["best"] is not None


def test_holdout_evaluates_the_winner_on_unseen_data(env):
    out = rs.run_research(_noop, _body(holdout_pct=25, run_id="rs-ho"))
    ho = out["holdout"]
    assert ho["params"] == out["best"]["params"]
    assert ho["objective"] is None or isinstance(ho["objective"], float)
    assert ho["start"] > out["period"]["train_start"] and ho["start"] == out["period"]["train_end"]


# ---- walk-forward ------------------------------------------------------------------


def test_walk_forward_folds_stitch_oos_and_report_degradation(env):
    body = _body("walk_forward", n_windows=4, train_ratio=0.6, wf_mode="rolling", run_id="rs-wf")
    out = rs.run_research(_noop, body)
    assert out["kind"] == "walk_forward" and len(out["folds"]) == 4
    starts = [f["test_start"] for f in out["folds"]]
    assert starts == sorted(starts) and len(set(starts)) == 4
    for f in out["folds"]:
        assert f["best_params"]["lookback"] in range(3, 16, 3)
        assert f["train_start"] < f["train_end"] <= f["test_start"] < f["test_end"]
    s = out["summary"]
    assert {"mean_is_objective", "mean_oos_objective", "degradation_ratio", "oos_total_return_pct", "oos_sharpe"} <= set(s)
    assert len(out["oos_equity"]) > 10 and out["oos_equity"][0][1] == pytest.approx(1_000_000, rel=0.02)
    assert set(out["param_stability"]) == {"lookback", "threshold"}


def test_walk_forward_is_deterministic_and_anchored_mode_works(env):
    kw = {"n_windows": 3, "train_ratio": 0.6, "wf_mode": "anchored"}
    a = rs.run_research(_noop, _body("walk_forward", run_id="rs-w1", **kw))
    b = rs.run_research(_noop, _body("walk_forward", run_id="rs-w2", **kw))
    assert a["folds"] == b["folds"] and a["summary"] == b["summary"]
    assert all(f["train_start"] == a["folds"][0]["train_start"] for f in a["folds"])


def test_walk_forward_needs_enough_data(env):
    with pytest.raises(AppError) as exc:
        rs.run_research(_noop, _body("walk_forward", n_windows=20, train_ratio=0.9, base={**BASE, "to": "2024-03-01"}))
    assert exc.value.error_code in ("INVALID_PARAMS", "PRECONDITION_FAILED")


class _BenchSpy(LookbackMom):
    name = "rs-bench"
    seen: ClassVar[list] = []

    def on_bar(self, ctx):
        _BenchSpy.seen.append(sorted(ctx.benchmark_history))
        return super().on_bar(ctx)


def test_research_runs_hand_the_chosen_benchmark_to_the_strategy(env):
    """A strategy gated on the benchmark (e.g. a trend filter) must see it in research runs, keyed by its symbol."""
    import shutil

    shutil.copy(env / "data" / "daily" / "GOLD.parquet", env / "data" / "daily" / "BENCHX.parquet")
    registry.register("rs-bench", _BenchSpy)
    try:
        _BenchSpy.seen = []
        rs.run_research(_noop, _body(base={**BASE, "strategy_id": "rs-bench", "benchmark": "BENCHX"},
                                     param_ranges={"lookback": {"values": [5]}}, run_id="rs-bench1"))
        assert _BenchSpy.seen and all(keys == ["BENCHX"] for keys in _BenchSpy.seen[1:])
        _BenchSpy.seen = []
        rs.run_research(_noop, _body(base={**BASE, "strategy_id": "rs-bench"},
                                     param_ranges={"lookback": {"values": [5]}}, run_id="rs-bench2"))
        assert all(keys == [] for keys in _BenchSpy.seen)  # none chosen: none handed over
    finally:
        registry.unregister("rs-bench")
