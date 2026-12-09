"""Pydantic request bodies for /api/v1 (OpenAPI schema source)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class IngestSymbol(BaseModel):
    model_config = ConfigDict(extra="ignore")

    symbol: str
    segment: str
    instrument: str
    security_id: str = ""


class IngestRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    symbols: list[IngestSymbol]
    timeframe: str
    from_: str = Field(alias="from")
    to: str
    on_gap: str = "fill"


class InstrumentSyncRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    segments: list[str] | None = None
    refresh: bool = True


class CredentialsRequest(BaseModel):
    """Write-only credential body — values are never echoed back or logged."""

    model_config = ConfigDict(extra="ignore")

    client_id: str
    access_token: str


class WatchlistCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str


class WatchlistUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    instrument_ids: list[str] | None = None


class BacktestSymbol(BaseModel):
    model_config = ConfigDict(extra="ignore")

    symbol: str
    segment: str = "NSE_EQ"
    instrument: str = "EQUITY"
    security_id: str = ""


class BacktestRequest(BaseModel):
    """BT-01 body — the engine-supported subset of the DASHBOARD_SPEC §6.1
    catalogue (session/sizing/risk fields beyond this land with the plugin
    milestone as engine capabilities are exposed)."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    strategy_id: str
    symbols: list[BacktestSymbol] = []
    timeframe: str
    from_: str = Field(alias="from")
    to: str
    initial_capital: str = "1000000"
    slippage_bps: float = 5.0
    params: dict[str, Any] = {}
    allow_overnight: bool = False
    force_intraday_squareoff: bool = False
    order_ttl_bars: int = 1
    reject_zero_volume_fills: bool = False
    enforce_max_hold: bool = False
    max_hold_trading_days: int = 5
    max_hold_calendar_days: int = 7
    benchmark: str | None = None
    cost_overrides: dict[str, float] = {}
    risk: dict[str, float] = {}
    oos_split_date: str | None = None
    trade_start: str | None = None  # M31.4: bars before it only warm the strategy up
    sizing: dict[str, Any] = {}
    fill_model: dict[str, Any] = {}
    adjust_volume: bool = True
    universe: dict[str, Any] = {}
    fno: dict[str, Any] = {}


class CostSegmentUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    fields: dict[str, float]


class ResearchRequest(BaseModel):
    """RES-01 body: a BT-01 request (`base`) plus the search definition."""

    model_config = ConfigDict(extra="ignore")

    kind: str = "optimize"
    base: dict[str, Any]
    param_ranges: dict[str, dict[str, Any]]
    method: str = "grid"
    max_iterations: int = 200
    objective: str = "sharpe"
    seed: int = 7
    holdout_pct: float = 0.0
    n_windows: int = 5
    train_ratio: float = 0.7
    wf_mode: str = "rolling"
    purge_bars: int = 0


class MonteCarloRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    method: str = "bootstrap"
    source: str = "trades"
    n_sims: int = 1000
    seed: int = 7
    horizon: int | None = None
    block: float | None = None
    dd_threshold: float = 0.2


class CorporateActionBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    symbol: str
    ex_date: str
    kind: str = "split"
    factor: float
    note: str = ""


class LotSizeBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    symbol: str
    effective_from: str
    lot_size: int
    verified: bool = False
    note: str = ""


class ExpiryRuleBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    underlying: str
    kind: str
    effective_from: str
    weekday: int
    verified: bool = False
