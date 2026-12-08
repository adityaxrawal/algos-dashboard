"""L01 Opening-range breakout (plan §6; prereg docs/research/prereg/idx-orb.md).

HYPOTHESIS: early range breaks carry institutional order flow for the rest of the day.

Rules on the index's 5-min bars: OR = high/low of the first `or_min` minutes. Long when a bar closes above OR high
+ 0.05 %, short when it closes below OR low - 0.05 %; the first breakout of the day only; last entry 13:30. Stop = the
opposite side of the OR; target = `r_target` x the risk (entry close to stop). Exit at 15:15 otherwise. Execution and
sizing: `_shared/index_signal_option.py`.
"""

from __future__ import annotations

from datetime import time

from pydantic import Field

from .._shared.index_signal_option import IndexSignalOption, Signal, contract_data
from .._shared.option_params import IndexOptionParams
from .._shared.session_levels import opening_range

BUFFER = 0.0005


class IdxOrbParams(IndexOptionParams):
    or_min: int = Field(15, ge=5, le=120, description="Opening-range length, minutes (grid 15/30/60)")
    r_target: float = Field(2.0, ge=0.5, le=5.0, description="Target as a multiple of the risk (grid 1.5/2/3)")


class IdxOrb(IndexSignalOption):
    name = "idx-orb"
    version = "1.0.0"
    summary = "L01: index opening-range breakout, traded with a 1-strike-ITM weekly option"
    params_model = IdxOrbParams
    last_entry = time(13, 30)
    contract_data = staticmethod(contract_data)

    def entry_signal(self, ctx, underlying, idx, day):
        if day.get("done"):
            return None
        now = idx.index[-1]
        orng = opening_range(idx, now, self.p.or_min)
        if orng is None or now.hour * 60 + now.minute < 9 * 60 + 15 + self.p.or_min:  # bars inside the OR are not breakouts
            return None
        hi, lo = orng
        close = float(idx["close"].iloc[-1])
        if close > hi * (1 + BUFFER):
            day["done"] = True
            risk = close - lo
            return Signal("up", lo, close + self.p.r_target * risk, f"close {close:.2f} above OR high {hi:.2f}")
        if close < lo * (1 - BUFFER):
            day["done"] = True
            risk = hi - close
            return Signal("down", hi, close - self.p.r_target * risk, f"close {close:.2f} below OR low {lo:.2f}")
        return None
