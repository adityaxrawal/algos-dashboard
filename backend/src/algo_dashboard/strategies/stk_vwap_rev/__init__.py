"""L10 — intraday VWAP reversion on NIFTY 50 stocks (plan §6)."""

from ..registry import register
from .strategy import StkVwapRev

register("stk-vwap-rev", StkVwapRev)

__all__ = ["StkVwapRev"]
