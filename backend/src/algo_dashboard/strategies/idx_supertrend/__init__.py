"""L03 — intraday Supertrend flips on the index, traded with a 1-ITM option (plan §6)."""

from ..registry import register
from .strategy import IdxSupertrend

register("idx-supertrend", IdxSupertrend)

__all__ = ["IdxSupertrend"]
