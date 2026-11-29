"""Declarative StrategySpec for the rebuilt ORB, generated against ORBConfig.

The shared registries (`strategies/specs.py`) re-export `ORB_SPEC` so the
dashboard's parameter editor and the engine's config dataclass cannot drift.
"""

from __future__ import annotations

from ..strategies.base import ParamSpec, StrategySpec

ORB_SPEC = StrategySpec(
    strategy_id="s1-orb",
    name="Opening Range Breakout (trailing exits)",
    hypothesis=(
        "A break of the 09:15-09:30 opening range with expanding volume tends to follow "
        "through rather than revert; the asymmetry comes from a close stop (opposite OR "
        "side) and a trailing exit that lets confirmed follow-through run to the close."
    ),
    timeframe="intraday",
    supported_instruments=("FUTIDX", "OPTIDX", "FUTSTK", "EQUITY"),
    warmup_bars=40,
    allows_overnight=False,
    min_symbols=1,
    max_symbols=2,
    params=(
        ParamSpec("entry_mode", "str", "close", None, None,
                  "Entry trigger: 'close' (close-confirmed breakout, fill at next open) | 'stop' (resting stop at OR edge)"),
        ParamSpec("stop_entry_buffer_ticks", "int", 1, 0, 10,
                  "entry_mode='stop': buffer beyond the OR edge, in ticks"),
        ParamSpec("entry_window_min", "int", 60, 0, 360,
                  "Minutes after OR end to accept new entries (0 = full session until square-off)"),
        ParamSpec("breakeven_trigger_r", "float", 1.0, 0.0, 3.0,
                  "Move stop to entry after this R multiple (0 = disabled)"),
        ParamSpec("trail_distance_mult", "float", 0.5, 0.1, 3.0,
                  "Trailing stop distance as a multiple of OR width, behind best price"),
        ParamSpec("risk_per_trade_pct", "float", 0.015, 0.001, 0.1,
                  "Equity fraction risked per trade"),
        ParamSpec("sizing_buffer_bps", "float", 3.0, 0.0, 20.0,
                  "Two-sided fill slippage buffer in sizing/R math (bps)"),
        ParamSpec("fill_slippage_bps", "float", 3.0, 0.0, 20.0,
                  "Per-side fill slippage for the execution model (bps)"),
        ParamSpec("use_volume_filter", "bool", True, None, None,
                  "Require breakout bar volume above baseline"),
        ParamSpec("volume_confirm_mult", "float", 1.5, 0.5, 5.0,
                  "Breakout volume multiple vs baseline"),
        ParamSpec("volume_baseline", "str", "same_slot", None, None,
                  "Volume baseline: 'same_slot' (time-of-day across sessions) | 'bars' (N-bar avg)"),
        ParamSpec("volume_lookback_bars", "int", 20, 5, 100,
                  "N-bar average fallback window"),
        ParamSpec("slot_lookback_sessions", "int", 20, 3, 120,
                  "Same-slot rolling baseline window (sessions)"),
        ParamSpec("min_same_slot_samples", "int", 3, 1, 20,
                  "Min prior same-slot samples before using the slot baseline"),
        ParamSpec("use_width_filter", "bool", True, None, None,
                  "Gate setups outside the OR width band"),
        ParamSpec("min_or_width_pct", "float", 0.0012, 0.0002, 0.01,
                  "Min OR width / OR midpoint"),
        ParamSpec("max_or_width_pct", "float", 0.0055, 0.001, 0.03,
                  "Max OR width / OR midpoint"),
        ParamSpec("use_gap_filter", "bool", True, None, None,
                  "Skip sessions whose overnight gap exceeds the cap (roll days excluded)"),
        ParamSpec("max_gap_pct", "float", 0.012, 0.002, 0.05,
                  "Max overnight gap fraction"),
        ParamSpec("use_vwap_align", "bool", False, None, None,
                  "Require the breakout close on the trend side of session VWAP"),
        ParamSpec("option_iv", "float", 0.15, 0.05, 0.5,
                  "Constant IV for Black-Scholes modelled option premiums"),
    ),
)
