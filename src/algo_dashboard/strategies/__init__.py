"""Strategy package.

The S1–S5 strategy implementations, their specs and the name→class registry
were removed in the strategy strip (docs/_work/01-audit.md). Only the generic
strategy seam (`base`) remains; the plugin contract that will repopulate this
package is specified in docs/STRATEGY_PLUGIN_CONTRACT.md (Planned).
"""

from .base import CapabilityCheck, ParamSpec, Strategy, StrategySpec, check_capability
from .registry import get as get_strategy
from .registry import ids as registered_ids
from .registry import register, unregister
from .registry import require as require_strategy

__all__ = [
    "CapabilityCheck",
    "ParamSpec",
    "Strategy",
    "StrategySpec",
    "check_capability",
    "get_strategy",
    "register",
    "registered_ids",
    "require_strategy",
    "unregister",
]
