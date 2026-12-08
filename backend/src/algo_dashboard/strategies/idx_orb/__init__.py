"""L01 — opening-range breakout on the index, traded with a 1-ITM option (plan §6)."""

from ..registry import register
from .strategy import IdxOrb

register("idx-orb", IdxOrb)

__all__ = ["IdxOrb"]
