"""Parameter-combination generation for optimisation and walk-forward (deterministic, seeded).

A range spec is {"min","max","step"} (inclusive; integer if all three are ints, float-safe otherwise) or
{"values": [...]} for a fixed list (choices, booleans).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

METHODS = ("grid", "random")
MAX_COMBINATIONS = 5000


def param_values(spec: dict[str, Any]) -> list[Any]:
    if "values" in spec:
        vals = list(spec["values"])
        if not vals:
            raise ValueError("values must not be empty")
        return vals
    lo, hi, step = spec.get("min"), spec.get("max"), spec.get("step")
    if lo is None or hi is None or step is None:
        raise ValueError("a range needs min, max and step (or values)")
    if not step > 0:
        raise ValueError("step must be > 0")
    if hi < lo:
        raise ValueError("max must be >= min")
    n = int(math.floor((hi - lo) / step + 1e-9)) + 1
    if all(isinstance(x, int) and not isinstance(x, bool) for x in (lo, hi, step)):
        return [lo + i * step for i in range(n)]
    return [round(lo + i * step, 10) for i in range(n)]


def grid_size(ranges: dict[str, dict[str, Any]]) -> int:
    size = 1
    for spec in ranges.values():
        size *= len(param_values(spec))
    return size


def sample_combinations(
    ranges: dict[str, dict[str, Any]],
    method: str = "grid",
    max_iterations: int = 200,
    seed: int = 7,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Combinations to evaluate + info. A grid larger than `max_iterations` (or method "random") is a seeded sample
    WITHOUT replacement, so a re-run with the same seed evaluates exactly the same parameter sets."""
    if method not in METHODS:
        raise ValueError(f"method must be one of {', '.join(METHODS)}")
    if not ranges:
        raise ValueError("no parameters to search")
    if not (1 <= max_iterations <= MAX_COMBINATIONS):
        raise ValueError(f"max_iterations must be in [1, {MAX_COMBINATIONS}]")
    names = list(ranges)
    values = [param_values(ranges[k]) for k in names]
    size = math.prod(len(v) for v in values)

    def decode(flat: int) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, vals in reversed(list(zip(names, values, strict=True))):
            flat, pos = divmod(flat, len(vals))
            out[name] = vals[pos]
        return {k: out[k] for k in names}

    k = min(size, max_iterations)
    if method == "grid" and size <= max_iterations:
        flats = list(range(size))
    else:
        rng = np.random.default_rng(seed)
        flats = [int(x) for x in rng.choice(size, k, replace=False)]
        if method == "grid":
            flats.sort()
    info = {"method": method, "grid_size": size, "n": len(flats), "sampled": len(flats) < size, "seed": int(seed)}
    return [decode(f) for f in flats], info
