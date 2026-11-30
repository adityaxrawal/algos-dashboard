"""Pydantic request bodies for /api/v1 (OpenAPI schema source)."""

from __future__ import annotations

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
