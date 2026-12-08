"""L05 Gap at open (plan §6; prereg docs/research/prereg/idx-gap.md).

HYPOTHESIS: large opening gaps either fade (overreaction) or follow (news).

Rules on the index's 5-min bars: gap = today's first open / previous session's close - 1. If |gap| >= `gap_min` %, the
first bar (09:15-09:20) decides: `mode` fade enters against the gap, follow with it; the order fills at 09:20. Stop = the
first bar's opposite extreme (its low for a long, its high for a short). Target: fade = the previous close; follow =
2 x the risk. Exit at `exit_time` otherwise. Execution: `_shared/index_signal_option.py`.
"""

from __future__ import annotations

from datetime import time
from typing import Literal

from pydantic import Field

from ...backtest.indicators import atr
from .._shared.index_signal_option import IndexSignalOption, Signal, contract_data
from .._shared.option_params import IndexOptionParams
from .._shared.session_levels import gap_pct, prev_day_levels

FOLLOW_R = 2.0


class IdxGapParams(IndexOptionParams):
    gap_min: float = Field(0.5, ge=0.1, le=3.0, description="Minimum |gap|, percent (grid 0.3/0.5/0.75)")
    mode: Literal["fade", "follow"] = Field("fade", description="Trade against the gap (fade) or with it (follow)")
    exit_time: Literal["11:00", "15:15"] = Field("15:15", description="Time exit (grid 11:00/15:15)")
    min_stop_atr: float = Field(0.0, ge=0.0, le=3.0, description="Least stop distance in ATR(14) of 5-min bars; 0 = off (prereg decides)")


class IdxGap(IndexSignalOption):
    name = "idx-gap"
    version = "1.0.0"
    summary = "L05: index opening gap, faded or followed with a 1-strike-ITM weekly option"
    params_model = IdxGapParams
    first_entry = time(9, 20)
    last_entry = time(9, 20)
    contract_data = staticmethod(contract_data)

    def __init__(self, **params):
        super().__init__(**params)
        self.exit_time = time.fromisoformat(self.p.exit_time)

    def entry_signal(self, ctx, underlying, idx, day):
        now = idx.index[-1]
        g = gap_pct(idx, now)
        prev = prev_day_levels(idx, now)
        if g is None or prev is None or abs(g) < self.p.gap_min:
            return None
        bar = idx.iloc[-1]
        close, prev_close = float(bar["close"]), prev[2]
        up = (g > 0) == (self.p.mode == "follow")
        stop = float(bar["low"]) if up else float(bar["high"])
        if self.p.min_stop_atr > 0:  # a tiny first bar would size the trade huge: keep the stop at least k x ATR away
            a = float(atr(idx.iloc[-200:], 14).iloc[-1])
            far = close - self.p.min_stop_atr * a if up else close + self.p.min_stop_atr * a
            stop = min(stop, far) if up else max(stop, far)
        risk = abs(close - stop)
        if risk <= 0:
            return None
        if self.p.mode == "fade":
            target = prev_close
        else:
            target = close + FOLLOW_R * risk if up else close - FOLLOW_R * risk
        return Signal("up" if up else "down", stop, target, f"gap {g:+.2f} % {self.p.mode}")
