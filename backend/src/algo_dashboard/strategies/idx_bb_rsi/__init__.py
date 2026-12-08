"""L04 — Bollinger/RSI mean reversion on the index, traded with a 1-ITM option (plan §6)."""

from ..registry import register
from .strategy import IdxBbRsi

register("idx-bb-rsi", IdxBbRsi)

__all__ = ["IdxBbRsi"]
