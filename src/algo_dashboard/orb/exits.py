"""Exit rules — the approved trailing model (pure functions).

Lifecycle of the protective stop (per side, mirrored for shorts):

1. **Initial stop** — opposite side of the OR (`stop_anchor="opposite_or"`).
2. **Breakeven ratchet** — once unrealized P&L reaches `breakeven_trigger_r` R,
   the stop moves to the entry (fill) price.
3. **Trail** — from then on the stop ratchets to
   `best_price - trail_distance` behind the best price since entry, never
   loosening. `trail_distance` defaults to `trail_distance_mult x OR width`
   (the approved model); with `trail_mode="atr"` the strategy precomputes an
   absolute distance `trail_atr_k x ATR(trail_atr_period, 5m)` at arm time and
   passes it in (management is denominated in underlying points, so the ATR is
   taken on the underlying frame).

There is NO fixed target: the only exits are stop/trail hits (evaluated on the
bar's high/low, stop-first) and the square-off time exit. The decision bar is
`cfg.square_off` (14:55) — the resulting MARKET order fills on the 15:00 bar.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ExitDecision:
    reason: str  # "stop" | "breakeven stop" | "trail stop" | "time exit"


def initial_stop(side: str, or_high: float, or_low: float) -> float:
    return or_low if side == "long" else or_high


def breakeven_trigger_price(side: str, entry_ref: float, init_risk: float, trigger_r: float) -> float:
    """Price at which the stop ratchets to breakeven (None-ish when disabled: ±inf)."""
    if trigger_r <= 0:
        return float("-inf") if side == "long" else float("inf")
    return entry_ref + trigger_r * init_risk if side == "long" else entry_ref - trigger_r * init_risk


def update_management(
    *,
    side: str,
    bar_high: float,
    bar_low: float,
    entry_ref: float,
    init_risk: float,
    stop: float,
    best: float,
    be_engaged: bool,
    or_width: float,
    cfg_trigger_r: float,
    cfg_trail_mult: float,
    trail_distance: float | None = None,
) -> tuple[float, float, bool]:
    """Advance (stop, best, be_engaged) after observing one management bar.

    Breakeven engages from the bar that *reaches* the trigger level (its own
    extreme counts); the trail then ratchets behind the best price including
    the current bar. `trail_distance` (absolute price units) overrides the
    OR-width formula when provided (B3 ATR-scaled trail).
    """
    dist = trail_distance if trail_distance is not None else cfg_trail_mult * or_width
    if side == "long":
        best = max(best, bar_high)
        trigger = breakeven_trigger_price(side, entry_ref, init_risk, cfg_trigger_r)
        if not be_engaged and cfg_trigger_r > 0 and bar_high >= trigger:
            be_engaged = True
            stop = max(stop, entry_ref)
        if be_engaged:
            trail = best - dist
            stop = max(stop, trail)
    else:
        best = min(best, bar_low)
        trigger = breakeven_trigger_price(side, entry_ref, init_risk, cfg_trigger_r)
        if not be_engaged and cfg_trigger_r > 0 and bar_low <= trigger:
            be_engaged = True
            stop = min(stop, entry_ref)
        if be_engaged:
            trail = best + dist
            stop = min(stop, trail)
    return stop, best, be_engaged


def evaluate_exit(
    *,
    side: str,
    bar_high: float,
    bar_low: float,
    stop: float,
    be_engaged: bool,
    entry_ref: float,
    bar_time,
    square_off_time,
    hold_over_square_off: bool = False,
    derisk_time=None,
) -> ExitDecision | None:
    """Stop-first intrabar evaluation, then the de-risk exit (B4), then the
    square-off time exit.

    Same-candle ambiguity (stop touch on the square-off decision bar) resolves
    stop-first — the conservative reading. Exit labels: `stop` (initial),
    `breakeven stop` (stop ratcheted to entry), `trail stop` (stop trailed
    beyond entry), `de-risk exit` (B4: still unprotected at `derisk_time`).
    """
    if side == "long":
        stop_hit = bar_low <= stop
        beyond_entry = stop > entry_ref
    else:
        stop_hit = bar_high >= stop
        beyond_entry = stop < entry_ref
    if stop_hit:
        if not be_engaged:
            return ExitDecision("stop")
        return ExitDecision("trail stop" if beyond_entry else "breakeven stop")
    if derisk_time is not None and not be_engaged and bar_time >= derisk_time:
        return ExitDecision("de-risk exit")
    if not hold_over_square_off and bar_time >= square_off_time:
        return ExitDecision("time exit")
    return None
