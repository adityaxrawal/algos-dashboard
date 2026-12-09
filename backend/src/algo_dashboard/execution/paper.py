"""Paper broker: simulates fills at LTP ± slippage with the full cost model.

Used for both backtests (via BacktestEngine) and live paper trading (frozen
LTP from the Dhan market feed).
"""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd

from ..accounting import apply_fill_accounting
from ..backtest.costs import CostModel
from ..types import Fill, Instrument, OrderIntent, OrderType, ProductType, Side
from .broker import Broker, OrderResult

logger = logging.getLogger(__name__)


class PaperBroker(Broker):
    def __init__(
        self,
        starting_capital: float = 1_000_000.0,
        cost_model: CostModel | None = None,
        margin_rates: dict[str, float] | None = None,
        touch: Any = None,
    ) -> None:
        # M31.4: `touch(instrument, side, qty) -> price | None` prices marketable orders at the quote depth
        self.touch = touch
        self.cash = starting_capital
        self.costs = cost_model or CostModel()
        self.margin_rates = margin_rates or {}
        self._margin_rates: dict[str, float] = dict(self.margin_rates)
        self._positions: dict[str, int] = {}
        self._avg: dict[str, float] = {}
        self._orders: list[dict] = []
        self._fills: list[Fill] = []
        self._seq = 0
        self._dp_charged: set[tuple[object, str]] = set()

    # ---- Broker interface -------------------------------------------------

    def place(
        self,
        intent: OrderIntent,
        instrument: Instrument,
        ref_price: float,
        timeout_s: float | None = None,
    ) -> OrderResult:
        self._seq += 1
        order_id = f"paper-{self._seq}"
        tick_size = instrument.tick_size if instrument is not None else 0.05
        price, touched = self._touch_price(intent, instrument, ref_price)
        if not touched:
            price = self._fill_price(intent, ref_price, tick_size=tick_size)
        if price is None:
            self._orders.append({"order_id": order_id, "status": "rejected", "reason": "no ref price", "intent": intent})
            return OrderResult(False, order_id, "no reference price")

        margin_rate = instrument.margin_pct if instrument is not None else self.margin_rates.get(intent.symbol, 1.0)
        self._margin_rates[intent.symbol] = margin_rate

        fill_ts = pd.Timestamp.now(tz="Asia/Kolkata")
        is_deriv = instrument.is_deriv if instrument is not None else (intent.product == ProductType.MARGIN)
        dp_key = (fill_ts.date(), intent.symbol)
        charge_dp = (not is_deriv) and intent.product == ProductType.CNC and intent.side == Side.SELL and (dp_key not in self._dp_charged)
        costs = self.costs.fill_cost(
            price,
            intent.quantity,
            intent.side.value,
            intent.product,
            segment=instrument.segment if instrument is not None else _segment_of(intent),
            instrument_type=instrument.instrument_type if instrument is not None else "EQUITY",
            charge_dp=charge_dp,
        )
        if charge_dp and costs.get("dp_charge", 0.0) > 0:
            self._dp_charged.add(dp_key)
        total_cost = sum(costs.values())
        prev = self._positions.get(intent.symbol, 0)
        avg = self._avg.get(intent.symbol, price)
        acc = apply_fill_accounting(
            prev_qty=prev,
            prev_avg=avg,
            fill_qty=intent.quantity,
            side_sign=intent.side.sign,
            price=price,
            total_cost=total_cost,
            margin_rate=margin_rate,
        )

        # Cash accounting. Closing/reducing fills are always allowed — a lack of
        # free cash must never trap an open position. Only opening / increasing
        # exposure (including the leftover side of a reversal) needs capital.
        if (acc.opened_or_scaled or acc.reversed_side) and self.cash + acc.cash_delta < 0:
            self._orders.append({"order_id": order_id, "status": "rejected", "reason": "insufficient capital"})
            return OrderResult(False, order_id, "insufficient capital")
        self.cash += acc.cash_delta
        if acc.new_qty == 0:
            self._avg.pop(intent.symbol, None)
        else:
            self._avg[intent.symbol] = acc.new_avg_price
        self._positions[intent.symbol] = acc.new_qty

        fill = Fill(
            symbol=intent.symbol,
            side=intent.side,
            quantity=intent.quantity,
            price=price,
            timestamp=fill_ts,
            costs=costs,
            tag=intent.tag,
            touch=touched,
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

    def _touch_price(self, intent: OrderIntent, instrument: Instrument, ref_price: float) -> tuple[float | None, bool]:
        """(price, True) when the quote depth prices this order; (None, False) = use the cost model. A LIMIT fills only
        when the touch crosses it, a STOP only once triggered on the reference price."""
        if self.touch is None or instrument is None or ref_price <= 0:
            return None, False
        if intent.order_type == OrderType.STOP_MARKET and intent.stop_price:
            hit = (intent.side == Side.BUY and ref_price >= intent.stop_price) or (intent.side == Side.SELL and ref_price <= intent.stop_price)
            if not hit:
                return None, False
        px = self.touch(instrument, intent.side.value, intent.quantity)
        if px is None:
            return None, False
        if intent.order_type == OrderType.LIMIT and intent.limit_price:
            ok = px <= intent.limit_price if intent.side == Side.BUY else px >= intent.limit_price
            return (px, True) if ok else (None, True)
        return px, True

    def _fill_price(self, intent: OrderIntent, ref_price: float, tick_size: float = 0.05) -> float | None:
        if ref_price <= 0:
            return None
        if intent.order_type == OrderType.MARKET:
            return self.costs.slippage_price(ref_price, intent.side.value, tick_size=tick_size)
        if intent.order_type == OrderType.LIMIT and intent.limit_price:
            if intent.side == Side.BUY and ref_price <= intent.limit_price:
                return self.costs.slippage_price(ref_price, intent.side.value, tick_size=tick_size)
            if intent.side == Side.SELL and ref_price >= intent.limit_price:
                return self.costs.slippage_price(ref_price, intent.side.value, tick_size=tick_size)
            return None
        if intent.order_type == OrderType.STOP_MARKET and intent.stop_price:
            triggered = (intent.side == Side.BUY and ref_price >= intent.stop_price) or (
                intent.side == Side.SELL and ref_price <= intent.stop_price
            )
            return self.costs.slippage_price(ref_price, intent.side.value, tick_size=tick_size) if triggered else None
        return self.costs.slippage_price(ref_price, intent.side.value, tick_size=tick_size)


def _segment_of(intent: OrderIntent):
    from ..types import Segment

    return Segment.NSE_FNO if intent.product == ProductType.MARGIN else Segment.NSE_EQ
