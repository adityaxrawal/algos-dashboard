from .base import Strategy
from .gap_continuation import GapConfig, GapContinuationFade
from .momentum_basket import MomentumBasket, MomentumConfig
from .orb import OpeningRangeBreakout, ORBConfig
from .squeeze import SqueezeBreakout, SqueezeConfig
from .vwap_reversion import VWAPReversion, VWAPReversionConfig

STRATEGIES = {
    "s1-orb": OpeningRangeBreakout,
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
    "GapConfig",
    "GapContinuationFade",
    "MomentumBasket",
    "MomentumConfig",
    "ORBConfig",
    "OpeningRangeBreakout",
    "SqueezeBreakout",
    "SqueezeConfig",
    "Strategy",
    "VWAPReversion",
    "VWAPReversionConfig",
]
