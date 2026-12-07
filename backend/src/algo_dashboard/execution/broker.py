"""Broker abstraction: paper and live implement the same interface so the
strategy code path never changes between modes."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from ..types import Fill, Instrument, OrderIntent, OrderType, Side


@dataclass
class OrderResult:
    ok: bool
    order_id: str = ""
    message: str = ""
    fill: Fill | None = None

    @property
    def pending(self) -> bool:
        """Accepted by the venue but not yet filled (no Fill returned)."""
        return self.ok and self.fill is None


class Broker(ABC):
    @abstractmethod
    def place(
        self,
        intent: OrderIntent,
        instrument: Instrument,
        ref_price: float,
        timeout_s: float | None = None,
    ) -> OrderResult:
        """Submit an order. `instrument` carries the venue security_id/segment;
        `ref_price` is the best known market price (LTP)."""

    @abstractmethod
    def cancel(self, order_id: str) -> bool:
        ...

    @abstractmethod
    def open_orders(self) -> list[dict]:
        ...

    @abstractmethod
    def positions(self) -> dict[str, int]:
        """symbol -> signed quantity"""

    def close_all(
        self, prices: dict[str, float], instruments: dict[str, Instrument]
    ) -> list[OrderResult]:
        results = []
        for sym, qty in self.positions().items():
            if qty == 0:
                continue
            side = Side.SELL if qty > 0 else Side.BUY
            results.append(
                self.place(
                    OrderIntent(symbol=sym, side=side, quantity=abs(qty), order_type=OrderType.MARKET),
                    instruments[sym],
                    prices.get(sym, 0.0),
                )
            )
        return results
