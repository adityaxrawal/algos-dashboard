"""Trade lifecycle state — per symbol: session marks + one open round turn.

Pure state machine with explicit transitions; JSON-serializable snapshots for
crash recovery. The engine's position is the source of truth for quantity;
this state carries ORB semantics (OR levels, arm flags, R anchors, trailing
stop) and is re-anchored to the actual fill price the moment it is known.

Lifecycle: flat -> (breakout + filters pass) armed -> (fill) open -> managing
(stop/breakeven/trail ratchets) -> exited (stop | breakeven stop | trail stop |
time exit | missed-eod square-off).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from . import exits as exits_mod
from .config import ORBConfig
from .opening_range import OpeningRange


@dataclass
class TradeState:
    # --- session marks ------------------------------------------------------
    day: date | None = None
    gap: float | None = None
    roll_day: bool = False
    or_high: float | None = None
    or_low: float | None = None

    # --- daily discipline ---------------------------------------------------
    long_done: bool = False
    short_done: bool = False
    long_need_recross: bool = False
    short_need_recross: bool = False

    # --- open trade ---------------------------------------------------------
    side: str | None = None            # "long" | "short"
    armed: bool = False                # entry order emitted, not yet settled
    entry_ref: float | None = None     # fill price (re-anchored on first manage bar)
    init_risk: float | None = None     # |fill - initial stop| in instrument units
    stop: float | None = None
    best: float | None = None
    be_engaged: bool = False
    or_width: float | None = None
    trail_distance: float | None = None  # absolute trail distance (B3 ATR mode); None = OR-based
    scaled_out: bool = False             # B5: partial reduce already emitted

    # --- attribution --------------------------------------------------------
    meta: dict[str, Any] = field(default_factory=dict)

    # ---- session transitions ------------------------------------------------

    def roll_session(self, day: date, gap: float | None, roll_day: bool) -> None:
        """Fresh session: reset OR marks + discipline + open-trade state."""
        self.day = day
        self.gap = gap
        self.roll_day = roll_day
        self.or_high = None
        self.or_low = None
        self.long_done = False
        self.short_done = False
        self.long_need_recross = False
        self.short_need_recross = False
        self.side = None
        self.armed = False
        self.entry_ref = None
        self.init_risk = None
        self.stop = None
        self.best = None
        self.be_engaged = False
        self.or_width = None
        self.trail_distance = None
        self.scaled_out = False
        self.meta = {}

    @property
    def rng(self) -> OpeningRange | None:
        if self.or_high is None or self.or_low is None:
            return None
        return OpeningRange(high=self.or_high, low=self.or_low)

    def mark_range(self, rng: OpeningRange | None) -> None:
        if rng is not None:
            self.or_high = rng.high
            self.or_low = rng.low

    def note_recross(self, close: float, rng: OpeningRange) -> None:
        """A close back inside the OR clears the re-arm locks."""
        if close <= rng.high:
            self.long_need_recross = False
        if close >= rng.low:
            self.short_need_recross = False

    # ---- trade transitions --------------------------------------------------

    def arm(self, side: str, *, stop: float, or_width: float, mark_done: bool = True,
            trail_distance: float | None = None) -> None:
        self.side = side
        self.armed = True
        self.stop = stop
        self.or_width = or_width
        self.trail_distance = trail_distance
        self.scaled_out = False
        self.best = None
        self.be_engaged = False
        self.entry_ref = None
        self.init_risk = None
        self.meta = {}
        if mark_done:
            if side == "long":
                self.long_done = True
            else:
                self.short_done = True

    def mark_filled(self) -> None:
        """Mark the day's directional attempt once a fill is observed (stop mode
        defers the daily-limit marking from placement to fill)."""
        if self.side == "long":
            self.long_done = True
        elif self.side == "short":
            self.short_done = True

    def disarm(self) -> None:
        """Drop an unsettled arm WITHOUT the re-cross lock (resting stop orders
        legitimately expire and re-place within the entry window)."""
        self.side = None
        self.armed = False
        self.stop = None
        self.trail_distance = None
        self.scaled_out = False
        self.meta = {}

    def on_entry_rejected(self) -> None:
        """A risk-rejected armed entry frees the direction for a LATER valid
        setup, but requires a full OR re-cross first (bounded re-attempts)."""
        if self.side == "long":
            self.long_done = False
            self.long_need_recross = True
        elif self.side == "short":
            self.short_done = False
            self.short_need_recross = True
        self.side = None
        self.armed = False
        self.stop = None
        self.trail_distance = None
        self.scaled_out = False
        self.meta = {}

    def anchor(self, fill_price: float) -> None:
        """Re-anchor R math to the actual fill price (fill-based risk)."""
        if self.side is None or self.stop is None:
            return
        self.entry_ref = float(fill_price)
        self.init_risk = abs(float(fill_price) - float(self.stop))
        self.best = float(fill_price)

    def update_management(self, bar_high: float, bar_low: float, cfg: ORBConfig) -> None:
        if self.side is None or self.entry_ref is None or self.init_risk is None or self.stop is None:
            return
        self.stop, self.best, self.be_engaged = exits_mod.update_management(
            side=self.side,
            bar_high=bar_high,
            bar_low=bar_low,
            entry_ref=self.entry_ref,
            init_risk=self.init_risk,
            stop=float(self.stop),
            best=float(self.best if self.best is not None else self.entry_ref),
            be_engaged=self.be_engaged,
            or_width=float(self.or_width or 0.0),
            cfg_trigger_r=cfg.breakeven_trigger_r,
            cfg_trail_mult=cfg.trail_distance_mult,
            trail_distance=self.trail_distance,
        )

    def evaluate_exit(self, bar_high: float, bar_low: float, bar_time, cfg: ORBConfig):
        if self.side is None or self.stop is None or self.entry_ref is None:
            return None
        return exits_mod.evaluate_exit(
            side=self.side,
            bar_high=bar_high,
            bar_low=bar_low,
            stop=float(self.stop),
            be_engaged=self.be_engaged,
            entry_ref=float(self.entry_ref),
            bar_time=bar_time,
            square_off_time=cfg.square_off,
            derisk_time=cfg.derisk_time,
        )

    def close(self) -> None:
        self.side = None
        self.armed = False
        self.entry_ref = None
        self.init_risk = None
        self.stop = None
        self.best = None
        self.be_engaged = False
        self.trail_distance = None
        self.scaled_out = False

    # ---- persistence --------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in self.__dict__.items():
            out[k] = v.isoformat() if isinstance(v, date) else v
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TradeState":
        state = cls()
        for k, v in (data or {}).items():
            if not hasattr(state, k):
                continue
            if k == "day" and isinstance(v, str):
                v = date.fromisoformat(v)
            setattr(state, k, v)
        return state
