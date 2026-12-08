"""L09 — opening-range breakout on stocks in play (plan §6)."""

from ..registry import register
from .strategy import StkOrb

register("stk-orb", StkOrb)

__all__ = ["StkOrb"]
