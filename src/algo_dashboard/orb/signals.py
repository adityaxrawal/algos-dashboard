"""Breakout detection and the per-filter entry gate stack.

`evaluate_entry` is a pure function: given the session context and the just
closed signal bar it returns either an `EntrySignal` or a `Skip` with the
filter's name so the backtest report can attribute every skipped setup
(`skipped_gap`, `skipped_width`, `skipped_volume`, `skipped_vwap`,
`skipped_window`, `skipped_blackout`, `skipped_recross`).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import date

import pandas as pd

from .config import ORBConfig
from .opening_range import OpeningRange


class SlotVolumeBaseline:
    """Incremental time-of-day volume baseline.

    Absorbs every newly closed bar into its time-of-day slot's rolling window
    (last `slot_lookback_sessions` sessions) so `baseline()` is O(1). Falls
    back to the N-bar average when a slot has fewer than `min_same_slot_samples`
    prior samples (or when `mode="bars"`). The current (not yet closed) bar is
    never included in its own baseline.
    """

    def __init__(self, cfg: ORBConfig) -> None:
        self._cfg = cfg
        maxlen = max(int(cfg.slot_lookback_sessions or 0), 1)
        self._slots: dict = {}
        self._maxlen = maxlen
        self._absorbed: int = 0
        self._watermark = None

    def _absorb(self, frame: pd.DataFrame, start: int, stop: int) -> None:
        times = frame.index[start:stop].time
        vols = frame["volume"].to_numpy(dtype=float)[start:stop]
        for t_val, v_val in zip(times, vols):
            hist = self._slots.get(t_val)
            if hist is None:
                hist = self._slots[t_val] = deque(maxlen=self._maxlen)
            hist.append(float(v_val))

    def _sync(self, frame: pd.DataFrame) -> None:
        """Absorb all bars except the last (current) one; rebuild on frame change."""
        n = len(frame)
        if n == 0:
            return
        last_ts = frame.index[-1]
        if (
            self._absorbed > 0
            and n > self._absorbed
            and self._watermark is not None
            and frame.index[self._absorbed - 1] == self._watermark
        ):
            self._absorb(frame, self._absorbed - 1, n - 1)
        elif self._absorbed != n - 1 or self._watermark != last_ts:
            self._slots.clear()
            self._absorb(frame, 0, n - 1)
        self._absorbed = n
        self._watermark = last_ts

    def baseline(self, frame: pd.DataFrame, slot) -> float:
        """Volume baseline for a bar at `slot` (excluding the current bar)."""
        self._sync(frame)
        cfg = self._cfg
        hist = self._slots.get(slot)
        if (
            cfg.volume_baseline == "same_slot"
            and hist is not None
            and len(hist) >= cfg.min_same_slot_samples
        ):
            avg = sum(hist) / len(hist)
            if avg > 0:
                return avg
        prev = frame.iloc[-1 - cfg.volume_lookback_bars : -1]
        return float(prev["volume"].mean()) if len(prev) else 0.0


@dataclass(frozen=True)
class EntrySignal:
    side: str  # "long" | "short"


@dataclass(frozen=True)
class Skip:
    reason: str  # diagnostic key, e.g. "skipped_gap"


EntryOutcome = EntrySignal | Skip


def breakout_side(close: float, rng: OpeningRange) -> str | None:
    if close > rng.high:
        return "long"
    if close < rng.low:
        return "short"
    return None


def vwap_aligned(session_bars: pd.DataFrame, close: float, *, is_long: bool) -> bool:
    """True when `close` sits on the trend side of the session VWAP (TP*volume)."""
    if session_bars is None or session_bars.empty:
        return True
    vol = session_bars["volume"].to_numpy(dtype=float)
    vol_sum = float(vol.sum())
    if vol_sum <= 0:
        return True
    tp = ((session_bars["high"] + session_bars["low"] + session_bars["close"]) / 3.0).to_numpy(dtype=float)
    vwap = float((tp * vol).sum() / vol_sum)
    return close >= vwap if is_long else close <= vwap


def volume_ok(
    bar_volume: float,
    baseline_volume: float,
    cfg: ORBConfig,
) -> bool:
    """Bar volume must clear `volume_confirm_mult` x baseline (baseline supplied
    by the caller, computed over the same-slot or N-bar history)."""
    if bar_volume <= 0:
        return False
    return baseline_volume > 0 and bar_volume > cfg.volume_confirm_mult * baseline_volume


def pre_filters(
    *,
    now: pd.Timestamp,
    day: date,
    gap: float | None,
    roll_day: bool,
    rng: OpeningRange,
    cfg: ORBConfig,
) -> Skip | None:
    """Entry gates independent of the breakout bar itself (shared by both
    entry modes): blackout days, entry window, overnight gap, OR width."""
    if day in cfg.event_days:
        return Skip("skipped_blackout")

    # entry window: bars must close before or_end + entry_window_min (exclusive)
    if cfg.entry_window_min > 0:
        cutoff_minutes = (cfg.or_end.hour * 60 + cfg.or_end.minute) + cfg.entry_window_min
        bar_minutes = now.hour * 60 + now.minute
        if bar_minutes >= cutoff_minutes:
            return Skip("skipped_window")
    # never open fresh positions at/after the square-off decision bar
    if now.time() >= cfg.square_off:
        return Skip("skipped_window")

    if cfg.use_gap_filter and gap is not None and not roll_day:
        if abs(gap) > cfg.max_gap_pct:
            return Skip("skipped_gap")

    if cfg.use_width_filter and not (cfg.min_or_width_pct <= rng.width_pct <= cfg.max_or_width_pct):
        return Skip("skipped_width")

    return None


def evaluate_entry(
    *,
    close: float,
    bar_volume: float,
    baseline_volume: float,
    rng: OpeningRange,
    now: pd.Timestamp,
    session_bars: pd.DataFrame,
    day: date,
    gap: float | None,
    roll_day: bool,
    cfg: ORBConfig,
    long_need_recross: bool,
    short_need_recross: bool,
) -> EntryOutcome | None:
    """Return EntrySignal / Skip for the just-closed bar, or None when the bar
    closed inside the OR (no breakout to evaluate)."""
    side = breakout_side(close, rng)
    if side is None:
        return None

    # re-arm rule: a previously rejected side must re-cross inside the OR first
    if side == "long" and long_need_recross:
        return Skip("skipped_recross")
    if side == "short" and short_need_recross:
        return Skip("skipped_recross")

    gate = pre_filters(now=now, day=day, gap=gap, roll_day=roll_day, rng=rng, cfg=cfg)
    if gate is not None:
        return gate

    if cfg.use_vwap_align and not vwap_aligned(session_bars, close, is_long=(side == "long")):
        return Skip("skipped_vwap")

    if cfg.use_volume_filter and not volume_ok(bar_volume, baseline_volume, cfg):
        return Skip("skipped_volume")

    return EntrySignal(side=side)
