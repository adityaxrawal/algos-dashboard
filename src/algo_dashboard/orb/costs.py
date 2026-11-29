"""Transaction-cost surface for ORB runs.

The charge schedule itself is the shared, Decimal-exact "Budget-2026"
`CostModel` (brokerage, STT, GST, stamp duty, SEBI turnover, exchange
transaction charges) — re-used, not duplicated, per approved Q11-A. This
module is the thin ORB-facing wrapper: it pins the slippage model and
aggregates per-charge totals from fill logs for the analytics report.
"""

from __future__ import annotations

import pandas as pd

from ..backtest.costs import CostModel


def orb_cost_model(fill_slippage_bps: float) -> CostModel:
    """Cost model for an ORB run: Budget-2026 charges + per-side fill slippage."""
    return CostModel(slippage_pct=max(float(fill_slippage_bps), 0.0) / 10_000.0)


CHARGE_COLUMNS = ("brokerage", "stt", "gst", "stamp_duty", "sebi_turnover", "exchange_txn", "dp_charge")


def charge_totals(fills: pd.DataFrame) -> dict[str, float]:
    """Aggregate per-charge totals from the engine's fill log (0 where absent)."""
    totals = {c: 0.0 for c in CHARGE_COLUMNS}
    if fills is None or fills.empty:
        return totals
    for c in CHARGE_COLUMNS:
        if c in fills.columns:
            totals[c] = float(fills[c].astype(float).sum())
    return totals
