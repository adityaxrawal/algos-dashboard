"""M9 — Monte Carlo, walk-forward windows, parameter-combination sampling (pure, seeded)."""

from __future__ import annotations

import itertools

import numpy as np
import pytest

from algo_dashboard.research.montecarlo import simulate
from algo_dashboard.research.optimizer import (
    grid_size,
    param_values,
    sample_combinations,
)
from algo_dashboard.research.walkforward import walk_forward_windows

# ---- Monte Carlo ------------------------------------------------------------


def test_shuffle_keeps_the_final_return_and_varies_the_drawdown():
    r = np.array([0.05, -0.04, 0.03, -0.02, 0.06, -0.05, 0.02, 0.01] * 5)
    out = simulate(r, method="shuffle", n_sims=500, seed=3)
    finals = out["final_return"]
    assert finals["p5"] == pytest.approx(finals["p95"])  # order-independent total
    dd = out["max_drawdown"]
    assert dd["p5"] < dd["p95"]  # path-dependent risk differs
    assert 0.0 <= dd["p5"] and dd["p95"] <= 1.0


def test_bootstrap_spreads_the_final_return_and_is_seeded():
    r = np.random.default_rng(2).normal(0.002, 0.02, 120)
    a = simulate(r, method="bootstrap", n_sims=400, seed=9)
    b = simulate(r, method="bootstrap", n_sims=400, seed=9)
    c = simulate(r, method="bootstrap", n_sims=400, seed=10)
    assert a == b and a != c
    assert a["final_return"]["p5"] < a["final_return"]["p50"] < a["final_return"]["p95"]


def test_block_bootstrap_preserves_streaks_more_than_iid():
    # strongly autocorrelated series: long runs of wins then losses
    r = np.array(([0.01] * 10 + [-0.01] * 10) * 6)
    iid = simulate(r, method="bootstrap", n_sims=600, seed=1)
    blk = simulate(r, method="block", n_sims=600, seed=1, block=10)
    assert blk["max_drawdown"]["p50"] > iid["max_drawdown"]["p50"]


def test_probabilities_and_horizon():
    losing = np.full(40, -0.01)
    out = simulate(losing, method="bootstrap", n_sims=200, seed=1, dd_threshold=0.2)
    assert out["prob_loss"] == 1.0 and out["prob_drawdown_exceeds"] == 1.0
    assert simulate(losing, method="bootstrap", n_sims=50, seed=1, horizon=10)["horizon"] == 10
    assert out["n_sims"] == 200 and out["n_obs"] == 40


def test_monte_carlo_validates_inputs():
    with pytest.raises(ValueError):
        simulate(np.array([0.01]), method="bootstrap")  # too short
    with pytest.raises(ValueError):
        simulate(np.array([0.01, 0.02, 0.03]), method="voodoo")
    with pytest.raises(ValueError):
        simulate(np.array([0.01, 0.02, 0.03]), method="bootstrap", n_sims=0)
    with pytest.raises(ValueError):
        simulate(np.array([0.01, np.nan, 0.03]), method="bootstrap")


# ---- walk-forward windows ---------------------------------------------------


def test_rolling_windows_tile_the_test_period_without_gaps_or_overlap():
    w = walk_forward_windows(1000, n_windows=5, train_ratio=0.6, mode="rolling")
    assert len(w) == 5
    assert w[0].test_start == 600
    for a, b in itertools.pairwise(w):
        assert a.test_end == b.test_start
    assert w[-1].test_end <= 1000
    assert all(x.train_end - x.train_start == 600 for x in w)  # fixed-length training windows
    assert all(x.train_end <= x.test_start for x in w)


def test_anchored_windows_expand_from_the_first_bar():
    w = walk_forward_windows(1000, n_windows=4, train_ratio=0.6, mode="anchored")
    assert all(x.train_start == 0 for x in w)
    assert [x.train_end for x in w] == sorted(x.train_end for x in w)
    assert w[-1].train_end > w[0].train_end


def test_purge_leaves_a_gap_between_training_and_test():
    w = walk_forward_windows(1000, n_windows=4, train_ratio=0.6, mode="rolling", purge_bars=10)
    assert all(x.test_start - x.train_end == 10 for x in w)


def test_walk_forward_rejects_impossible_setups():
    for kw in [{"n_windows": 0}, {"train_ratio": 0.0}, {"train_ratio": 1.0}, {"mode": "sideways"}, {"purge_bars": -1}]:
        with pytest.raises(ValueError):
            walk_forward_windows(1000, **kw)
    with pytest.raises(ValueError):
        walk_forward_windows(30, n_windows=10, train_ratio=0.5)  # test windows would be < 1 bar... too small


# ---- parameter sampling ------------------------------------------------------


def test_param_values_are_float_safe_and_never_overshoot():
    assert param_values({"min": 1, "max": 5, "step": 1}) == [1, 2, 3, 4, 5]
    assert param_values({"min": 0.1, "max": 0.5, "step": 0.1}) == pytest.approx([0.1, 0.2, 0.3, 0.4, 0.5])
    assert param_values({"min": 2, "max": 9, "step": 3}) == [2, 5, 8]
    assert param_values({"values": ["a", "b"]}) == ["a", "b"]
    with pytest.raises(ValueError):
        param_values({"min": 1, "max": 5, "step": 0})
    with pytest.raises(ValueError):
        param_values({"min": 5, "max": 1, "step": 1})


def test_grid_sampling_is_complete_when_small_and_seeded_when_large():
    ranges = {"fast": {"min": 2, "max": 4, "step": 1}, "slow": {"min": 10, "max": 20, "step": 5}}
    combos, info = sample_combinations(ranges, method="grid", max_iterations=100)
    assert len(combos) == 9 == info["grid_size"] and info["sampled"] is False
    assert {"fast": 2, "slow": 10} in combos

    big = {"a": {"min": 1, "max": 50, "step": 1}, "b": {"min": 1, "max": 50, "step": 1}}
    one, info1 = sample_combinations(big, method="grid", max_iterations=40, seed=5)
    two, _ = sample_combinations(big, method="grid", max_iterations=40, seed=5)
    other, _ = sample_combinations(big, method="grid", max_iterations=40, seed=6)
    assert len(one) == 40 and one == two and one != other
    assert info1["grid_size"] == 2500 and info1["sampled"] is True
    assert len({tuple(sorted(c.items())) for c in one}) == 40  # without replacement


def test_random_sampling_and_limits():
    ranges = {"a": {"min": 1, "max": 10, "step": 1}}
    combos, info = sample_combinations(ranges, method="random", max_iterations=5, seed=1)
    assert len(combos) == 5 and info["method"] == "random"
    assert grid_size({"a": {"min": 1, "max": 10, "step": 1}, "b": {"values": [1, 2]}}) == 20
    with pytest.raises(ValueError):
        sample_combinations(ranges, method="annealing")
    with pytest.raises(ValueError):
        sample_combinations({}, method="grid")
    with pytest.raises(ValueError):
        sample_combinations(ranges, method="grid", max_iterations=0)
