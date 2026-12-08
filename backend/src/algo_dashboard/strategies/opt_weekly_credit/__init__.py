"""L07 — weekly credit spread / iron condor on an index (plan §6; the old M22 idea)."""

from ..registry import register
from .strategy import OptWeeklyCredit

register("opt-weekly-credit", OptWeeklyCredit)

__all__ = ["OptWeeklyCredit"]
