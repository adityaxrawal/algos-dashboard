"""Declarative specifications (`StrategySpec` + `ParamSpec`) for all 5 strategies (S1-S5)."""

from __future__ import annotations

from .base import ParamSpec, StrategySpec

STRATEGY_SPECS: dict[str, StrategySpec] = {
    "s1-orb": StrategySpec(
        strategy_id="s1-orb",
        name="Opening Range Breakout",
        hypothesis=(
            "Early institutional order flow breaks the first 15-minute range with elevated volume "
            "and expands monotonically intraday without overnight gap risk."
        ),
        timeframe="intraday",
        supported_instruments=("FUTIDX", "OPTIDX", "EQUITY", "FUTSTK"),
        warmup_bars=40,
        allows_overnight=False,
        params=(
            ParamSpec("volume_confirm_mult", "float", 1.2, 0.5, 5.0, "Breakout volume multiple vs prior same-slot avg"),
            ParamSpec("volume_lookback", "int", 20, 5, 100, "Fallback volume lookback bars"),
            ParamSpec("max_or_width_pct", "float", 0.0055, 0.001, 0.03, "Max opening range width fraction"),
            ParamSpec("min_or_width_pct", "float", 0.0012, 0.0002, 0.01, "Min opening range width fraction"),
            ParamSpec("max_gap_pct", "float", 0.012, 0.002, 0.05, "Max overnight gap filter"),
            ParamSpec("stop_cap_pct", "float", 0.0035, 0.0005, 0.02, "Maximum initial stop cap fraction"),
            ParamSpec("target_r", "float", 1.5, 0.5, 6.0, "Target OR-width multiple"),
            ParamSpec("trail_r", "float", 0.5, 0.1, 3.0, "Trailing distance in OR-width multiples after target"),
            ParamSpec("risk_per_trade_pct", "float", 0.012, 0.001, 0.05, "Max equity risked per trade"),
            ParamSpec("lots", "int", 1, 1, 10, "Lots multiplier per entry"),
        ),
    ),
    "s2-vwap": StrategySpec(
        strategy_id="s2-vwap",
        name="VWAP Mean Reversion",
        hypothesis=(
            "Extreme intraday deviations from session VWAP in range-bound sessions revert "
            "towards VWAP when confirmed by short-term RSI exhaustion and flat VWAP slope."
        ),
        timeframe="intraday",
        supported_instruments=("FUTIDX", "EQUITY", "FUTSTK", "OPTIDX"),
        warmup_bars=60,
        allows_overnight=False,
        params=(
            ParamSpec("max_gap_pct", "float", 0.0035, 0.0005, 0.02, "Max gap threshold for range-day eligibility"),
            ParamSpec("max_first_hour_range_pct", "float", 0.006, 0.001, 0.03, "Max first-hour range threshold"),
            ParamSpec("adx_max", "float", 22.0, 10.0, 45.0, "Max ADX threshold for mean reversion"),
            ParamSpec("adx_period", "int", 14, 5, 30, "Gap-free ADX period"),
            ParamSpec("band_std_mult", "float", 2.0, 1.0, 4.0, "Session VWAP standard deviation multiplier"),
            ParamSpec("min_sigma_pct", "float", 0.0008, 0.0001, 0.01, "Minimum VWAP band width floor"),
            ParamSpec("rsi_period", "int", 7, 3, 28, "Session RSI period"),
            ParamSpec("rsi_long_max", "float", 28.0, 5.0, 50.0, "Max RSI for long fade"),
            ParamSpec("rsi_short_min", "float", 72.0, 50.0, 95.0, "Min RSI for short fade"),
            ParamSpec("stop_buffer_sigmas", "float", 0.5, 0.1, 2.0, "Stop buffer in VWAP sigmas"),
            ParamSpec("max_trades_per_day", "int", 2, 1, 6, "Max entries per session"),
            ParamSpec("kill_vwap_slope_pct_per_hour", "float", 0.0015, 0.0002, 0.01, "Trend slope abort threshold"),
            ParamSpec("risk_per_trade_pct", "float", 0.015, 0.0, 0.05, "Equity risked per trade"),
            ParamSpec("lots", "int", 1, 1, 10, "Lots multiplier per entry"),
        ),
    ),
    "s3-momentum": StrategySpec(
        strategy_id="s3-momentum",
        name="Cross-Sectional Short-Horizon Momentum Basket",
        hypothesis=(
            "Cross-sectional leaders ranked by 20-day return, volatility-normalized momentum, and "
            "volume expansion outperform laggards over a 1-week holding horizon."
        ),
        timeframe="daily",
        supported_instruments=("EQUITY", "FUTSTK", "FUTIDX"),
        warmup_bars=30,
        allows_overnight=True,
        params=(
            ParamSpec("momentum_window", "int", 20, 5, 90, "Lookback trading days for momentum return"),
            ParamSpec("vol_window", "int", 20, 5, 90, "Volatility normalization window"),
            ParamSpec("volume_short", "int", 5, 2, 20, "Short volume window"),
            ParamSpec("volume_long", "int", 20, 10, 60, "Long volume baseline window"),
            ParamSpec("top_n", "int", 5, 1, 15, "Target basket count"),
            ParamSpec("holding_days", "int", 5, 1, 5, "Holding days before rebalance/exit (max 5)"),
            ParamSpec("stop_atr_mult", "float", 2.0, 0.5, 5.0, "Stop distance in ATR multiples"),
            ParamSpec("stop_pct_cap", "float", 0.06, 0.01, 0.15, "Maximum percentage stop cap"),
            ParamSpec("atr_period", "int", 14, 5, 30, "ATR period"),
            ParamSpec("max_positions", "int", 5, 1, 15, "Max open positions"),
            ParamSpec("capital_fraction", "float", 0.60, 0.1, 1.0, "Max deployed portfolio fraction"),
            ParamSpec("per_name_fraction", "float", 0.12, 0.02, 0.5, "Target allocation per symbol"),
            ParamSpec("risk_off_ma", "int", 50, 10, 200, "Benchmark MA regime filter length"),
            ParamSpec("min_price", "float", 50.0, 1.0, 5000.0, "Minimum share price filter"),
            ParamSpec("exit_rank_floor", "int", 40, 5, 100, "Exit if symbol rank falls below floor"),
            ParamSpec("allow_short", "bool", False, None, None, "Allow bottom-ranked futures/intraday shorts"),
        ),
    ),
    "s4-gap": StrategySpec(
        strategy_id="s4-gap",
        name="Gap Continuation or Fade",
        hypothesis=(
            "Overnight index/stock gaps either continue with opening order imbalance or mean-revert "
            "when extension exhausts after the initial post-gap swing against the 5-day trend."
        ),
        timeframe="intraday",
        supported_instruments=("FUTIDX", "OPTIDX", "EQUITY", "FUTSTK"),
        warmup_bars=40,
        allows_overnight=False,
        params=(
            ParamSpec("min_gap_pct", "float", 0.0035, 0.0005, 0.03, "Minimum overnight gap for continuation"),
            ParamSpec("min_fade_gap_pct", "float", 0.0045, 0.0005, 0.05, "Minimum counter-trend gap for fade"),
            ParamSpec("stop_cap_pct", "float", 0.006, 0.001, 0.03, "Max percentage stop cap"),
            ParamSpec("target_gap_mult", "float", 1.5, 0.5, 5.0, "Continuation target multiple of gap size"),
            ParamSpec("trend_fast", "int", 5, 2, 20, "Daily fast EMA window"),
            ParamSpec("trend_slow", "int", 20, 5, 60, "Daily slow EMA window"),
            ParamSpec("risk_per_trade_pct", "float", 0.012, 0.001, 0.05, "Equity risked per trade"),
            ParamSpec("lots", "int", 1, 1, 10, "Lots multiplier per entry"),
            ParamSpec("hold_overnight", "bool", False, None, None, "Carry profitable continuation trades up to 2 sessions"),
            ParamSpec("max_overnight_sessions", "int", 2, 1, 5, "Max sessions for carried continuation trades"),
        ),
    ),
    "s5-squeeze": StrategySpec(
        strategy_id="s5-squeeze",
        name="Volatility Squeeze Breakout",
        hypothesis=(
            "Multi-day Bollinger-inside-Keltner volatility compression resolves into directional "
            "expansion lasting up to 5 trading sessions when aligned with medium-term trend."
        ),
        timeframe="daily",
        supported_instruments=("FUTSTK", "EQUITY", "FUTIDX"),
        warmup_bars=40,
        allows_overnight=True,
        params=(
            ParamSpec("bb_window", "int", 20, 10, 50, "Bollinger Band window"),
            ParamSpec("bb_std", "float", 2.0, 1.0, 3.5, "Bollinger standard deviation width"),
            ParamSpec("kc_window", "int", 20, 10, 50, "Keltner Channel window"),
            ParamSpec("kc_mult", "float", 1.5, 0.5, 3.0, "Keltner ATR multiplier"),
            ParamSpec("min_squeeze_sessions", "int", 5, 2, 20, "Minimum prior compressed sessions"),
            ParamSpec("trend_window", "int", 20, 5, 100, "Directional trend lookback"),
            ParamSpec("atr_period", "int", 14, 5, 30, "ATR period for trailing stop"),
            ParamSpec("stop_atr_mult", "float", 2.0, 0.5, 5.0, "Trailing stop ATR multiple"),
            ParamSpec("holding_days", "int", 5, 1, 5, "Maximum holding trading sessions"),
            ParamSpec("max_positions", "int", 2, 1, 10, "Maximum open positions"),
            ParamSpec("risk_per_trade_pct", "float", 0.01, 0.001, 0.05, "Equity risked per trade"),
            ParamSpec("max_position_fraction", "float", 0.45, 0.05, 1.0, "Max single-position margin cap"),
            ParamSpec("allow_short", "bool", False, None, None, "Allow bearish breakdown shorts on futures"),
            ParamSpec("cooldown_bars", "int", 0, 0, 20, "Cooldown sessions after exit before re-entry"),
            ParamSpec("failure_band", "str", "bb_mid", None, None, "Squeeze failure exit band: bb_mid|bb_upper"),
        ),
    ),
}
