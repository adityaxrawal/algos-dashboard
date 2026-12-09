"""Shared per-category token-bucket rate limiter matching DhanHQ v2.6 limits."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import ClassVar

from ..clock import Clock, RealClock


@dataclass
class _Bucket:
    rate_per_sec: float
    capacity: float
    daily_cap: int | None
    tokens: float
    last_refill_mono: float
    day_key: str
    day_count: int = 0


class DhanRateLimiter:
    """Thread-safe shared rate limiter across all Dhan API callers.

    DhanHQ v2.6 limits (`docs/reference/dhan-api-docs.md` L9910-9932):
      - orders:       10 req/sec, 7,000/day
      - data:         5 req/sec, 100,000/day
      - marketfeed:   1 req/sec
      - optionchain:  1 req / 3 sec (0.333 req/sec)
      - non_trading:  20 req/sec, unlimited/day
    """

    CATEGORY_LIMITS: ClassVar[dict[str, tuple[float, float, int | None]]] = {
        "orders": (10.0, 10.0, 7_000),
        "data": (5.0, 5.0, 100_000),
        "marketfeed": (1.0, 1.0, None),
        "optionchain": (1.0 / 3.0, 1.0, None),
        "non_trading": (20.0, 20.0, None),
    }

    # Run just under the published rate: a client that sends exactly N/s is still rejected by the server
    # whenever network jitter bunches two requests together (found by the fake-server enforcement test).
    SAFETY_FACTOR: ClassVar[float] = 0.9

    def __init__(self, clock: Clock | None = None, *, enabled: bool = True) -> None:
        self.clock = clock or RealClock()
        self.enabled = enabled
        self._lock = threading.Lock()
        now_m = time.monotonic()
        today = self.clock.today_ist().isoformat()
        self._buckets: dict[str, _Bucket] = {
            cat: _Bucket(
                rate_per_sec=rate * self.SAFETY_FACTOR,
                capacity=cap,
                daily_cap=dcap,
                tokens=cap,
                last_refill_mono=now_m,
                day_key=today,
            )
            for cat, (rate, cap, dcap) in self.CATEGORY_LIMITS.items()
        }

    def throttle(self, category: str, rate_per_sec: float) -> None:
        """Run `category` at `rate_per_sec` (0 < rate <= Dhan's published rate) with a burst of 1: for a bulk job that
        shares the account's limit with another running process (the dashboard during market hours)."""
        published = self.CATEGORY_LIMITS[category][0]
        if not 0 < rate_per_sec <= published:
            raise ValueError(f"{category} rate must be in (0, {published:g}] req/s, got {rate_per_sec:g}")
        with self._lock:
            b = self._buckets[category]
            b.rate_per_sec, b.capacity, b.tokens = rate_per_sec, 1.0, min(b.tokens, 1.0)

    SHARED: ClassVar[frozenset[str]] = frozenset({"data", "marketfeed", "optionchain"})

    def acquire(self, category: str = "data") -> None:
        if not self.enabled:
            return
        if category not in self._buckets:
            raise ValueError(f"unknown rate-limit category: {category!r}")
        self._acquire_local(category)
        if category in self.SHARED:  # M32.2: then the account-wide budget every process on this data dir shares
            from . import dhan_budget

            budget, lane = dhan_budget.current()
            if budget is not None:
                budget.acquire(category, lane)

    def rate_limited(self, category: str = "data", reason: str = "") -> None:
        """Dhan answered 429: start the shared cooldown (every process waits), when a shared budget is configured."""
        if category not in self.SHARED:
            return
        from . import dhan_budget

        budget, _ = dhan_budget.current()
        if budget is not None:
            budget.rate_limited(category, reason=reason)

    def _acquire_local(self, category: str) -> None:
        while True:
            wait_s = 0.0
            with self._lock:
                b = self._buckets[category]
                today = self.clock.today_ist().isoformat()
                if b.day_key != today:
                    b.day_key = today
                    b.day_count = 0
                if b.daily_cap is not None and b.day_count >= b.daily_cap:
                    raise RuntimeError(f"Dhan daily rate limit reached for category={category} ({b.daily_cap}/day)")
                now_m = time.monotonic()
                elapsed = max(0.0, now_m - b.last_refill_mono)
                b.tokens = min(b.capacity, b.tokens + elapsed * b.rate_per_sec)
                b.last_refill_mono = now_m
                if b.tokens >= 1.0:
                    b.tokens -= 1.0
                    b.day_count += 1
                    return
                wait_s = (1.0 - b.tokens) / b.rate_per_sec
            self.clock.sleep(min(wait_s, 1.0))

    def daily_usage(self) -> dict[str, int]:
        with self._lock:
            return {k: b.day_count for k, b in self._buckets.items()}
