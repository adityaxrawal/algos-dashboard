"""L04 Bollinger/RSI mean reversion (plan §6; prereg docs/research/prereg/idx-bb-rsi.md).

HYPOTHESIS: stretched intraday moves partly revert.

Rules on the index's 5-min bars (indicators over the last bars, across sessions): long when the close is below the lower
Bollinger band (20, `bb_k`) and RSI(14) < `rsi_lo`; short when above the upper band and RSI > 100 - `rsi_lo`. Signal bars
closing 09:30-14:30, one position at a time. Exit when a bar closes back at the middle band, on a stop 1 x ATR(14) beyond
the entry close, or at 15:15. Execution: `_shared/index_signal_option.py`.
"""

from __future__ import annotations

from datetime import time

from pydantic import Field

from ...backtest.indicators import atr, bollinger, rsi
from .._shared.index_signal_option import IndexSignalOption, Signal, contract_data
from .._shared.option_params import IndexOptionParams

LOOKBACK = 200  # bars handed to the indicators (all are recursive or 20-bar windows)


class IdxBbRsiParams(IndexOptionParams):
    bb_k: float = Field(2.0, ge=1.0, le=4.0, description="Bollinger band width in standard deviations (grid 2/2.5)")
    rsi_lo: float = Field(30.0, ge=5.0, le=45.0, description="RSI(14) oversold level; overbought = 100 - it (grid 25/30/35)")


class IdxBbRsi(IndexSignalOption):
    name = "idx-bb-rsi"
    version = "1.0.0"
    summary = "L04: index Bollinger/RSI mean reversion, traded with a 1-strike-ITM weekly option"
    params_model = IdxBbRsiParams
    first_entry = time(9, 30)
    last_entry = time(14, 30)
    contract_data = staticmethod(contract_data)

    def entry_signal(self, ctx, underlying, idx, day):
        if len(idx) < 21:
            return None
        w = idx.iloc[-LOOKBACK:]
        close = float(w["close"].iloc[-1])
        bb = bollinger(w["close"], 20, self.p.bb_k).iloc[-1]
        r = float(rsi(w["close"], 14).iloc[-1])
        a = float(atr(w, 14).iloc[-1])
        if close < bb["lower"] and r < self.p.rsi_lo:
            return Signal("up", close - a, None, f"close {close:.2f} < lower band {bb['lower']:.2f}, RSI {r:.1f}")
        if close > bb["upper"] and r > 100 - self.p.rsi_lo:
            return Signal("down", close + a, None, f"close {close:.2f} > upper band {bb['upper']:.2f}, RSI {r:.1f}")
        return None

    def exit_signal(self, ctx, underlying, idx, pos):
        w = idx.iloc[-LOOKBACK:]
        mid = float(bollinger(w["close"], 20, self.p.bb_k)["mid"].iloc[-1])
        close = float(w["close"].iloc[-1])
        if (pos.direction == "up" and close >= mid) or (pos.direction == "down" and close <= mid):
            return f"back at the middle band {mid:.2f}"
        return None
