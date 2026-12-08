"""Fixed execution parameters shared by the index-signal option-buying strategies (plan §6: not in any grid)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class IndexOptionParams(BaseModel):
    moneyness: int = Field(1, ge=0, le=3, description="Strikes in the money from ATM (fixed at 1 in the library)")
    risk_pct: float = Field(1.0, gt=0, le=5.0, description="Risk per trade, % of equity at entry (prereg decides: 1 % or the ₹9,000 per-position cap = 3.6 % of the F&O sleeve)")
