"""L05 — opening gap fade/follow on the index, traded with a 1-ITM option (plan §6)."""

from ..registry import register
from .strategy import IdxGap

register("idx-gap", IdxGap)

__all__ = ["IdxGap"]
