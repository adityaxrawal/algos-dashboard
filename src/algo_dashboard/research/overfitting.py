"""Overfitting statistics for parameter searches (all pure numpy, deterministic).

Sharpe ratios here are PER-PERIOD (per bar) unless a name says otherwise; annualise outside.

* expected_max_sharpe  — the best Sharpe you would expect from N skill-less trials (Bailey & López de Prado 2014)
* probabilistic_sharpe — P(true Sharpe > benchmark) given sample length, skew and kurtosis
* deflated_sharpe      — PSR against the expected-max benchmark: "is the winner still significant after N tries?"
* pbo_cscv             — probability of backtest overfitting by combinatorially symmetric cross-validation
                         (Bailey, Borwein, López de Prado & Zhu 2015)
* plateau_score        — does the best parameter set sit on a broad plateau or a lone spike?
"""

from __future__ import annotations

import itertools
import math
from statistics import NormalDist
from typing import Any

import numpy as np

_N = NormalDist()
_EULER_GAMMA = 0.5772156649015329


def sharpe_per_period(returns: np.ndarray) -> float:
    r = np.asarray(returns, dtype=float)
    if r.size < 2:
        return 0.0
    sd = float(r.std(ddof=1))
    return float(r.mean() / sd) if sd > 0 else 0.0


def expected_max_sharpe(n_trials: int, sharpe_variance: float) -> float:
    """E[max Sharpe] of `n_trials` independent zero-skill trials whose Sharpes have the given variance."""
    if n_trials <= 1 or sharpe_variance <= 0:
        return 0.0
    n = float(n_trials)
    return math.sqrt(sharpe_variance) * (
        (1 - _EULER_GAMMA) * _N.inv_cdf(1 - 1 / n) + _EULER_GAMMA * _N.inv_cdf(1 - 1 / (n * math.e))
    )


def probabilistic_sharpe(sr: float, sr_benchmark: float, n_obs: int, skew: float, kurt: float) -> float:
    """P(true Sharpe > sr_benchmark). `kurt` is RAW kurtosis (3 for a normal)."""
    if n_obs < 2:
        return 0.0
    denom = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr * sr
    if denom <= 0:
        return 0.0
    return float(_N.cdf((sr - sr_benchmark) * math.sqrt(n_obs - 1) / math.sqrt(denom)))


def _moments(r: np.ndarray) -> tuple[float, float]:
    sd = float(r.std())
    if sd <= 0:
        return 0.0, 3.0
    z = (r - r.mean()) / sd
    return float((z**3).mean()), float((z**4).mean())


def deflated_sharpe(best_returns: np.ndarray, trial_sharpes: np.ndarray, n_trials: int | None = None) -> dict[str, Any]:
    """DSR of the selected trial's per-bar returns, given every trial's per-bar Sharpe. ``n_trials`` overrides the
    number of trials (e.g. the research ledger's count, which includes runs outside this search); the variance of
    the Sharpes still comes from ``trial_sharpes``."""
    r = np.asarray(best_returns, dtype=float)
    ts = np.asarray(trial_sharpes, dtype=float)
    n_trials = int(ts.size) if n_trials is None else max(int(n_trials), int(ts.size))
    sr = sharpe_per_period(r)
    skew, kurt = _moments(r)
    var = float(ts.var(ddof=1)) if n_trials > 1 else 0.0
    e_max = expected_max_sharpe(n_trials, var)
    psr0 = probabilistic_sharpe(sr, 0.0, r.size, skew, kurt)
    return {
        "deflated_sharpe": probabilistic_sharpe(sr, e_max, r.size, skew, kurt),
        "psr_vs_zero": psr0,
        "expected_max_sharpe": e_max,
        "sharpe_std": math.sqrt(var),
        "n_trials": n_trials,
        "skew": skew,
        "kurtosis": kurt,
    }


def pbo_cscv(returns: np.ndarray, n_blocks: int = 16, min_trials: int = 4, min_bars_per_block: int = 10) -> dict[str, Any]:
    """PBO from a (bars x trials) matrix of per-bar returns. `pbo` is None when the input is too small."""
    if n_blocks < 2 or n_blocks % 2:
        raise ValueError("n_blocks must be an even number >= 2")
    r = np.asarray(returns, dtype=float)
    if r.ndim != 2:
        raise ValueError("returns must be a 2-D (bars x trials) matrix")
    n_bars, n_trials = r.shape
    if n_trials < min_trials or n_bars < n_blocks * min_bars_per_block:
        return {"pbo": None, "n_trials": n_trials, "n_combinations": 0, "median_logit": None}

    size = n_bars // n_blocks
    blocks = r[: size * n_blocks].reshape(n_blocks, size, n_trials)
    s1, s2 = blocks.sum(axis=1), (blocks**2).sum(axis=1)  # (blocks, trials)

    def sharpe(idx: tuple[int, ...]) -> np.ndarray:
        n = size * len(idx)
        mean = s1[list(idx)].sum(axis=0) / n
        var = (s2[list(idx)].sum(axis=0) - n * mean**2) / (n - 1)
        return np.where(var > 0, mean / np.sqrt(np.maximum(var, 1e-300)), 0.0)

    logits: list[float] = []
    everything = tuple(range(n_blocks))
    for is_idx in itertools.combinations(everything, n_blocks // 2):
        oos_idx = tuple(b for b in everything if b not in is_idx)
        best = int(np.argmax(sharpe(is_idx)))
        oos = sharpe(oos_idx)
        rank = float((oos <= oos[best]).sum())  # 1 = worst .. n_trials = best
        omega = rank / (n_trials + 1)
        logits.append(math.log(omega / (1 - omega)))
    arr = np.asarray(logits)
    return {
        "pbo": float((arr <= 0).mean()),
        "n_trials": n_trials,
        "n_combinations": len(logits),
        "median_logit": float(np.median(arr)),
    }


def plateau_score(rows: list[dict[str, Any]], best_params: dict[str, Any]) -> float | None:
    """mean(objective of one-step neighbours) / best objective, in [0, 1]. High = broad plateau, low = lone spike.

    `rows` are {"params": {...}, "objective": float}. None when the best is not on the grid, has no neighbours,
    or its objective is not positive (the ratio is meaningless).
    """
    axes: dict[str, list[Any]] = {}
    for row in rows:
        for k, v in row["params"].items():
            axes.setdefault(k, [])
            if v not in axes[k]:
                axes[k].append(v)
    for values in axes.values():
        values.sort()
    by_params = {tuple(sorted(r["params"].items())): r["objective"] for r in rows if r.get("objective") is not None}
    best_key = tuple(sorted(best_params.items()))
    if best_key not in by_params:
        return None
    best_obj = by_params[best_key]
    if best_obj is None or best_obj <= 0:
        return None
    neighbours: list[float] = []
    for k, values in axes.items():
        pos = values.index(best_params[k])
        for step in (-1, 1):
            j = pos + step
            if 0 <= j < len(values):
                key = tuple(sorted({**best_params, k: values[j]}.items()))
                if key in by_params:
                    neighbours.append(by_params[key])
    if not neighbours:
        return None
    return float(min(1.0, max(0.0, float(np.mean(neighbours)) / best_obj)))
