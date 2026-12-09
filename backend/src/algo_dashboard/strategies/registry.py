"""Strategy plugin registry (host side of STRATEGY_PLUGIN_CONTRACT.md).

The platform ships **zero strategies** — plugins call `register()` when their
module is imported (M6). Everything else (backtests, deployments, the
Strategy library page) consults this registry generically.
"""

from __future__ import annotations

import threading
from typing import Any

from ..errors import AppError

_lock = threading.Lock()
_REGISTRY: dict[str, type] = {}


def register(strategy_id: str, cls: type) -> None:
    if not strategy_id or not isinstance(strategy_id, str):
        raise ValueError("strategy_id must be a non-empty string")
    with _lock:
        _REGISTRY[strategy_id] = cls


def unregister(strategy_id: str) -> None:
    with _lock:
        _REGISTRY.pop(strategy_id, None)


def get(strategy_id: str) -> type | None:
    with _lock:
        return _REGISTRY.get(strategy_id)


def require(strategy_id: str) -> type:
    cls = get(strategy_id)
    if cls is None:
        raise AppError(
            f"Unknown strategy {strategy_id!r} — no strategies registered"
            if not ids()
            else f"Unknown strategy {strategy_id!r}",
            error_code="PRECONDITION_FAILED",
            http_status=412,
            details={"registered": ids()},
        )
    return cls


def discover() -> list[str]:
    """Import every plugin sub-package of `strategies/` (each registers itself). Idempotent."""
    import importlib
    import pkgutil

    from .. import strategies as pkg

    loaded: list[str] = []
    for mod in pkgutil.iter_modules(pkg.__path__):
        if mod.ispkg:
            importlib.import_module(f"{pkg.__name__}.{mod.name}")
            loaded.append(mod.name)
    return loaded


def ids() -> list[str]:
    with _lock:
        return sorted(_REGISTRY)


def summaries() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for sid in ids():
        cls = get(sid)
        out.append(
            {
                "strategy_id": sid,
                "name": str(getattr(cls, "name", sid)),
                "version": str(getattr(cls, "version", "0.0.0")),
                "summary": str(getattr(cls, "summary", "") or ""),
                "has_params_schema": getattr(cls, "params_model", None) is not None,
                # M31.3: the bar timeframes it supports ([] = any); a deployment picks one, default its only one else 5m
                "timeframes": list(getattr(cls, "timeframes", ()) or ()),
            }
        )
    return out
