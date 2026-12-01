"""M9 — overfitting statistics (Bailey & López de Prado): expected max Sharpe, PSR, DSR, PBO (CSCV), plateau."""

from __future__ import annotations

import numpy as np
import pytest

from algo_dashboard.research.overfitting import (
    deflated_sharpe,
    expected_max_sharpe,
    pbo_cscv,
    plateau_score,
    probabilistic_sharpe,
    sharpe_per_period,
)


def test_sharpe_per_period_basic_and_degenerate():
    assert sharpe_per_period(np.array([0.01, 0.01, 0.01])) == 0.0  # zero variance -> 0, not inf
    r = np.array([0.02, -0.01, 0.03, 0.00, 0.01])
    assert sharpe_per_period(r) == pytest.approx(r.mean() / r.std(ddof=1))
    assert sharpe_per_period(np.array([0.01])) == 0.0


def test_expected_max_sharpe_matches_extreme_value_approximation():
    assert expected_max_sharpe(1, 1.0) == 0.0
    assert expected_max_sharpe(100, 1.0) == pytest.approx(2.53, abs=0.02)
    assert expected_max_sharpe(100, 4.0) == pytest.approx(2 * 2.53, abs=0.04)  # scales with sqrt(variance)
    assert expected_max_sharpe(1000, 1.0) > expected_max_sharpe(100, 1.0) > expected_max_sharpe(10, 1.0)


def test_psr_is_half_at_the_benchmark_and_rises_with_sharpe_and_length():
    assert probabilistic_sharpe(0.1, 0.1, n_obs=250, skew=0.0, kurt=3.0) == pytest.approx(0.5)
    low = probabilistic_sharpe(0.05, 0.0, n_obs=250, skew=0.0, kurt=3.0)
    high = probabilistic_sharpe(0.15, 0.0, n_obs=250, skew=0.0, kurt=3.0)
    longer = probabilistic_sharpe(0.05, 0.0, n_obs=2500, skew=0.0, kurt=3.0)
    assert 0.5 < low < high < 1.0 and longer > low
    assert probabilistic_sharpe(0.1, 0.0, n_obs=1, skew=0.0, kurt=3.0) == 0.0  # not enough data


def test_dsr_separates_luck_from_edge():
    rng = np.random.default_rng(11)
    n_bars, n_trials = 500, 100
    noise = rng.normal(0, 0.01, (n_bars, n_trials))
    best = int(np.argmax([sharpe_per_period(noise[:, i]) for i in range(n_trials)]))
    luck = deflated_sharpe(noise[:, best], np.array([sharpe_per_period(noise[:, i]) for i in range(n_trials)]))
    assert luck["deflated_sharpe"] < 0.95  # the best of 100 noise strategies is not significant after deflation
    assert luck["expected_max_sharpe"] > 0 and luck["n_trials"] == n_trials

    real = rng.normal(0.003, 0.01, n_bars)  # genuine edge (per-bar Sharpe 0.3)
    trials = np.array([sharpe_per_period(noise[:, i]) for i in range(n_trials - 1)] + [sharpe_per_period(real)])
    edge = deflated_sharpe(real, trials)
    assert edge["deflated_sharpe"] > 0.95


def test_dsr_with_a_single_trial_is_just_psr_against_zero():
    r = np.random.default_rng(1).normal(0.001, 0.01, 400)
    out = deflated_sharpe(r, np.array([sharpe_per_period(r)]))
    assert out["expected_max_sharpe"] == 0.0
    assert out["deflated_sharpe"] == pytest.approx(out["psr_vs_zero"])


def test_pbo_is_about_half_for_noise_and_low_when_one_trial_has_a_persistent_edge():
    # one noise draw is very noisy (the 70 splits reuse the same blocks), so average many seeds: theory says ~0.5
    draws = [pbo_cscv(np.random.default_rng(s).normal(0, 0.01, (480, 24)), n_blocks=8)["pbo"] for s in range(40)]
    assert 0.38 <= float(np.mean(draws)) <= 0.65

    noise = np.random.default_rng(5).normal(0, 0.01, (480, 24))
    edged = noise.copy()
    edged[:, 3] += 0.004  # persistent edge in one trial, in every block
    assert pbo_cscv(edged, n_blocks=8)["pbo"] < 0.1


def test_pbo_guards_small_inputs():
    assert pbo_cscv(np.zeros((50, 3)), n_blocks=8)["pbo"] is None  # too few trials / bars
    with pytest.raises(ValueError):
        pbo_cscv(np.zeros((400, 12)), n_blocks=7)  # blocks must be even


def test_plateau_score_prefers_broad_peaks_over_spikes():
    # objective over a 2-param grid; the "spike" best has poor neighbours, the "plateau" best has good ones
    spike = [
        {"params": {"a": a, "b": b}, "objective": 3.0 if (a, b) == (2, 2) else 0.2}
        for a in (1, 2, 3) for b in (1, 2, 3)
    ]
    plateau = [{"params": {"a": a, "b": b}, "objective": 2.0 + (0.5 if (a, b) == (2, 2) else 0.0)} for a in (1, 2, 3) for b in (1, 2, 3)]
    s_spike = plateau_score(spike, {"a": 2, "b": 2})
    s_plateau = plateau_score(plateau, {"a": 2, "b": 2})
    assert s_plateau >= 0.8
    assert s_spike < 0.3
    assert plateau_score(spike, {"a": 9, "b": 9}) is None  # best not on the grid
    assert plateau_score([{"params": {"a": 1}, "objective": -1.0}], {"a": 1}) is None  # no neighbours / non-positive best
