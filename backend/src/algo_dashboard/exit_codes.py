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


#: M33.3: what an exit code means, for the dashboard's run console. 124 / 130 / negative codes come from the runner.
MEANINGS = {
    OK: "OK: everything asked for is stored (or already was)",
    PARTIAL: "partial or red: some items failed, or a check found a problem; see the log, run again to retry",
    AUTH: "token rejected: renew the Dhan token, then run again",
    BUSY: "busy: another run holds the lock; wait for it to finish",
    BUDGET: "budget used up: the day's request budget is spent; run again tomorrow or raise the cap",
    124: "timed out and was stopped",
    127: "could not start: the algod program was not found (see the log)",
    130: "interrupted",
}


def meaning(code: int | None) -> str:
    if code is None:
        return "no exit code: the process ended without reporting (stopped, or the Mac restarted)"
    if code < 0:
        return f"stopped by signal {-code}"
    return MEANINGS.get(code, f"failed (exit {code})")
