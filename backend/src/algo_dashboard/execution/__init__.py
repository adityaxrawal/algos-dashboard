"""Execution package: broker adapters, safety risk manager, order FSM, protective stops, and kill switch."""

from .broker import Broker, OrderResult
from .dhan_live import DhanBroker, DhanHttpAdapter, slice_by_freeze_qty
from .email_outbox import AlertOutbox
from .killswitch import KillSwitchCoordinator
from .order_fsm import (
    InvalidOrderTransition,
    OrderRecord,
    OrderState,
    OrderStateMachine,
    map_dhan_status,
)
from .paper import PaperBroker
from .protective_stops import (
    ProtectiveStopConfig,
    ProtectiveStopManager,
    ProtectiveStopRecord,
    compute_option_stop_limit,
)
from .risk import RiskLimits, RiskManager
from .runner import LiveBarBuilder, LoopConfig, PortfolioState, TradingLoop

__all__ = [
    "AlertOutbox",
    "Broker",
    "DhanBroker",
    "DhanHttpAdapter",
    "InvalidOrderTransition",
    "KillSwitchCoordinator",
    "LiveBarBuilder",
    "LoopConfig",
    "OrderRecord",
    "OrderResult",
    "OrderState",
    "OrderStateMachine",
    "PaperBroker",
    "PortfolioState",
    "ProtectiveStopConfig",
    "ProtectiveStopManager",
    "ProtectiveStopRecord",
    "RiskLimits",
    "RiskManager",
    "TradingLoop",
    "compute_option_stop_limit",
    "map_dhan_status",
    "slice_by_freeze_qty",
]
