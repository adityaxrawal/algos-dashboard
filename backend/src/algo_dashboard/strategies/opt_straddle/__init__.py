"""L06 — 09:20 hedged short straddle (iron fly) on an index (plan §6)."""

from ..registry import register
from .strategy import OptStraddle

register("opt-straddle", OptStraddle)

__all__ = ["OptStraddle"]
