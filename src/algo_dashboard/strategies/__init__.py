from .base import CapabilityCheck, ParamSpec, Strategy, StrategySpec, check_capability
from .gap_continuation import GapConfig, GapContinuationFade
from .momentum_basket import MomentumBasket, MomentumConfig
from .specs import STRATEGY_SPECS
from .squeeze import SqueezeBreakout, SqueezeConfig
from .vwap_reversion import VWAPReversion, VWAPReversionConfig

# s1-orb lives in algo_dashboard.orb; guarded import (see specs.py for the
# import-order rationale). When the guard trips, orb/__init__ self-registers.
try:
    from ..orb.strategy import ORBStrategy
except ImportError:  # pragma: no cover - import-order fallback
    ORBStrategy = None  # type: ignore[assignment]

STRATEGIES = {
    **({"s1-orb": ORBStrategy} if ORBStrategy is not None else {}),
    "s2-vwap": VWAPReversion,
    "s3-momentum": MomentumBasket,
    "s4-gap": GapContinuationFade,
    "s5-squeeze": SqueezeBreakout,
}

# CR-13: each strategy's native timeframe class — mixing these in a single
# `algod compare` run produced zero-trade results for the wrong-bar strategies.
STRATEGY_TIMEFRAME = {
    "s1-orb": "intraday",
    "s2-vwap": "intraday",
    "s3-momentum": "daily",
    "s4-gap": "intraday",
    "s5-squeeze": "daily",
}

__all__ = [
    "STRATEGIES",
    "STRATEGY_SPECS",
    "STRATEGY_TIMEFRAME",
    "CapabilityCheck",
    "GapConfig",
    "GapContinuationFade",
    "MomentumBasket",
    "MomentumConfig",
    "ORBStrategy",
    "ParamSpec",
    "SqueezeBreakout",
    "SqueezeConfig",
    "Strategy",
    "StrategySpec",
    "VWAPReversion",
    "VWAPReversionConfig",
    "check_capability",
]
