"""Strategies importable by a SPAWNED child process (tests/ is on sys.path): used by test_isolation.py via `plugin_modules`."""

from __future__ import annotations

import os

from pydantic import BaseModel

from algo_dashboard.strategies import Strategy, registry
from algo_dashboard.types import OrderIntent, ProductType, Side


class _P(BaseModel):
    qty: int = 5


class IsoBuyer(Strategy):
    name = "iso-buyer"
    version = "1.0.0"
    summary = "buys qty once on the first bar"
    params_model = _P

    def __init__(self, qty: int = 5) -> None:
        self.qty, self.done = qty, False

    def on_bar(self, ctx):
        if self.done:
            return []
        self.done = True
        sym = next(iter(ctx.instruments))
        return [OrderIntent(sym, Side.BUY, self.qty, product=ProductType.INTRADAY, tag="iso", reason="isolation test entry")]


class IsoCrasher(Strategy):
    name = "iso-crasher"
    version = "1.0.0"
    summary = "kills its own process on the first bar (simulates a segfault / OOM kill)"
    params_model = _P

    def __init__(self, qty: int = 5) -> None:
        pass

    def on_bar(self, ctx):
        os._exit(3)


class IsoFnoCall(Strategy):
    name = "iso-fno-call"
    version = "1.0.0"
    summary = "buys one lot of the at-the-money call through ctx.contracts"
    params_model = _P

    def __init__(self, qty: int = 65) -> None:
        self.qty, self.done = qty, False

    def on_bar(self, ctx):
        if self.done or not ctx.contracts:
            return []
        sym = ctx.contracts.atm("NIFTY", "CE")
        if sym is None:
            return []
        self.done = True
        return [OrderIntent(sym, Side.BUY, self.qty, product=ProductType.MARGIN, tag="iso-fno", reason="isolation F&O entry")]


NAMES = ("iso-buyer", "iso-crasher", "iso-fno-call")


def register() -> None:
    """Explicit on purpose: registering at import would put a process-killing strategy in front of the plugin-contract test."""
    for name, cls in (("iso-buyer", IsoBuyer), ("iso-crasher", IsoCrasher), ("iso-fno-call", IsoFnoCall)):
        registry.unregister(name)
        registry.register(name, cls)


def unregister() -> None:
    for name in NAMES:
        registry.unregister(name)
