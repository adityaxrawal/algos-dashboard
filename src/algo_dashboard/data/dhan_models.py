"""Typed Pydantic v2 models for DhanHQ v2.6 REST & WebSocket payloads.

Unknown or missing required fields fail loudly with `ValidationError` so API
schema drift is detected immediately rather than silently corrupting state.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProfileResponse(_StrictModel):
    dhanClientId: str
    tokenValidity: str
    activeSegment: str = ""
    ddpi: str = ""
    mtf: str = ""
    dataPlan: str = ""
    dataValidity: str = ""


class FundLimitResponse(_StrictModel):
    dhanClientId: str
    availabelBalance: float  # Dhan API spelling
    sodLimit: float = 0.0
    collateralAmount: float = 0.0
    receiveableAmount: float = 0.0  # Dhan API spelling
    utilizedAmount: float = 0.0
    blockedPayoutAmount: float = 0.0
    withdrawableBalance: float = 0.0


class KillSwitchResponse(_StrictModel):
    dhanClientId: str
    killSwitchStatus: str


class KillSwitchUpdateResponse(_StrictModel):
    killSwitchStatus: str


class IpGetItem(_StrictModel):
    primaryIP: str | None = None
    secondaryIP: str | None = None
    modifyDatePrimary: str | None = None
    modifyDateSecondary: str | None = None
    # observed on the live endpoint (2026-11-30): Dhan reports its own view
    # of the egress IP + whether order APIs are allowed for this IP.
    detectedIP: str | None = None
    ipMatchStatus: str | None = None  # MATCH | MISMATCH
    ordersAllowed: bool | None = None
    message: str | None = None
    status: str | None = None


class MarginCalculatorResponse(_StrictModel):
    totalMargin: float
    spanMargin: float = 0.0
    exposureMargin: float = 0.0
    availableBalance: float = 0.0
    variableMargin: float = 0.0
    insufficientBalance: float = 0.0
    brokerage: float = 0.0
    leverage: str = ""


class CandlePayload(_StrictModel):
    open: list[float] = Field(default_factory=list)
    high: list[float] = Field(default_factory=list)
    low: list[float] = Field(default_factory=list)
    close: list[float] = Field(default_factory=list)
    volume: list[float] = Field(default_factory=list)
    timestamp: list[float] = Field(default_factory=list)
    open_interest: list[float] = Field(default_factory=list)
    oi: list[float] = Field(default_factory=list)


class RollingOptionLeg(_StrictModel):
    open: list[float] = Field(default_factory=list)
    high: list[float] = Field(default_factory=list)
    low: list[float] = Field(default_factory=list)
    close: list[float] = Field(default_factory=list)
    volume: list[float] = Field(default_factory=list)
    iv: list[float] = Field(default_factory=list)
    oi: list[float] = Field(default_factory=list)
    spot: list[float] = Field(default_factory=list)
    strike: list[float] = Field(default_factory=list)
    timestamp: list[float] = Field(default_factory=list)


class RollingOptionData(_StrictModel):
    ce: RollingOptionLeg | None = None
    pe: RollingOptionLeg | None = None


class RollingOptionResponse(_StrictModel):
    data: RollingOptionData


class MarketFeedResponse(_StrictModel):
    data: dict[str, dict[str, dict[str, Any]]] = Field(default_factory=dict)
    status: str


class OrderAckResponse(_StrictModel):
    orderId: str
    orderStatus: str


class OrderBookItem(BaseModel):
    """Order details from GET /orders, GET /orders/{id}, GET /orders/external/{cid}."""

    model_config = ConfigDict(extra="allow")

    dhanClientId: str | None = None
    orderId: str
    exchangeOrderId: str | None = None
    correlationId: str | None = None
    orderStatus: str
    transactionType: str
    exchangeSegment: str
    productType: str
    orderType: str
    validity: str = "DAY"
    tradingSymbol: str | None = None
    securityId: str
    quantity: int
    disclosedQuantity: int = 0
    price: float = 0.0
    triggerPrice: float = 0.0
    afterMarketOrder: bool = False
    remainingQuantity: int | None = None
    filledQty: int | None = None
    averageTradedPrice: float | None = None
    tradedPrice: float | None = None
    tradedQuantity: int | None = None
    omsErrorCode: str | None = None
    omsErrorDescription: str | None = None
    algoId: str | None = None


class PositionItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    securityId: str
    tradingSymbol: str = ""
    exchangeSegment: str = ""
    productType: str = ""
    positionType: str = ""
    netQty: int = 0
    buyAvg: float = 0.0
    sellAvg: float = 0.0
    costPrice: float = 0.0
    realizedProfit: float = 0.0
    unrealizedProfit: float = 0.0


class TradeItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    dhanClientId: str | None = None
    orderId: str
    exchangeOrderId: str | None = None
    exchangeTradeId: str | None = None
    transactionType: str
    exchangeSegment: str
    productType: str
    orderType: str = ""
    tradingSymbol: str = ""
    securityId: str = ""
    tradedQuantity: int
    tradedPrice: float
    exchangeTime: str | None = None
