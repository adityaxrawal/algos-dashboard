"""Strategy package: the plugin base (`base`), the registry, and one sub-package per plugin.

Strategy code lives ONLY here (see docs/guides/strategy-plugins.md). Plugins register themselves on import and are
discovered at app start via `registry.discover()`.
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
