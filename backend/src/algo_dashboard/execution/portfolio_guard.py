"""Portfolio-level concentration cap across ALL active deployments.

Every deployment has its own RiskManager and (soon) its own process, so the only shared truth is the database. The guard reads the
other active deployments' recorded positions (`positions`, keyed by deployment id) and refuses an order that would take the
combined gross value in one symbol above `max_symbol_concentration_pct` of the combined capital of the active deployments.
Risk-reducing orders are never blocked (RiskManager only calls the guard for orders that increase exposure).

Valuation: other deployments at their cost basis (qty x avg price) — an approximation, since their live marks live in other loops;
this deployment's own position and the new order at the order's reference price.
"""

from __future__ import annotations

from typing import Any

from ..db import Database
from ..types import OrderIntent

ACTIVE = ("preflight", "running", "pausing", "paused", "stopping")


class SymbolConcentrationGuard:
    def __init__(self, db: Database, deployment_id: str, pct: float) -> None:
        self.db, self.deployment_id, self.pct = db, deployment_id, float(pct)

    def _others_and_capital(self, symbol: str) -> tuple[float, float]:
        marks = ",".join("?" for _ in ACTIVE)
        with self.db.connection() as conn:
            others = conn.execute(
                f"SELECT COALESCE(SUM(ABS(p.qty) * p.avg_price), 0) AS v FROM positions p JOIN deployments d ON d.deployment_id = p.run_id "  # nosec B608 - placeholders / constant identifiers only
                f"WHERE p.symbol = ? AND d.state IN ({marks}) AND d.deployment_id != ?", (symbol, *ACTIVE, self.deployment_id)).fetchone()["v"]
            capital = conn.execute(
                f"SELECT COALESCE(SUM(CAST(capital AS REAL)), 0) AS c FROM deployments WHERE state IN ({marks}) OR deployment_id = ?",  # nosec B608 - placeholders / constant identifiers only
                (*ACTIVE, self.deployment_id)).fetchone()["c"]
        return float(others), float(capital)

    def check(self, intent: OrderIntent, price: float, held: int) -> str | None:
        """Reason to refuse an exposure-increasing order, else None. `held` = this deployment's signed position."""
        if price <= 0 or self.pct <= 0:
            return None
        signed = intent.quantity * intent.side.sign
        after_qty = abs(held + signed)  # position this deployment would hold after the order (a flip counts what is left)
        others, capital = self._others_and_capital(intent.symbol)
        exposure = others + after_qty * price
        cap = capital * self.pct / 100.0
        if capital > 0 and exposure > cap + 1e-9:
            return (f"symbol concentration: {intent.symbol} would be ₹{exposure:,.0f} across active deployments, above "
                    f"{self.pct:g}% of their ₹{capital:,.0f} capital (cap ₹{cap:,.0f})")
        return None


def build_portfolio_check(db: Database, deployment: dict[str, Any]):
    """RiskManager.portfolio_check for a deployment, or None when no concentration cap is configured."""
    pct = (deployment.get("portfolio_limits") or {}).get("max_symbol_concentration_pct")
    if not pct:
        return None
    return SymbolConcentrationGuard(db, deployment["deployment_id"], float(pct)).check
