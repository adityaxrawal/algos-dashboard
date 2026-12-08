"""M28 — every strategy prereg with a gate-spec runs as written: it parses, names a registered plugin of the same
version, and every grid point (with the fixed and per-underlying parameters) constructs that plugin."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from algo_dashboard.research.gate_spec import parse_prereg
from algo_dashboard.strategies import registry

registry.discover()
PREREG = Path(__file__).resolve().parents[2] / "docs" / "research" / "prereg"
SPECS = sorted(p for p in PREREG.glob("*.md") if p.stem != "README" and "```gate-spec" in p.read_text(encoding="utf-8"))


def test_the_library_preregs_are_there():
    ids = {p.stem for p in SPECS}
    assert {"idx-orb", "idx-pdhl", "idx-supertrend", "idx-bb-rsi", "idx-gap", "opt-straddle", "opt-weekly-credit",
            "fut-trend", "stk-orb", "stk-vwap-rev"} <= ids


@pytest.mark.parametrize("path", SPECS, ids=lambda p: p.stem)
def test_every_grid_point_constructs_the_plugin(path):
    spec = parse_prereg(path.read_text(encoding="utf-8"))
    cls = registry.get(spec.strategy)
    assert cls.version == spec.version
    runs = [spec.for_underlying(u) for u in spec.underlyings()] if len(spec.underlyings()) > 1 else [spec.for_underlying(None)]
    for run in runs:
        keys = list(run.grid)
        for combo in itertools.product(*(run.grid[k] for k in keys)):
            cls(**{**run.fixed_params, **dict(zip(keys, combo, strict=True))})
