"""Shared domain types for the algo engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum

import pandas as pd


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"

    @property
    def sign(self) -> int:
        return 1 if self is Side.BUY else -1


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP_MARKET = "STOP_MARKET"
    STOP_LIMIT = "STOP_LIMIT"


class ProductType(str, Enum):
    """Dhan product types. CNC = delivery, INTRADAY = MIS, MARGIN = NRML."""

    CNC = "CNC"
    INTRADAY = "INTRADAY"
    MARGIN = "MARGIN"


class Segment(str, Enum):
    NSE_EQ = "NSE_EQ"
    NSE_FNO = "NSE_FNO"
    IDX_I = "IDX_I"


@dataclass(frozen=True)
class Instrument:
    """Tradable instrument spec. Lot size and margin decide buying-power checks."""

    security_id: str
    symbol: str
    segment: Segment
    instrument_type: str  # EQUITY | FUTIDX | OPTIDX | FUTSTK | OPTSTK
    lot_size: int = 1
    margin_pct: float = 1.0  # fraction of notional required as capital (1.0 = cash)
    tick_size: float = 0.05
    underlying: str = ""
    expiry: date | None = None
    freeze_qty: int = 0

    @property
    def is_deriv(self) -> bool:
        return self.instrument_type != "EQUITY"


@dataclass
class OrderIntent:
    """What a strategy wants to do. Converted to broker orders after risk checks."""

    symbol: str
    side: Side
    quantity: int  # in units (shares / qty), always > 0
    order_type: OrderType = OrderType.MARKET
    limit_price: float | None = None
    stop_price: float | None = None
    product: ProductType = ProductType.INTRADAY
    tag: str = ""  # strategy id / trade id, becomes Dhan correlationId
    reason: str = ""
    # Strategy-side attribution/risk metadata (JSON-safe). Carried into fills/trades
    # rows verbatim. `risk_stop` is consulted by RiskManager's per-trade risk cap for
    # MARKET entries whose protective stop is managed by the strategy, not the broker.
    meta: dict = field(default_factory=dict)


@dataclass
class Fill:
    symbol: str
    side: Side
    quantity: int
    price: float
    timestamp: pd.Timestamp
    costs: dict[str, float] = field(default_factory=dict)
    tag: str = ""
    ref_price: float | None = None  # market price when the order was sent (slippage = fill price vs this)
    touch: bool = False  # M31.4: a paper fill priced at the quote's depth (measured slippage), not by the cost model

    @property
    def notional(self) -> float:
        return self.price * self.quantity

    @property
    def total_cost(self) -> float:
        return sum(self.costs.values())


@dataclass
class Position:
    symbol: str
    quantity: int = 0  # signed: >0 long, <0 short
    avg_price: float = 0.0
    product: ProductType = ProductType.INTRADAY
    tag: str = ""
    opened_at: pd.Timestamp | None = None
    entry_costs: float = 0.0

    @property
    def is_open(self) -> bool:
        return self.quantity != 0

    def unrealized(self, price: float) -> float:
        return (price - self.avg_price) * self.quantity


@dataclass
class Trade:
    """A round turn: entry fill(s) to exit fill(s) on one symbol+tag."""

    symbol: str
    tag: str
    side: Side  # direction of the entry
    quantity: int
    entry_price: float
    exit_price: float
    entry_ts: pd.Timestamp
    exit_ts: pd.Timestamp
    gross_pnl: float
    costs: float
    reason: str = ""

    @property
    def net_pnl(self) -> float:
        return self.gross_pnl - self.costs
