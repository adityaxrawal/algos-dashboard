"""Strategy package.

The S1–S5 strategy implementations, their specs and the name→class registry
were removed in the strategy strip (docs/_work/01-audit.md). Only the generic
strategy seam (`base`) remains; the plugin contract that will repopulate this
package is specified in docs/STRATEGY_PLUGIN_CONTRACT.md (Planned).
"""

from .base import CapabilityCheck, ParamSpec, Strategy, StrategySpec, check_capability

__all__ = [
    "CapabilityCheck",
    "ParamSpec",
    "Strategy",
    "StrategySpec",
    "check_capability",
]
