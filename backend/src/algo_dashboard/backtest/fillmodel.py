"""Backtest fill-realism knobs chosen in the UI (all default to the historical behaviour = no change).

fill_price          "open" (default: market orders fill at the next bar's open) | "close" (next bar's close)
latency_bars        whole bars an order waits before it can fill (0-10); the order's TTL grows by the same amount
spread_bps          full quoted spread; half of it is paid, adversely, on every fill
slippage_vol_mult   extra adverse slippage = mult x mean (high-low)/close of the PRIOR 20 bars (never the fill bar)
max_participation   max share of the fill bar's volume one order may take (0 = off); the rest is dropped and
                    counted as `capped_fills`; a cap below one lot leaves the order waiting until it expires
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

FILL_PRICES = ("open", "close")
_FIELDS = {"fill_price", "latency_bars", "spread_bps", "slippage_vol_mult", "max_participation"}


class FillModelError(ValueError):
    """Raised for an invalid fill-model configuration."""


@dataclass(frozen=True)
class FillModel:
    fill_price: str = "open"
    latency_bars: int = 0
    spread_bps: float = 0.0
    slippage_vol_mult: float = 0.0
    max_participation: float = 0.0

    def __post_init__(self) -> None:
        if self.fill_price not in FILL_PRICES:
            raise FillModelError(f"fill_price must be one of {', '.join(FILL_PRICES)}")
        if not (isinstance(self.latency_bars, int) and 0 <= self.latency_bars <= 10):
            raise FillModelError("latency_bars must be an integer in [0, 10]")
        if not (0 <= self.spread_bps <= 1000):
            raise FillModelError("spread_bps must be within [0, 1000]")
        if not (0 <= self.slippage_vol_mult <= 10):
            raise FillModelError("slippage_vol_mult must be within [0, 10]")
        if not (0 <= self.max_participation <= 1):
            raise FillModelError("max_participation must be within [0, 1]")

    @property
    def extra_pct_fixed(self) -> float:
        """Half-spread as a price fraction."""
        return self.spread_bps / 2.0 / 10_000.0

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> FillModel:
        if not raw:
            return cls()
        if not isinstance(raw, dict):
            raise FillModelError("fill_model must be an object")
        unknown = set(raw) - _FIELDS
        if unknown:
            raise FillModelError(f"unknown fill_model field {min(unknown)!r}")
        try:
            return cls(
                fill_price=str(raw.get("fill_price", "open")),
                latency_bars=int(raw.get("latency_bars", 0)),
                spread_bps=float(raw.get("spread_bps", 0.0)),
                slippage_vol_mult=float(raw.get("slippage_vol_mult", 0.0)),
                max_participation=float(raw.get("max_participation", 0.0)),
            )
        except (TypeError, ValueError) as exc:
            if isinstance(exc, FillModelError):
                raise
            raise FillModelError(f"invalid fill_model value: {exc}") from exc

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
