"""ORB — Opening Range Breakout, rebuilt from scratch against the approved spec.

Module map (strategy logic is independent of the presentation layer):

- `config`         parameter schedule (ORBConfig)
- `data`           market-data validation + modelled option-vehicle construction
- `opening_range`  OR calculation (exact window extremes from finest bars)
- `signals`        breakout detection + filter stack with skip attribution
- `exits`          trailing stop model (initial -> breakeven @ +1R -> trail)
- `sizing`         risk-based position sizing (lot floors, margin caps)
- `risk`           per-trade budget + daily trade discipline
- `lifecycle`      per-symbol trade state machine (fill-anchored R math)
- `strategy`       Strategy-interface adapter (engine/live-loop integration)
- `costs`          transaction-cost surface (shared Budget-2026 schedule)
- `analytics`      performance analytics incl. CAGR (compound, calendar-based)
- `backtest`       flag-pinning backtest runner over the shared engine
- `spec`           declarative StrategySpec for the dashboard/CLI
"""

from .analytics import cagr, compute_report
from .backtest import ORBRunConfig, ORBRunResult, run_backtest
from .config import ORBConfig
from .lifecycle import TradeState
from .opening_range import OpeningRange, mark_range
from .spec import ORB_SPEC
from .strategy import ORBStrategy, build_orb_config

# ---- registry self-registration -------------------------------------------
# s1-orb registers itself into the shared strategy registries at import time.
# The imports in `strategies/specs.py` / `strategies/__init__.py` are guarded
# against partial-import cycles, so whichever package is imported first, the
# registries always end up complete. Each assignment is guarded because in the
# strategies-first order these dicts may not exist yet (the guarded import in
# `strategies/*` completes the registration in that case).
try:
    from ..strategies import STRATEGIES, STRATEGY_SPECS, STRATEGY_TIMEFRAME

    STRATEGY_SPECS.setdefault("s1-orb", ORB_SPEC)
    STRATEGIES.setdefault("s1-orb", ORBStrategy)
    STRATEGY_TIMEFRAME.setdefault("s1-orb", "intraday")
except ImportError:  # pragma: no cover - import-order fallback
    pass

__all__ = [
    "ORBConfig",
    "ORBRunConfig",
    "ORBRunResult",
    "ORB_SPEC",
    "ORBStrategy",
    "OpeningRange",
    "TradeState",
    "build_orb_config",
    "cagr",
    "compute_report",
    "mark_range",
    "run_backtest",
]
