"""One exit-code table for every data command (data-commands fix plan P1-2; decisions D-5, D-9, D-10).

The nightly job treats any non-zero code as a failed step."""

from __future__ import annotations

OK = 0       # everything asked for is stored (or was already)
PARTIAL = 1  # some items failed (network, upstream, rate limit): run the same command again to retry them
AUTH = 2     # Dhan rejected the token: renew it, then run again
BUSY = 3     # another bulk fetch holds the lock: wait for it to finish
BUDGET = 4   # the day's request budget (shared daily cap or --max-requests) is used up: rerun tomorrow or raise the cap

_STOPS = {None: OK, "auth": AUTH, "rate-limit": PARTIAL, "upstream": PARTIAL, "budget": BUDGET, "daily-cap": BUDGET}


def for_stop(stopped: str | None) -> int:
    """The code for a backfill's `stopped` reason (`fno_backfill` / `bars_backfill` results)."""
    return _STOPS.get(stopped, PARTIAL)
