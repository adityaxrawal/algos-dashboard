"""Run scenario: load a JSON config describing a strategy deployment.

Example (config/s1-orb.json):
{
  "strategy": "s1-orb",
  "mode": "paper",
  "capital": 300000,
  "bar_interval_min": 5,
  "symbols": [
    {"symbol": "NIFTY", "segment": "IDX_I", "instrument": "FUTIDX",
     "security_id": "13", "lot_size": 75, "margin_pct": 0.12}
  ],
  "params": {"max_or_width_pct": 0.0055},
  "event_days": ["2025-02-01"]
}
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, time
from pathlib import Path
from typing import Any

from .data.events import load_events
from .strategies import (
    GapConfig,
    GapContinuationFade,
    MomentumBasket,
    MomentumConfig,
    OpeningRangeBreakout,
    ORBConfig,
    SqueezeBreakout,
    SqueezeConfig,
    VWAPReversion,
    VWAPReversionConfig,
)
from .types import Instrument, Segment


@dataclass
class SymbolSpec:
    symbol: str
    segment: str = "NSE_EQ"
    instrument: str = "EQUITY"
    security_id: str = ""
    lot_size: int = 1
    margin_pct: float = 1.0

    def to_instrument(self) -> Instrument:
        return Instrument(
            security_id=self.security_id or self.symbol,
            symbol=self.symbol,
            segment=Segment(self.segment),
            instrument_type=self.instrument,
            lot_size=self.lot_size,
            margin_pct=self.margin_pct,
        )


@dataclass
class RunScenario:
    strategy: str
    symbols: list[SymbolSpec]
    mode: str = "paper"
    timeframe: str = "intraday"
    capital: float = 300_000.0
    bar_interval_min: int = 5
    poll_seconds: float = 5.0
    square_off: time = time(15, 0)
    entry_start: time = time(9, 20)
    entry_end: time = time(14, 45)
    params: dict[str, Any] = field(default_factory=dict)
    event_days: set = field(default_factory=set)
    slippage_bps: float = 5.0
    allow_overnight: bool = False  # required for CNC/MARGIN swing entries (S3/S5)
    max_notional_per_trade: float | None = None
    max_loss_per_day_inr: float | None = None
    max_positions: int | None = None
    max_order_qty: int | None = None

    def instruments(self) -> dict[str, Instrument]:
        return {s.symbol: s.to_instrument() for s in self.symbols}

    def names(self) -> list[str]:
        return [s.symbol for s in self.symbols]


# single-symbol strategies take the first symbol; basket strategies take all
_FACTORIES: dict[str, Callable[..., object]] = {
    "s1-orb": lambda symbols, params, events: OpeningRangeBreakout(
        symbols[0], ORBConfig(**_filter(ORBConfig, {**params, "event_days": events}))
    ),
    "s2-vwap": lambda symbols, params, events: VWAPReversion(
        symbols[0], VWAPReversionConfig(**_filter(VWAPReversionConfig, {**params, "event_days": events}))
    ),
    "s3-momentum": lambda symbols, params, events: MomentumBasket(
        symbols, MomentumConfig(**_filter(MomentumConfig, {**params, "event_days": events}))
    ),
    "s4-gap": lambda symbols, params, events: GapContinuationFade(
        symbols[0], GapConfig(**{**_filter(GapConfig, params), "event_days": events})
    ),
    "s5-squeeze": lambda symbols, params, events: SqueezeBreakout(
        symbols, SqueezeConfig(**_filter(SqueezeConfig, {**params, "event_days": events}))
    ),
}


def _filter(cls, params: dict) -> dict:
    allowed = {f.name for f in dataclasses.fields(cls)}
    return {k: v for k, v in (params or {}).items() if k in allowed}


def _parse_time(value: str | None, default: time) -> time:
    if not value:
        return default
    hh, _, mm = value.partition(":")
    return time(int(hh), int(mm or 0))


def load_scenario(path: str | Path) -> RunScenario:
    raw = json.loads(Path(path).read_text())
    events = {date.fromisoformat(d) for d in raw.get("event_days", [])}
    events_path = raw.get("events_csv")
    if events_path:
        events |= load_events(events_path)

    symbols = [SymbolSpec(**s) for s in raw.get("symbols", [])]
    if not symbols:
        raise ValueError(f"{path}: 'symbols' must be a non-empty list")

    from .strategies import STRATEGY_TIMEFRAME

    strategy_name = raw["strategy"]
    timeframe = raw.get("timeframe") or STRATEGY_TIMEFRAME.get(strategy_name, "intraday")

    return RunScenario(
        strategy=strategy_name,
        symbols=symbols,
        mode=raw.get("mode", "paper"),
        timeframe=timeframe,
        capital=float(raw.get("capital", 300_000)),
        bar_interval_min=int(raw.get("bar_interval_min", 5)),
        poll_seconds=float(raw.get("poll_seconds", 5)),
        square_off=_parse_time(raw.get("square_off"), time(15, 0)),
        entry_start=_parse_time(raw.get("entry_start"), time(9, 20)),
        entry_end=_parse_time(raw.get("entry_end"), time(14, 45)),
        params=raw.get("params", {}),
        event_days=events,
        slippage_bps=float(raw.get("slippage_bps", 5.0)),
        allow_overnight=bool(raw.get("allow_overnight", False)),
        max_notional_per_trade=(
            float(raw["max_notional_per_trade"]) if raw.get("max_notional_per_trade") is not None else None
        ),
        max_loss_per_day_inr=(
            float(raw["max_loss_per_day_inr"]) if raw.get("max_loss_per_day_inr") is not None else None
        ),
        max_positions=int(raw["max_positions"]) if raw.get("max_positions") is not None else None,
        max_order_qty=int(raw["max_order_qty"]) if raw.get("max_order_qty") is not None else None,
    )


def build_strategy(scenario: RunScenario):
    if scenario.strategy not in _FACTORIES:
        raise ValueError(f"unknown strategy {scenario.strategy}; choices: {sorted(_FACTORIES)}")
    return _FACTORIES[scenario.strategy](scenario.names(), scenario.params, scenario.event_days)
