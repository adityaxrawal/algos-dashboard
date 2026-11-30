"""ORB configuration — the approved parameter schedule (see docs/02-strategies.md).

Every knob is declared here exactly once; the StrategySpec params in
`orb/spec.py` are generated from this dataclass so the dashboard, CLI, and
backtest runner can never drift from the engine defaults.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from datetime import date, time


@dataclass
class ORBConfig:
    # --- session / OR window (fixed by spec; exposed as params for completeness) ---
    or_start: time = time(9, 15)
    or_end: time = time(9, 30)

    # --- entry ---------------------------------------------------------------
    entry_mode: str = "close"          # "close": close-confirmed breakout (default) | "stop": resting stop-market at edge
    stop_entry_buffer_ticks: int = 1   # entry_mode="stop": buffer above/below the OR edge, in ticks
    entry_window_min: int = 60         # minutes after or_end to accept new entries (cutoff exclusive)
    entry_bar_stop_grace: bool = False # B6: skip stop evaluation/ratchets on the fill bar

    # --- exits (trailing model: fixed stop -> breakeven @ +1R -> trail) --------
    square_off: time = time(14, 55)    # decision bar; the exit fills at the 15:00 bar open
    derisk_time: time | None = None    # B4: flatten pre-breakeven trades at/after this bar (None = off)
    stop_anchor: str = "opposite_or"   # initial stop = opposite side of the OR
    breakeven_trigger_r: float = 1.0   # move stop to entry after this R multiple (0 = disabled)
    trail_distance_mult: float = 0.5   # trail distance = mult x OR width, behind best price
    trail_mode: str = "or"             # "or": trail = trail_distance_mult x OR width (approved) | "atr": trail = trail_atr_k x ATR(trail_atr_period)
    trail_atr_k: float = 1.0           # trail_mode="atr": ATR multiplier
    trail_atr_period: int = 14         # trail_mode="atr": ATR period in bars (5m)
    scale_out_enabled: bool = False    # B5: partial reduce at +scale_out_trigger_r, rest trails
    scale_out_trigger_r: float = 1.0   # B5: R multiple that triggers the scale-out
    scale_out_fraction: float = 0.5    # B5: fraction of the position to bank (lot-floored)

    # --- sizing / risk -------------------------------------------------------
    risk_per_trade_pct: float = 0.015  # equity fraction risked per trade
    sizing_buffer_bps: float = 3.0     # two-sided fill slippage buffer in sizing/R math
    fill_slippage_bps: float = 3.0     # per-side fill slippage for the execution model

    # --- entry filters (individually toggleable; each records skip attribution) -
    use_volume_filter: bool = True
    volume_confirm_mult: float = 1.5
    volume_baseline: str = "same_slot"  # "same_slot" | "bars"
    volume_lookback_bars: int = 20      # fallback N-bar average (also "bars" baseline)
    slot_lookback_sessions: int = 20    # same-slot rolling window (sessions)
    min_same_slot_samples: int = 3      # min prior same-slot samples before using the slot baseline

    use_width_filter: bool = True
    min_or_width_pct: float = 0.0012    # OR width / OR midpoint
    max_or_width_pct: float = 0.0055

    use_gap_filter: bool = True
    max_gap_pct: float = 0.012          # overnight gap cap (roll days excluded by the runner)

    use_vwap_align: bool = False        # breakout close must sit on the trend side of session VWAP

    # --- options vehicle ------------------------------------------------------
    option_iv: float = 0.15             # constant IV for Black-Scholes modelled premiums

    # --- session blacklists ---------------------------------------------------
    event_days: set = field(default_factory=set)      # set[date] — no trading
    ban_symbols: set[str] = field(default_factory=set)

    def validate(self) -> None:
        """Raise ValueError on out-of-range or inconsistent parameters."""
        if self.entry_mode not in ("close", "stop"):
            raise ValueError(f"entry_mode must be 'close' or 'stop', got {self.entry_mode!r}")
        if self.stop_anchor not in ("opposite_or",):
            raise ValueError(f"unsupported stop_anchor {self.stop_anchor!r}")
        if self.volume_baseline not in ("same_slot", "bars"):
            raise ValueError(f"volume_baseline must be 'same_slot' or 'bars', got {self.volume_baseline!r}")
        if not (self.or_start < self.or_end):
            raise ValueError("or_start must be before or_end")
        if self.derisk_time is not None and not (self.or_end < self.derisk_time < self.square_off):
            raise ValueError("derisk_time must be after or_end and before square_off")
        if self.entry_window_min < 0:
            raise ValueError("entry_window_min must be >= 0")
        if not (0.0 < self.risk_per_trade_pct <= 0.1):
            raise ValueError("risk_per_trade_pct must be in (0, 0.1]")
        if self.breakeven_trigger_r < 0 or self.trail_distance_mult <= 0:
            raise ValueError("breakeven_trigger_r >= 0 and trail_distance_mult > 0 required")
        if self.trail_mode not in ("or", "atr"):
            raise ValueError(f"trail_mode must be 'or' or 'atr', got {self.trail_mode!r}")
        if self.trail_atr_k <= 0 or self.trail_atr_period < 1:
            raise ValueError("trail_atr_k > 0 and trail_atr_period >= 1 required")
        if not (0.0 < self.scale_out_fraction <= 1.0):
            raise ValueError("scale_out_fraction must be in (0, 1]")
        if self.scale_out_trigger_r <= 0:
            raise ValueError("scale_out_trigger_r must be > 0")
        if self.use_width_filter and not (0 < self.min_or_width_pct < self.max_or_width_pct):
            raise ValueError("require 0 < min_or_width_pct < max_or_width_pct")
        if self.use_gap_filter and self.max_gap_pct <= 0:
            raise ValueError("max_gap_pct must be > 0")
        if not (0.0 < self.option_iv <= 2.0):
            raise ValueError("option_iv must be in (0, 2]")
        if self.sizing_buffer_bps < 0 or self.fill_slippage_bps < 0:
            raise ValueError("slippage parameters must be >= 0")


def config_field_names() -> list[str]:
    return [f.name for f in fields(ORBConfig)]
