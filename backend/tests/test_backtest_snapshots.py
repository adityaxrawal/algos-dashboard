"""Golden-master snapshots of the FULL backtest output for every registered plugin (python-doctor refactor safety net).

The hand-verified `golden_*_expected.json` fixtures pin a few trades at zero cost. These snapshots pin everything the
engine produces — orders, fills, trades, equity curve, metrics, final cash/positions, skip and reject counts — on the
plugin contract's seeded synthetic data, under three engine configurations that between them exercise costs, the
RiskManager gate, fill latency/spread/participation, sizing, intraday square-off, max-hold and option spread ticks.

They are machine-generated, not hand-verified: their only claim is "behaviour did not change". A refactor must keep
them byte-identical. After an INTENDED behaviour change, regenerate and review the diff:

    UPDATE_SNAPSHOTS=1 .venv/bin/pytest backend/tests/test_backtest_snapshots.py
"""

from __future__ import annotations

import dataclasses
import enum
import json
import math
import os
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from test_plugin_contract import PLUGINS, ZERO, _data, _make

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.backtest.fillmodel import FillModel
from algo_dashboard.execution.risk import RiskLimits, RiskManager
from algo_dashboard.sizing import SizingConfig

SNAP_DIR = Path(__file__).parent / "fixtures" / "snapshots"
UPDATE = os.environ.get("UPDATE_SNAPSHOTS") == "1"
FLOAT_DP = 9


def _risk() -> RiskManager:
    """Tight enough to reject some orders on the synthetic data, so RiskManager.approve is part of the snapshot."""
    limits = RiskLimits(
        max_loss_per_day_inr=5_000.0, max_loss_per_week_inr=15_000.0, max_loss_per_trade_inr=0.0, max_positions=2,
        max_orders_per_min=1_000, max_orders_per_day=1_000, entry_start=time(0, 0), entry_end=time(23, 59, 59),
        allow_overnight=True, allow_short_options=True,
    )
    return RiskManager(limits=limits, daily_pnl_date=date(2000, 1, 1), weekly_iso=(2000, 1))


VARIANTS: dict[str, tuple[int, Any]] = {
    # name -> (data seed, engine factory)
    "zero": (1, lambda insts: BacktestEngine(insts, cost_model=ZERO, starting_capital=1_000_000.0, allow_overnight=True,
                                             allow_short_options=True)),
    "real": (4, lambda insts: BacktestEngine(insts, cost_model=CostModel(), starting_capital=1_000_000.0, risk=_risk(),
                                             fill_model=FillModel(latency_bars=1, spread_bps=5.0),
                                             force_intraday_squareoff=True, enforce_max_hold=True,
                                             allow_overnight=True, allow_short_options=True, option_spread_ticks=2.0)),
    "sized": (5, lambda insts: BacktestEngine(insts, cost_model=CostModel(), starting_capital=500_000.0,
                                              sizing=SizingConfig(mode="pct_equity", value=20.0, max_position_pct=50.0),
                                              fill_model=FillModel(fill_price="close", max_participation=0.5),
                                              allow_overnight=True, allow_short_options=True)),
}


def _norm(v: Any) -> Any:
    if isinstance(v, enum.Enum):
        return _norm(v.value)
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, (float, np.floating, Decimal)):
        f = float(v)
        return None if math.isnan(f) else (str(f) if math.isinf(f) else round(f, FLOAT_DP))
    if isinstance(v, (pd.Timestamp, datetime, date, time)):
        return str(v)
    if v is None or v is pd.NaT:
        return None
    if isinstance(v, dict):
        return {str(k): _norm(x) for k, x in sorted(v.items(), key=lambda kv: str(kv[0]))}
    if isinstance(v, (list, tuple, set)):
        items = [_norm(x) for x in v]
        return sorted(items, key=json.dumps) if isinstance(v, set) else items
    if dataclasses.is_dataclass(v):
        return _norm(dataclasses.asdict(v))
    if isinstance(v, pd.Series):
        return [[_norm(k), _norm(x)] for k, x in v.items()]
    if isinstance(v, pd.DataFrame):
        return {"columns": [str(c) for c in v.columns], "rows": [[_norm(x) for x in row] for row in v.itertuples(index=False)]}
    return str(v)


def _snapshot(result) -> dict[str, Any]:
    return {
        "metrics": _norm(result.metrics.__dict__),
        "final_cash": _norm(result.final_cash),
        "final_positions": _norm(result.final_positions),
        "skipped_trades": _norm(result.skipped_trades),
        "skip_log": _norm(result.skip_log),
        "rejected_count": _norm(result.rejected_count),
        "trades": _norm(result.trades),
        "orders": _norm(result.orders),
        "fills": _norm(result.fills),
        "equity": _norm(result.equity),
    }


def _run(pid: str, variant: str) -> dict[str, Any]:
    seed, factory = VARIANTS[variant]
    insts, data = _data(pid, seed)
    sig = next(iter(data))
    return _snapshot(factory(insts).run(_make(pid), data, benchmark=data[sig]))


@pytest.mark.parametrize("variant", list(VARIANTS))
@pytest.mark.parametrize("pid", PLUGINS)
def test_full_output_matches_snapshot(pid, variant):
    path = SNAP_DIR / f"{pid.replace('-', '_')}__{variant}.json"
    got = _run(pid, variant)
    if UPDATE:
        SNAP_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(got, indent=1, sort_keys=True) + "\n")
        return
    assert path.exists(), f"missing snapshot {path.name}: run with UPDATE_SNAPSHOTS=1 and review it"
    want = json.loads(path.read_text())
    for key in want:  # one key at a time, so a failure names what changed
        assert got[key] == want[key], f"{pid}/{variant}: '{key}' changed"
    assert set(got) == set(want)


def test_snapshots_exercise_the_engine():
    """The safety net is only as good as its coverage: across all runs there must be trades, costs, risk rejections
    and skipped orders, or the snapshots would not catch a regression in those paths."""
    trades = rejected = costly = 0
    for path in SNAP_DIR.glob("*__*.json"):
        snap = json.loads(path.read_text())
        trades += len(snap["trades"]["rows"])
        rejected += snap["rejected_count"] or 0
        if "__zero" not in path.name and snap["trades"]["rows"]:
            costly += 1
    assert trades > 0 and costly > 0 and rejected > 0, (trades, costly, rejected)
