"""L03 Supertrend intraday trend (plan §6; prereg docs/research/prereg/idx-supertrend.md).

HYPOTHESIS: intraday trends persist long enough to pay for the option spread.

Rules on the index's 5-min bars: Supertrend(`st_period`, `st_mult`) computed on TODAY's bars only (it restarts every
session, valid from its `st_period`-th bar). Enter on a flip (up -> long call, down -> long put), signal bars closing by
14:30; exit on the opposite flip or at 15:15. The Supertrend line at entry is the index stop used for sizing (a close
through it is the opposite flip). Execution: `_shared/index_signal_option.py`.
"""

from __future__ import annotations

from datetime import time

from pydantic import Field

from ...backtest.indicators import supertrend
from .._shared.index_signal_option import IndexSignalOption, Signal, contract_data
from .._shared.option_params import IndexOptionParams
from ..base import current_session


class IdxSupertrendParams(IndexOptionParams):
    st_period: int = Field(10, ge=3, le=30, description="Supertrend ATR period, bars (grid 7/10/14)")
    st_mult: float = Field(3.0, ge=1.0, le=6.0, description="Supertrend ATR multiple (grid 2/3/4)")


class IdxSupertrend(IndexSignalOption):
    name = "idx-supertrend"
    version = "1.0.0"
    summary = "L03: intraday Supertrend flips on the index, traded with a 1-strike-ITM weekly option"
    params_model = IdxSupertrendParams
    last_entry = time(14, 30)
    contract_data = staticmethod(contract_data)

    def _st(self, idx):
        today = current_session(idx, idx.index[-1])
        return supertrend(today, self.p.st_period, self.p.st_mult)

    def entry_signal(self, ctx, underlying, idx, day):
        st = self._st(idx)
        if len(st) < 2 or st["direction"].iloc[-2:].isna().any():
            return None
        prev, cur = st["direction"].iloc[-2], st["direction"].iloc[-1]
        if prev == cur:
            return None
        line = float(st["supertrend"].iloc[-1])
        return Signal("up" if cur > 0 else "down", line, None, f"supertrend flip {'up' if cur > 0 else 'down'} (line {line:.2f})")

    def exit_signal(self, ctx, underlying, idx, pos):
        st = self._st(idx)
        if not len(st) or st["direction"].isna().iloc[-1]:
            return None
        cur = st["direction"].iloc[-1]
        if (pos.direction == "up" and cur < 0) or (pos.direction == "down" and cur > 0):
            return "opposite supertrend flip"
        return None
