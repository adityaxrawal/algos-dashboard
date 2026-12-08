"""L02 Previous-day high/low breakout (plan §6; prereg docs/research/prereg/idx-pdhl.md).

HYPOTHESIS: prior-day extremes are watched levels; a close through them triggers continuation.

Rules on the index's 5-min bars: long when a bar closes above the previous session's high (PDH), short below its low
(PDL); signal bars closing 09:30-14:00; the first signal of the day only. Stop = `atr_mult` x ATR(14) of the 5-min bars
from the entry close; target = `r_target` x that risk. Exit at 15:15 otherwise. Execution: `_shared/index_signal_option.py`.
"""

from __future__ import annotations

from datetime import time

from pydantic import Field

from ...backtest.indicators import atr
from .._shared.index_signal_option import IndexSignalOption, Signal, contract_data
from .._shared.option_params import IndexOptionParams
from .._shared.session_levels import prev_day_levels


class IdxPdhlParams(IndexOptionParams):
    atr_mult: float = Field(1.5, ge=0.5, le=4.0, description="Stop distance in ATR(14) of 5-min bars (grid 1/1.5/2)")
    r_target: float = Field(2.0, ge=0.5, le=5.0, description="Target as a multiple of the risk (grid 1.5/2/3)")


class IdxPdhl(IndexSignalOption):
    name = "idx-pdhl"
    version = "1.0.0"
    summary = "L02: index previous-day high/low breakout, traded with a 1-strike-ITM weekly option"
    params_model = IdxPdhlParams
    first_entry = time(9, 30)
    last_entry = time(14, 0)
    contract_data = staticmethod(contract_data)

    def entry_signal(self, ctx, underlying, idx, day):
        if day.get("done") or len(idx) < 15:
            return None
        levels = prev_day_levels(idx, idx.index[-1])
        if levels is None:
            return None
        pdh, pdl, _ = levels
        close = float(idx["close"].iloc[-1])
        risk = self.p.atr_mult * float(atr(idx.iloc[-200:], 14).iloc[-1])
        if risk <= 0:
            return None
        if close > pdh:
            day["done"] = True
            return Signal("up", close - risk, close + self.p.r_target * risk, f"close {close:.2f} above PDH {pdh:.2f}")
        if close < pdl:
            day["done"] = True
            return Signal("down", close + risk, close - self.p.r_target * risk, f"close {close:.2f} below PDL {pdl:.2f}")
        return None
