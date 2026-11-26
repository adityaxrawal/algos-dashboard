"""Paper broker: simulates fills at LTP ± slippage with the full cost model.

Used for both backtests (via BacktestEngine) and live paper trading (frozen
LTP from the Dhan market feed).
"""

from __future__ import annotations

import logging

import pandas as pd

from ..backtest.costs import CostModel
from ..types import Fill, Instrument, OrderIntent, OrderType, ProductType, Side
from .broker import Broker, OrderResult

logger = logging.getLogger(__name__)


class PaperBroker(Broker):
    def __init__(
        self,
        starting_capital: float = 300_000.0,
        cost_model: CostModel | None = None,
        margin_rates: dict[str, float] | None = None,
    ) -> None:
        self.cash = starting_capital
        self.costs = cost_model or CostModel()
        self.margin_rates = margin_rates or {}
        self._margin_rates: dict[str, float] = dict(self.margin_rates)
        self._positions: dict[str, int] = {}
        self._avg: dict[str, float] = {}
        self._orders: list[dict] = []
        self._fills: list[Fill] = []
        self._seq = 0

    # ---- Broker interface -------------------------------------------------

    def place(self, intent: OrderIntent, instrument: Instrument, ref_price: float) -> OrderResult:
        self._seq += 1
        order_id = f"paper-{self._seq}"
        price = self._fill_price(intent, ref_price)
        if price is None:
            self._orders.append({"order_id": order_id, "status": "rejected", "reason": "no ref price", "intent": intent})
            return OrderResult(False, order_id, "no reference price")

        margin_rate = instrument.margin_pct if instrument is not None else self.margin_rates.get(intent.symbol, 1.0)
        self._margin_rates[intent.symbol] = margin_rate

        costs = self.costs.fill_cost(
            price,
            intent.quantity,
            intent.side.value,
            intent.product,
            segment=instrument.segment if instrument is not None else _segment_of(intent),
            instrument_type=instrument.instrument_type if instrument is not None else "EQUITY",
        )
        total_cost = sum(costs.values())
        signed = intent.quantity * intent.side.sign
        prev = self._positions.get(intent.symbol, 0)
        new_qty = prev + signed
        avg = self._avg.get(intent.symbol, price)

        # Cash accounting. Closing/reducing fills are always allowed — a lack of
        # free cash must never trap an open position. Only opening / increasing
        # exposure (including the leftover side of a reversal) needs capital.
        if prev == 0 or prev * signed > 0:
            delta = -(price * intent.quantity * margin_rate + total_cost)
            if self.cash + delta < 0:
                self._orders.append({"order_id": order_id, "status": "rejected", "reason": "insufficient capital"})
                return OrderResult(False, order_id, "insufficient capital")
            self.cash += delta
            if prev == 0:
                self._avg[intent.symbol] = price
            else:  # scale-in: weighted average entry
                self._avg[intent.symbol] = (avg * abs(prev) + price * intent.quantity) / (abs(prev) + intent.quantity)
        elif abs(signed) <= abs(prev):
            # pure reduce / close: release margin on the closed part, realize PnL
            closed = intent.quantity
            direction = 1 if prev > 0 else -1
            self.cash += closed * avg * margin_rate + (price - avg) * closed * direction - total_cost
            if new_qty == 0:
                self._avg.pop(intent.symbol, None)
        else:
            # reversal: close the old position, open the leftover at this price
            closed = abs(prev)
            direction = 1 if prev > 0 else -1
            leftover = abs(new_qty)
            delta = (
                closed * avg * margin_rate
                + (price - avg) * closed * direction
                - total_cost
                - price * leftover * margin_rate
            )
            if self.cash + delta < 0:
                self._orders.append({"order_id": order_id, "status": "rejected", "reason": "insufficient capital"})
                return OrderResult(False, order_id, "insufficient capital")
            self.cash += delta
            self._avg[intent.symbol] = price  # leftover opens here

        self._positions[intent.symbol] = new_qty

        fill = Fill(
            symbol=intent.symbol,
            side=intent.side,
            quantity=intent.quantity,
            price=price,
            timestamp=pd.Timestamp.now(tz="Asia/Kolkata"),
            costs=costs,
            tag=intent.tag,
        )
        self._fills.append(fill)
        self._orders.append({"order_id": order_id, "status": "filled", "intent": intent, "fill": fill})
        logger.info("PAPER FILL %s %s x%d @ %.2f", intent.side.value, intent.symbol, intent.quantity, price)
        return OrderResult(True, order_id, "filled", fill=fill)

    def cancel(self, order_id: str) -> bool:
        return True  # paper orders fill instantly

    def open_orders(self) -> list[dict]:
        return [o for o in self._orders if o.get("status") == "open"]

    def positions(self) -> dict[str, int]:
        return {s: q for s, q in self._positions.items() if q != 0}

    # ---- introspection ----------------------------------------------------

    @property
    def fills(self) -> list[Fill]:
        return list(self._fills)

    def equity(self, prices: dict[str, float]) -> float:
        value = self.cash
        for sym, qty in self._positions.items():
            if qty and sym in prices:
                rate = self._margin_rates.get(sym, 1.0)
                avg = self._avg.get(sym, prices[sym])
                value += abs(qty) * avg * rate + (prices[sym] - avg) * qty
        return value

    def _fill_price(self, intent: OrderIntent, ref_price: float) -> float | None:
        if ref_price <= 0:
            return None
        if intent.order_type == OrderType.MARKET:
            return self.costs.slippage_price(ref_price, intent.side.value)
        if intent.order_type == OrderType.LIMIT and intent.limit_price:
            if intent.side == Side.BUY and ref_price <= intent.limit_price:
                return self.costs.slippage_price(ref_price, intent.side.value)
            if intent.side == Side.SELL and ref_price >= intent.limit_price:
                return self.costs.slippage_price(ref_price, intent.side.value)
            return None
        if intent.order_type == OrderType.STOP_MARKET and intent.stop_price:
            triggered = (intent.side == Side.BUY and ref_price >= intent.stop_price) or (
                intent.side == Side.SELL and ref_price <= intent.stop_price
            )
            return self.costs.slippage_price(ref_price, intent.side.value) if triggered else None
        return self.costs.slippage_price(ref_price, intent.side.value)


def _segment_of(intent: OrderIntent):
    from ..types import Segment

    return Segment.NSE_FNO if intent.product == ProductType.MARGIN else Segment.NSE_EQ
