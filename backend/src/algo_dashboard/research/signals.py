"""Signal contract (QS-SIG-01).

A signal maps point-in-time data to a forecast per symbol per date. The data is a *panel*: a dict of wide frames
(dates × symbols) such as ``close`` and ``volume``; the forecast is one wide frame on the same dates and symbols. A
value at date *t* may use data up to and including *t* (the close of the completed bar), never later; orders that act
on it fill at the next bar at the earliest. Each signal declares a :class:`SignalSpec`: its horizon in trading days
and its scale (``score``: roughly −1..+1, ``rank``: 0..1).

Concrete signals live in ``strategies/_shared/signals/`` and call :func:`register`; this module never names one (D7).
"""

from __future__ import annotations

import importlib
import pkgutil
import re
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar

import numpy as np
import pandas as pd

_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
KINDS = ("score", "rank")
# How the forecast is traded, for its evaluation: hold from the close of t (delivery), or open at the next session's
# open and close by a later session's close (intraday when horizon = 1).
RETURN_BASES = ("close_to_close", "next_open_to_close")
PRODUCTS = ("CNC", "INTRADAY")  # which cost model round trip the net spread pays
MAX_HORIZON = 60

Panel = dict[str, pd.DataFrame]


@dataclass(frozen=True)
class SignalSpec:
    id: str
    version: int
    horizon: int  # trading days the forecast is meant for
    kind: str  # "score" (−1..+1) or "rank" (0..1)
    rationale: str  # the economic reason, written before testing (§6.1)
    returns: str = "close_to_close"
    product: str = "CNC"

    def __post_init__(self) -> None:
        if not _ID.match(self.id or ""):
            raise ValueError(f"signal id must be lowercase letters, digits, '-' or '_', got {self.id!r}")
        if not isinstance(self.version, int) or self.version < 1:
            raise ValueError("signal version must be a positive integer")
        if not isinstance(self.horizon, int) or not 1 <= self.horizon <= MAX_HORIZON:
            raise ValueError(f"signal horizon must be 1..{MAX_HORIZON} trading days")
        if self.kind not in KINDS:
            raise ValueError(f"signal kind must be one of {KINDS}")
        if not (self.rationale or "").strip():
            raise ValueError("a signal needs a written economic rationale")
        if self.returns not in RETURN_BASES:
            raise ValueError(f"signal returns basis must be one of {RETURN_BASES}")
        if self.product not in PRODUCTS:
            raise ValueError(f"signal product must be one of {PRODUCTS}")


class Signal(ABC):
    spec: ClassVar[SignalSpec]

    @abstractmethod
    def compute(self, panel: Panel) -> pd.DataFrame:
        """Forecast frame (dates × symbols) from the panel; NaN where there is no view."""


def validate_forecast(spec: SignalSpec, forecast: pd.DataFrame, panel: Panel) -> None:
    """Raise ValueError unless ``forecast`` is a frame on the panel's dates and symbols, on the declared scale."""
    if not isinstance(forecast, pd.DataFrame):
        raise TypeError(f"{spec.id}: compute() must return a DataFrame (dates × symbols)")
    close = panel["close"]
    extra_cols = forecast.columns.difference(close.columns)
    if len(extra_cols):
        raise ValueError(f"{spec.id}: forecast has symbols not in the panel: {list(extra_cols)[:5]}")
    extra_rows = forecast.index.difference(close.index)
    if len(extra_rows):
        raise ValueError(f"{spec.id}: forecast has dates not in the panel: {list(extra_rows)[:3]}")
    values = forecast.to_numpy(dtype=float)
    if np.isinf(values).any():
        raise ValueError(f"{spec.id}: forecast has infinite values")
    lo, hi = (-1.0, 1.0) if spec.kind == "score" else (0.0, 1.0)
    finite = values[~np.isnan(values)]
    if finite.size and (finite.min() < lo - 1e-9 or finite.max() > hi + 1e-9):
        raise ValueError(f"{spec.id}: {spec.kind} values outside [{lo:g}, {hi:g}]: {finite.min():.4g}..{finite.max():.4g}")


def lookahead_violations(signal: Signal, panel: Panel, cut: int) -> int:
    """Cells on or before row ``cut`` that change when every row after it is altered. Must be 0."""
    base = signal.compute(panel)
    mutated = {}
    for name, frame in panel.items():
        f = frame.copy()
        num = f.select_dtypes("number").columns
        f.iloc[cut + 1 :, f.columns.get_indexer(num)] = f.iloc[cut + 1 :][num].to_numpy() * 3.0 + 17.0
        mutated[name] = f
    other = signal.compute(mutated)
    head = panel["close"].index[: cut + 1]
    a = base.reindex(head).to_numpy(dtype=float)
    b = other.reindex(index=head, columns=base.columns).to_numpy(dtype=float)
    same = (a == b) | (np.isnan(a) & np.isnan(b))
    return int((~same).sum())


# --- registry -----------------------------------------------------------------------------------------------------

_lock = threading.Lock()
_SIGNALS: dict[str, type[Signal]] = {}


def register(cls: type[Signal]) -> type[Signal]:
    spec = getattr(cls, "spec", None)
    if not isinstance(spec, SignalSpec):
        raise TypeError("a signal class needs a SignalSpec as `spec`")
    with _lock:
        _SIGNALS[spec.id] = cls
    return cls


def unregister(signal_id: str) -> None:
    with _lock:
        _SIGNALS.pop(signal_id, None)


def get(signal_id: str) -> type[Signal] | None:
    with _lock:
        return _SIGNALS.get(signal_id)


def ids() -> list[str]:
    with _lock:
        return sorted(_SIGNALS)


def discover(package: str = "algo_dashboard.strategies._shared.signals") -> list[str]:
    """Import every module of the shared-signals package (each registers its signals). Idempotent."""
    pkg = importlib.import_module(package)
    loaded = []
    for mod in pkgutil.iter_modules(pkg.__path__):
        importlib.import_module(f"{package}.{mod.name}")
        loaded.append(mod.name)
    return loaded
