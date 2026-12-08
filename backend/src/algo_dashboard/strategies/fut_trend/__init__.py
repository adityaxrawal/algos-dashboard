"""L08 — NIFTY futures time-series trend (plan §6)."""

from ..registry import register
from .strategy import FutTrend

register("fut-trend", FutTrend)

__all__ = ["FutTrend"]
