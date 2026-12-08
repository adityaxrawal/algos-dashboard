"""L02 — previous-day high/low breakout on the index, traded with a 1-ITM option (plan §6)."""

from ..registry import register
from .strategy import IdxPdhl

register("idx-pdhl", IdxPdhl)

__all__ = ["IdxPdhl"]
