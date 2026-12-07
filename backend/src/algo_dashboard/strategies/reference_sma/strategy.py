"""Reference plugin: long-only SMA crossover.

This exists to exercise and document the plugin contract end to end (params
schema, determinism, no lookahead, golden run, valid intents, three modes). It
is **not** a trading recommendation and carries no edge claim; live use is
gated by the M7 promotion rules like any other plugin.

Rules (on completed bars only; ``ctx.history`` already ends at "now"):
  - flat and fast SMA crosses above slow SMA  -> BUY ``qty``
  - long and fast SMA crosses below slow SMA  -> SELL the position
"""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

from ...types import OrderIntent, OrderType, ProductType, Side
from ..base import Strategy


class ReferenceSmaParams(BaseModel):
    fast: int = Field(5, ge=2, le=200, description="Fast SMA length (bars)")
    slow: int = Field(20, ge=3, le=500, description="Slow SMA length (bars); must exceed fast")
    qty: int = Field(1, gt=0, le=100_000, description="Shares per entry")
    product: ProductType = Field(ProductType.INTRADAY, description="INTRADAY flattens at square-off; CNC may be held overnight")

    @model_validator(mode="after")
    def _slow_gt_fast(self) -> ReferenceSmaParams:
        if self.slow <= self.fast:
            raise ValueError("slow must be greater than fast")
        return self


class ReferenceSma(Strategy):
    name = "reference-sma"
    version = "1.0.0"
    summary = "Reference plugin: long-only SMA crossover (contract exemplar, not a trading recommendation)"
    params_model = ReferenceSmaParams
    # capability metadata (validated generically by the platform)
    segments = ("NSE_EQ",)
    timeframes = ("1m", "5m", "15m", "25m", "60m", "daily")
    allows_overnight = True  # only when product=CNC

    def __init__(self, fast: int = 5, slow: int = 20, qty: int = 1, product: ProductType | str = ProductType.INTRADAY) -> None:
        p = ReferenceSmaParams(fast=fast, slow=slow, qty=qty, product=ProductType(product))
        self.fast, self.slow, self.qty, self.product = p.fast, p.slow, p.qty, p.product

    @property
    def warmup_bars(self) -> int:
        return self.slow + 1

    def on_bar(self, ctx) -> list[OrderIntent]:
        out: list[OrderIntent] = []
        for sym, frame in ctx.history.items():
            if len(frame) < self.slow + 1 or ctx.has_pending(sym):
                continue
            close = frame["close"].astype(float)
            fast = close.rolling(self.fast).mean()
            slow = close.rolling(self.slow).mean()
            crossed_up = fast.iloc[-2] <= slow.iloc[-2] and fast.iloc[-1] > slow.iloc[-1]
            crossed_down = fast.iloc[-2] >= slow.iloc[-2] and fast.iloc[-1] < slow.iloc[-1]
            held = ctx.position(sym).quantity
            if held == 0 and crossed_up:
                out.append(self._intent(sym, Side.BUY, self.qty, "sma-cross-up"))
            elif held > 0 and crossed_down:
                out.append(self._intent(sym, Side.SELL, held, "sma-cross-down"))
        return out

    def _intent(self, sym: str, side: Side, qty: int, reason: str) -> OrderIntent:
        return OrderIntent(
            symbol=sym, side=side, quantity=qty, order_type=OrderType.MARKET,
            product=self.product, tag=f"{self.name}:{sym}", reason=reason,
        )
