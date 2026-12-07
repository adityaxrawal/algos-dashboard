"""Monte Carlo resampling of a return series (trade returns or bar returns) — answers "how bad could the path
have been with the same edge?". Deterministic for a given seed. Returns are FRACTIONS (0.01 = 1 %).

methods
  shuffle    random re-ordering of the same returns: total return is unchanged, drawdown/streak risk varies
  bootstrap  i.i.d. draws with replacement: also varies the total return
  block      stationary block bootstrap (geometric block lengths, mean `block`): keeps streaks / autocorrelation
"""

from __future__ import annotations

from typing import Any

import numpy as np

METHODS = ("shuffle", "bootstrap", "block")
MAX_SIMS = 100_000
_PCTS = (5, 25, 50, 75, 95)


def _pcts(a: np.ndarray) -> dict[str, float]:
    return {f"p{p}": float(np.percentile(a, p)) for p in _PCTS}


def _paths(r: np.ndarray, method: str, n_sims: int, horizon: int, block: float, rng: np.random.Generator) -> np.ndarray:
    n = r.size
    if method == "shuffle":
        out = np.empty((n_sims, horizon))
        for i in range(n_sims):
            out[i] = rng.permutation(r)[:horizon] if horizon <= n else rng.choice(r, horizon, replace=True)
        return out
    if method == "bootstrap":
        return r[rng.integers(0, n, (n_sims, horizon))]
    # stationary bootstrap: continue the current block with prob 1 - 1/block, else jump to a random start
    p_new = 1.0 / max(block, 1.0)
    idx = np.empty((n_sims, horizon), dtype=np.int64)
    idx[:, 0] = rng.integers(0, n, n_sims)
    jumps = rng.random((n_sims, horizon)) < p_new
    starts = rng.integers(0, n, (n_sims, horizon))
    for t in range(1, horizon):
        idx[:, t] = np.where(jumps[:, t], starts[:, t], (idx[:, t - 1] + 1) % n)
    return r[idx]


def simulate(
    returns: np.ndarray,
    method: str = "bootstrap",
    n_sims: int = 1000,
    horizon: int | None = None,
    seed: int = 7,
    block: float | None = None,
    dd_threshold: float = 0.2,
) -> dict[str, Any]:
    r = np.asarray(returns, dtype=float)
    if r.ndim != 1 or r.size < 2:
        raise ValueError("need at least 2 returns")
    if not np.isfinite(r).all():
        raise ValueError("returns must be finite")
    if method not in METHODS:
        raise ValueError(f"method must be one of {', '.join(METHODS)}")
    if not (1 <= n_sims <= MAX_SIMS):
        raise ValueError(f"n_sims must be in [1, {MAX_SIMS}]")
    horizon = int(horizon or r.size)
    if horizon < 1:
        raise ValueError("horizon must be >= 1")
    blk = float(block) if block else max(2.0, float(np.sqrt(r.size)))
    rng = np.random.default_rng(seed)

    paths = _paths(r, method, n_sims, horizon, blk, rng)
    equity = np.cumprod(1.0 + paths, axis=1)
    equity = np.concatenate([np.ones((n_sims, 1)), equity], axis=1)
    final = equity[:, -1] - 1.0
    peak = np.maximum.accumulate(equity, axis=1)
    max_dd = ((peak - equity) / np.where(peak > 0, peak, 1.0)).max(axis=1)
    return {
        "method": method,
        "n_sims": int(n_sims),
        "n_obs": int(r.size),
        "horizon": horizon,
        "seed": int(seed),
        "block": blk if method == "block" else None,
        "final_return": _pcts(final),
        "max_drawdown": _pcts(max_dd),
        "prob_loss": float((final < 0).mean()),
        "dd_threshold": float(dd_threshold),
        "prob_drawdown_exceeds": float((max_dd > dd_threshold).mean()),
    }
