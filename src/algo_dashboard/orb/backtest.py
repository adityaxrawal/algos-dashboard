"""ORB backtest runner — the flag-pinning façade over the shared execution
substrate (approved architecture Q18-C).

Signals and money math live in the pure ORB modules; fills, costs, and cash
accounting run through the shared `BacktestEngine` / `CostModel` /
`accounting` so backtest, paper, and live obey identical fill semantics.
This runner pins and verifies the engine flags ORB depends on:

- `enforce_max_hold=False`   (ORB is intraday; the swing hold-cap must never fire)
- `force_intraday_squareoff=True` (MIS backstop at the segment cutoff)
- `allow_overnight=False`    (never hold across sessions)
- `order_ttl_bars=1`         (market entries fill on the next bar open)

Vehicles: "future" trades the underlying series directly; "option" derives
modelled ATM CE/PE premium series (Black-Scholes, constant IV) and routes long
signals to CE and short signals to PE — results are tagged `is_modelled`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, time

import pandas as pd

from ..backtest.engine import BacktestEngine, BacktestResult
from ..execution.risk import RiskLimits, RiskManager
from ..types import Instrument, Segment
from . import analytics as analytics_mod
from . import costs as costs_mod
from . import data as data_mod
from .config import ORBConfig
from .strategy import ORBStrategy


@dataclass
class ORBRunConfig:
    symbols: list[str]
    vehicle: str = "future"                  # "future" | "option"
    capital: float = 1_000_000.0
    orb: ORBConfig = field(default_factory=ORBConfig)
    max_loss_per_day_inr: float = 0.0        # 0 = 3% of capital
    max_loss_per_week_inr: float = 0.0       # 0 = 10% of capital
    max_loss_per_trade_inr: float = 0.0      # 0 = risk_per_trade_pct x capital
    max_positions: int = 3
    risk_entry_start: time = time(9, 20)
    risk_entry_end: time = time(14, 45)
    roll_dates: dict = field(default_factory=dict)   # per symbol: set[date] of contract-roll sessions
    benchmark_symbol: str | None = None

    def validate(self) -> None:
        if self.vehicle not in ("future", "option"):
            raise ValueError(f"vehicle must be 'future' or 'option', got {self.vehicle!r}")
        if not self.symbols:
            raise ValueError("at least one symbol required")
        if self.capital <= 0:
            raise ValueError("capital must be > 0")
        self.orb.validate()


@dataclass
class ORBRunResult:
    result: BacktestResult
    report: dict
    data_reports: list[dict]
    is_modelled: bool
    routes: dict

    @property
    def equity(self) -> pd.Series:
        return self.result.equity

    @property
    def trades(self) -> pd.DataFrame:
        return self.result.trades


def _risk_manager(cfg: ORBRunConfig) -> RiskManager:
    defaults = RiskLimits()
    capital = cfg.capital
    trade_cap = cfg.max_loss_per_trade_inr or round(cfg.orb.risk_per_trade_pct * capital, 2)
    limits = RiskLimits(
        entry_start=cfg.risk_entry_start,
        entry_end=cfg.risk_entry_end,
        square_off=cfg.orb.square_off,
        allow_overnight=False,
        max_loss_per_day_inr=cfg.max_loss_per_day_inr or round(0.03 * capital, 2),
        max_loss_per_week_inr=cfg.max_loss_per_week_inr or round(0.10 * capital, 2),
        max_loss_per_trade_inr=trade_cap,
        max_positions=max(cfg.max_positions, len(cfg.symbols)),
    )
    return RiskManager(limits)


def _option_instrument(name: str, underlying: str, lot_size: int) -> Instrument:
    return Instrument(
        security_id=name, symbol=name, segment=Segment.NSE_FNO,
        instrument_type="OPTIDX", lot_size=lot_size, margin_pct=1.0, underlying=underlying,
    )


def run_backtest(
    cfg: ORBRunConfig,
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
) -> ORBRunResult:
    """Run an ORB backtest over `data` (underlying OHLCV per symbol)."""
    cfg.validate()
    missing = [s for s in cfg.symbols if s not in data or data[s] is None or data[s].empty]
    if missing:
        raise ValueError(f"no bars supplied for: {missing}")

    data_reports = [data_mod.validate_bars(data[s], s).as_dict() for s in cfg.symbols]
    bad = [r for r in data_reports if not r["ok"]]
    if bad:
        raise ValueError(f"data validation failed: {[ (r['symbol'], r['issues']) for r in bad ]}")

    engine_data: dict[str, pd.DataFrame] = {}
    engine_instruments: dict[str, Instrument] = {}
    routes: dict[str, tuple[str, str]] = {}
    is_modelled = cfg.vehicle == "option"
    roll_by_sym = {
        s: (set(cfg.roll_dates.get(s, ())) if isinstance(cfg.roll_dates, dict) else set(cfg.roll_dates or ()))
        for s in cfg.symbols
    }

    for sym in cfg.symbols:
        if sym not in instruments:
            raise ValueError(f"{sym} missing from instruments map")
        engine_data[sym] = data[sym]
        engine_instruments[sym] = instruments[sym]
        if cfg.vehicle == "option":
            vehicle = data_mod.build_option_vehicle(data[sym], sym, cfg.orb.option_iv)
            lot = max(int(instruments[sym].lot_size or 1), 1)
            engine_data[vehicle.long_symbol] = vehicle.long_bars
            engine_data[vehicle.short_symbol] = vehicle.short_bars
            engine_instruments[vehicle.long_symbol] = _option_instrument(vehicle.long_symbol, sym, lot)
            engine_instruments[vehicle.short_symbol] = _option_instrument(vehicle.short_symbol, sym, lot)
            routes[sym] = (vehicle.long_symbol, vehicle.short_symbol)
        else:
            routes[sym] = (sym, sym)

    strategy = ORBStrategy(cfg.symbols, cfg.orb, routes=routes, roll_dates=roll_by_sym)
    engine = BacktestEngine(
        engine_instruments,
        cost_model=costs_mod.orb_cost_model(cfg.orb.fill_slippage_bps),
        starting_capital=cfg.capital,
        risk=_risk_manager(cfg),
        enforce_max_hold=False,
        force_intraday_squareoff=True,
        allow_overnight=False,
        order_ttl_bars=1,
    )
    bench = data.get(cfg.benchmark_symbol) if cfg.benchmark_symbol else None
    result = engine.run(
        strategy, engine_data,
        benchmark=bench, benchmark_symbol=str(cfg.benchmark_symbol or "NIFTY"),
    )

    report = analytics_mod.compute_report(
        result.equity, result.trades, cfg.capital,
        skip_counts=result.skipped_trades, is_modelled=is_modelled,
    )
    report["charge_totals_inr"] = costs_mod.charge_totals(result.fills)
    report["vehicle"] = cfg.vehicle
    report["symbols"] = list(cfg.symbols)
    return ORBRunResult(
        result=result, report=report,
        data_reports=data_reports, is_modelled=is_modelled, routes=routes,
    )
