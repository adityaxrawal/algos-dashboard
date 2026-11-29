"""Run scenario: load a JSON config describing a strategy deployment.

Example (config/s2-vwap.json):
{
  "strategy": "s2-vwap",
  "mode": "paper",
  "capital": 300000,
  "bar_interval_min": 5,
  "symbols": [
    {"symbol": "NIFTY", "segment": "IDX_I", "instrument": "FUTIDX",
     "security_id": "13", "lot_size": 75, "margin_pct": 0.12}
  ],
  "params": {"adx_max": 22.0},
  "event_days": ["2025-02-01"]
}
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, time
from pathlib import Path
from typing import Any

from .config import ensure_within, validate_safe_name
from .data.events import load_events
from .data.instruments import INDEX_SEEDS, InstrumentMaster
from .strategies import (
    GapConfig,
    GapContinuationFade,
    MomentumBasket,
    MomentumConfig,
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
    capital: float = 1_000_000.0
    bar_interval_min: int = 5
    poll_seconds: float = 5.0
    square_off: time = time(15, 0)
    entry_start: time = time(9, 20)
    entry_end: time = time(14, 45)
    params: dict[str, Any] = field(default_factory=dict)
    event_days: set = field(default_factory=set)
    slippage_bps: float = 5.0
    allow_overnight: bool = False  # required for CNC/MARGIN swing entries (S3/S5)
    max_loss_per_day_inr: float | None = None
    max_loss_per_week_inr: float | None = None
    max_loss_per_trade_inr: float | None = None  # defaults to risk_per_trade_pct x capital
    max_positions: int | None = None

    def instruments(self) -> dict[str, Instrument]:
        return {s.symbol: s.to_instrument() for s in self.symbols}

    def names(self) -> list[str]:
        return [s.symbol for s in self.symbols]


# single-symbol strategies take the first symbol; basket strategies take all

def _build_orb(symbols, params, events):
    from .orb.strategy import ORBStrategy, build_orb_config

    params = dict(params or {})
    # scenario-level slippage_bps maps onto the ORB fill slippage unless set explicitly
    if params.get("slippage_bps") is not None and "fill_slippage_bps" not in params:
        params["fill_slippage_bps"] = params["slippage_bps"]
    cfg = build_orb_config(params, events)
    return ORBStrategy(symbols, cfg)


_FACTORIES: dict[str, Callable[..., object]] = {
    "s1-orb": _build_orb,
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
    fields = {f.name: f for f in dataclasses.fields(cls)}
    out: dict[str, Any] = {}
    for k, v in (params or {}).items():
        if k not in fields:
            continue
        default = fields[k].default
        if isinstance(default, time) and isinstance(v, str):
            v = _parse_time(v, default)
        elif isinstance(default, set) and isinstance(v, (list, tuple)):
            v = set(v)
        out[k] = v
    return out


def _parse_time(value: str | None, default: time) -> time:
    if not value:
        return default
    hh, _, mm = value.partition(":")
    return time(int(hh), int(mm or 0))


def _enrich_symbol_spec(
    spec: SymbolSpec,
    *,
    master: InstrumentMaster | None = None,
) -> SymbolSpec:
    sym = spec.symbol.strip()
    seg = spec.segment.strip().upper()
    inst_type = spec.instrument.strip().upper()
    sec_id = str(spec.security_id or "").strip()
    lot_size = int(spec.lot_size or 1)
    margin_pct = float(spec.margin_pct or (0.12 if inst_type in ("FUTIDX", "FUTSTK") else 1.0))

    seed = INDEX_SEEDS.get(sym.upper())
    if master is not None:
        try:
            details = master.find_details(sym, segment=seg, instrument_type=inst_type)
        except FileNotFoundError:
            details = None
        if details is not None:
            if lot_size <= 1 and details.instrument.lot_size > 1:
                lot_size = details.instrument.lot_size
            # Keep empty security_id on logical F&O underlying so nearest expiry resolves at runtime
            if not sec_id and seg == "NSE_EQ":
                sec_id = str(details.instrument.security_id or "")
            if spec.margin_pct == 1.0 and inst_type in ("FUTIDX", "FUTSTK"):
                margin_pct = 0.12
    if seed is not None and inst_type in ("FUTIDX", "OPTIDX"):
        if lot_size <= 1:
            lot_size = seed.lot_size
        margin_pct = 0.12 if inst_type == "FUTIDX" else 1.0

    return SymbolSpec(
        symbol=sym,
        segment=seg,
        instrument=inst_type,
        security_id=sec_id,
        lot_size=max(lot_size, 1),
        margin_pct=margin_pct,
    )


def validate_symbol_specs(
    strategy: str,
    symbols_raw: list[Any],
    *,
    master: InstrumentMaster | None = None,
) -> list[SymbolSpec]:
    """Validate and normalize a dynamic list of symbols against `STRATEGY_SPECS[strategy]`."""
    from .strategies import STRATEGY_SPECS

    if strategy not in STRATEGY_SPECS:
        raise ValueError(f"Unknown strategy {strategy!r}")
    spec_def = STRATEGY_SPECS[strategy]
    if not isinstance(symbols_raw, list) or not symbols_raw:
        raise ValueError("'symbols' must be a non-empty list")

    out: list[SymbolSpec] = []
    seen: set[tuple[str, str, str]] = set()
    for item in symbols_raw:
        if isinstance(item, SymbolSpec):
            raw_spec = item
        elif isinstance(item, dict):
            sym = str(item.get("symbol") or "").strip()
            if not sym:
                raise ValueError("Each symbol entry must include a non-empty 'symbol'")
            seg = str(item.get("segment") or "NSE_EQ").strip().upper()
            inst_type = str(item.get("instrument") or item.get("instrument_type") or "EQUITY").strip().upper()
            raw_spec = SymbolSpec(
                symbol=sym,
                segment=seg,
                instrument=inst_type,
                security_id=str(item.get("security_id") or "").strip(),
                lot_size=int(item.get("lot_size") or 1),
                margin_pct=float(item.get("margin_pct") if item.get("margin_pct") is not None else (0.12 if inst_type in ("FUTIDX", "FUTSTK") else 1.0)),
            )
        else:
            raise TypeError(f"Invalid symbol entry: {item!r}")

        if raw_spec.segment == Segment.IDX_I.value or raw_spec.instrument == "INDEX":
            raise ValueError(f"Spot index {raw_spec.symbol} (IDX_I/INDEX) is data-only and not tradable")
        Segment(raw_spec.segment)
        if raw_spec.instrument not in spec_def.supported_instruments:
            raise ValueError(
                f"{raw_spec.symbol} ({raw_spec.instrument}) is unsupported by {strategy}; "
                f"allowed: {list(spec_def.supported_instruments)}"
            )
        enriched = _enrich_symbol_spec(raw_spec, master=master)
        dedupe_key = (enriched.symbol.upper(), enriched.segment, enriched.instrument)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        out.append(enriched)

    if len(out) < spec_def.min_symbols:
        raise ValueError(f"{strategy} requires at least {spec_def.min_symbols} symbol(s)")
    if spec_def.max_symbols is not None and len(out) > spec_def.max_symbols:
        raise ValueError(f"{strategy} supports at most {spec_def.max_symbols} symbol(s), got {len(out)}")
    return out


def scenario_from_dict(raw: dict[str, Any], *, label: str = "scenario") -> RunScenario:
    events = {date.fromisoformat(d) for d in raw.get("event_days", [])}
    events_path = raw.get("events_csv")
    if events_path:
        events |= load_events(events_path)

    symbols = [
        s if isinstance(s, SymbolSpec) else SymbolSpec(**{k: v for k, v in s.items() if k in {f.name for f in dataclasses.fields(SymbolSpec)}})
        for s in raw.get("symbols", [])
    ]
    if not symbols:
        raise ValueError(f"{label}: 'symbols' must be a non-empty list")

    from .strategies import STRATEGY_TIMEFRAME

    strategy_name = raw["strategy"]
    timeframe = raw.get("timeframe") or STRATEGY_TIMEFRAME.get(strategy_name, "intraday")

    return RunScenario(
        strategy=strategy_name,
        symbols=symbols,
        mode=raw.get("mode", "paper"),
        timeframe=timeframe,
        capital=float(raw.get("capital", 1_000_000)),
        bar_interval_min=int(raw.get("bar_interval_min", 5)),
        poll_seconds=float(raw.get("poll_seconds", 5)),
        square_off=_parse_time(raw.get("square_off"), time(15, 0)),
        entry_start=_parse_time(raw.get("entry_start"), time(9, 20)),
        entry_end=_parse_time(raw.get("entry_end"), time(14, 45)),
        params=raw.get("params", {}),
        event_days=events,
        slippage_bps=float(raw.get("slippage_bps", 5.0)),
        allow_overnight=bool(raw.get("allow_overnight", False)),
        max_loss_per_day_inr=(
            float(raw["max_loss_per_day_inr"]) if raw.get("max_loss_per_day_inr") is not None else None
        ),
        max_loss_per_week_inr=(
            float(raw["max_loss_per_week_inr"]) if raw.get("max_loss_per_week_inr") is not None else None
        ),
        max_loss_per_trade_inr=(
            float(raw["max_loss_per_trade_inr"]) if raw.get("max_loss_per_trade_inr") is not None else None
        ),
        max_positions=int(raw["max_positions"]) if raw.get("max_positions") is not None else None,
    )


def load_scenario(path: str | Path) -> RunScenario:
    raw = json.loads(Path(path).read_text())
    return scenario_from_dict(raw, label=str(path))


def _resolve_symbol_string(
    sym_str: str,
    *,
    strategy: str,
    existing_by_sym: dict[str, SymbolSpec],
    master: InstrumentMaster | None,
) -> SymbolSpec:
    from .strategies import STRATEGY_SPECS

    sym = sym_str.strip()
    if sym.upper() in existing_by_sym:
        return existing_by_sym[sym.upper()]
    supported = STRATEGY_SPECS[strategy].supported_instruments if strategy in STRATEGY_SPECS else ("EQUITY",)
    seed = INDEX_SEEDS.get(sym.upper())
    if seed is not None and "FUTIDX" in supported:
        return SymbolSpec(symbol=sym.upper(), segment="NSE_FNO", instrument="FUTIDX", security_id="", lot_size=seed.lot_size, margin_pct=0.12)
    if master is not None:
        search_order = [("NSE_FNO", t) for t in ("FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK") if t in supported]
        if "EQUITY" in supported:
            search_order.insert(0 if supported[0] == "EQUITY" else len(search_order), ("NSE_EQ", "EQUITY"))
        for seg, itype in search_order:
            try:
                details = master.find_details(sym, segment=seg, instrument_type=itype)
            except FileNotFoundError:
                details = None
            if details is not None:
                inst = details.instrument
                is_exact = inst.symbol.upper() == sym.upper()
                return SymbolSpec(
                    symbol=inst.symbol if is_exact else sym.upper(),
                    segment=inst.segment.value,
                    instrument=inst.instrument_type,
                    security_id=inst.security_id if (seg == "NSE_EQ" or is_exact) else "",
                    lot_size=inst.lot_size,
                    margin_pct=inst.margin_pct,
                )
    default_inst = supported[0] if supported else "EQUITY"
    default_seg = "NSE_EQ" if default_inst == "EQUITY" else "NSE_FNO"
    return SymbolSpec(
        symbol=sym,
        segment=default_seg,
        instrument=default_inst,
        security_id="",
        lot_size=1,
        margin_pct=0.12 if default_inst in ("FUTIDX", "FUTSTK") else 1.0,
    )


def load_effective_scenario(
    config_dir: Path,
    strategy: str,
    *,
    mode: str | None = None,
    symbols_override: list[Any] | None = None,
    master: InstrumentMaster | None = None,
) -> RunScenario:
    """Load `config/{strategy}.json` merged with optional deployment mode override and symbol override."""
    safe_strat = validate_safe_name(strategy, "strategy")
    base_path = ensure_within(config_dir / f"{safe_strat}.json", config_dir)
    if not base_path.exists():
        raise FileNotFoundError(f"Unknown strategy config: {strategy}")
    merged: dict[str, Any] = json.loads(base_path.read_text())

    if mode in ("paper", "live"):
        dep_dir = config_dir / "deployments"
        override_path = ensure_within(dep_dir / f"{safe_strat}.{mode}.json", dep_dir)
        if override_path.exists():
            override = json.loads(override_path.read_text())
            for k, v in override.items():
                if k == "params" and isinstance(v, dict) and isinstance(merged.get("params"), dict):
                    merged["params"] = {**merged["params"], **v}
                else:
                    merged[k] = v
        merged["mode"] = mode

    if symbols_override:
        existing_specs = {
            str(s.get("symbol", "")).upper(): SymbolSpec(
                symbol=str(s.get("symbol", "")),
                segment=str(s.get("segment") or "NSE_EQ"),
                instrument=str(s.get("instrument") or "EQUITY"),
                security_id=str(s.get("security_id") or ""),
                lot_size=int(s.get("lot_size") or 1),
                margin_pct=float(s.get("margin_pct") if s.get("margin_pct") is not None else 1.0),
            )
            for s in merged.get("symbols", [])
            if isinstance(s, dict) and s.get("symbol")
        }
        normalized_override: list[SymbolSpec] = []
        for item in symbols_override:
            if isinstance(item, str):
                clean = item.strip()
                if not clean:
                    continue
                normalized_override.append(
                    _resolve_symbol_string(clean, strategy=safe_strat, existing_by_sym=existing_specs, master=master)
                )
            elif isinstance(item, (dict, SymbolSpec)):
                normalized_override.append(item)
            else:
                raise TypeError(f"Invalid symbol override entry: {item!r}")
        if normalized_override:
            validated = validate_symbol_specs(safe_strat, normalized_override, master=master)
            merged["symbols"] = [asdict(s) for s in validated]

    return scenario_from_dict(merged, label=str(base_path))


def build_strategy(scenario: RunScenario):
    if scenario.strategy not in _FACTORIES:
        raise ValueError(f"unknown strategy {scenario.strategy}; choices: {sorted(_FACTORIES)}")
    # Scenario-level execution settings flow into strategy configs unless the
    # params block overrides them explicitly. Unknown keys are dropped by _filter.
    params = dict(scenario.params)
    params.setdefault("square_off", scenario.square_off)
    params.setdefault("slippage_bps", scenario.slippage_bps)
    return _FACTORIES[scenario.strategy](scenario.names(), params, scenario.event_days)
