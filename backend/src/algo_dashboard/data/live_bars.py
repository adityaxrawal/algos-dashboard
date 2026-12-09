"""M32.21 — 1-minute bars from live feed packets.

- Bucketed by the exchange's last-trade time (`LTT`), never by receive time. `ltt_epoch` says how to read it (probe V2;
  `ist_as_utc` = IST wall-clock time written as if it were UTC, the default until the probe says otherwise).
- Only trades inside the session window count (`NSECalendar.session_window`, special sessions included; a
  `market_closed(day)` call covers an unscheduled closure) of the one `day` being captured: pre-open / post-close
  trades, subscription snapshots whose LTT is before the session (yesterday's last trade too) and zero-filled
  reference packets (LTT 0 or price 0) are ignored.
- A packet is a trade when its LTT or its cumulative day volume moved; a quote that only re-states the last trade adds
  nothing. Index packets have no volume: every move of the index value is a tick.
- Volume = Δ cumulative day volume. After every (re)connect the first packet of each instrument sets the baseline
  (its own price still counts, with no volume); when that packet is already inside the session, trades were missed,
  so its bar is flagged `gap_before` (volume unreliable). A drop in cumulative volume means it restarted from 0.
- No bar for a minute without trades (as in the official data). Minute *m* is final once the exchange time (the
  newest LTT seen on any instrument, or `advance(now)` from a timer) reaches m + 60 s + 3 s; a tick for a final minute
  is counted in `stats["late"]`, never applied.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ..clock import IST
from .calendar import NSECalendar

FINAL_AFTER = timedelta(seconds=63)
MINUTE = timedelta(minutes=1)


def ltt_to_ist(ltt: int, epoch: str = "ist_as_utc") -> datetime:
    """The exchange time of a packet as an aware IST datetime."""
    if epoch == "ist_as_utc":
        return datetime.fromtimestamp(int(ltt), tz=timezone.utc).replace(tzinfo=IST)
    if epoch == "utc":
        return datetime.fromtimestamp(int(ltt), tz=timezone.utc).astimezone(IST)
    raise ValueError(f"unknown ltt_epoch {epoch!r}")


@dataclass
class Bar:
    security_id: str
    segment: str
    minute: datetime  # aware IST, the bar's start
    open: float
    high: float
    low: float
    close: float
    volume: int = 0
    ticks: int = 0
    gap_before: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"security_id": self.security_id, "segment": self.segment, "minute": self.minute, "open": self.open,
                "high": self.high, "low": self.low, "close": self.close, "volume": self.volume, "ticks": self.ticks,
                "gap_before": self.gap_before}


@dataclass
class _Inst:
    baseline_epoch: int = -1
    cum_volume: int = 0
    last_ltt: int = 0
    last_price: float = 0.0
    gap_pending: bool = False
    open: dict[datetime, Bar] = field(default_factory=dict)


class LiveBarBuilder:
    def __init__(self, on_bar: Callable[[Bar], None], *, day: date, calendar: NSECalendar | None = None,
                 ltt_epoch: str = "ist_as_utc") -> None:
        self.on_bar = on_bar
        self.day = day  # the session being captured: a packet from any other day (a snapshot of yesterday) is ignored
        self.calendar = calendar or NSECalendar()
        self.ltt_epoch = ltt_epoch
        self.epoch = 0
        self.exchange_now: datetime | None = None
        self.final_through: datetime | None = None  # every minute before this is final
        self.stats = {"late": 0, "outside_session": 0, "zero": 0, "no_trade": 0, "bars": 0}
        self._inst: dict[tuple[str, str], _Inst] = {}
        self._closed: set[date] = set()
        self._windows: dict[date, tuple[datetime, datetime] | None] = {}

    # ---- inputs -----------------------------------------------------------------------------------------------------
    def seen(self) -> int:
        """Instruments that sent at least one packet this session."""
        return len(self._inst)

    def on_connect(self) -> None:
        """A new connection: every instrument takes a new volume baseline from its first packet."""
        self.epoch += 1

    def market_closed(self, day: date) -> None:
        self._closed.add(day)
        self._windows.pop(day, None)

    def _window(self, day: date) -> tuple[datetime, datetime] | None:
        if day not in self._windows:
            w = None if day in self._closed else self.calendar.session_window(day)
            self._windows[day] = None if w is None else (datetime.combine(day, w[0], tzinfo=IST),
                                                         datetime.combine(day, w[1], tzinfo=IST))
        return self._windows[day]

    def on_packet(self, p: dict[str, Any]) -> None:
        kind = p.get("type")
        if kind not in ("quote", "index", "ticker", "full"):
            return
        ltt, price = int(p.get("ltt") or 0), float(p.get("ltp") or 0.0)
        if ltt <= 0 or price <= 0:
            self.stats["zero"] += 1
            return
        key = (str(p.get("segment")), str(p.get("security_id")))
        st = self._inst.setdefault(key, _Inst())
        t = ltt_to_ist(ltt, self.ltt_epoch)
        w = self._window(self.day) if t.date() == self.day else None
        in_session = w is not None and w[0] <= t < w[1]
        has_volume = kind in ("quote", "full")
        cum = int(p.get("volume") or 0) if has_volume else 0

        if st.baseline_epoch != self.epoch:  # first packet on this connection: baseline only
            st.baseline_epoch, st.cum_volume, st.last_ltt, st.last_price = self.epoch, cum, ltt, price
            st.gap_pending = in_session  # joined mid-session: trades before this packet were missed
            if not in_session:
                self.stats["outside_session"] += 1
                return
            self._apply(key, st, t, price, 0)  # its trade is real; the volume before it is unknown
            return

        traded = (ltt != st.last_ltt) or (has_volume and cum != st.cum_volume) or (not has_volume and price != st.last_price)
        delta = 0
        if has_volume:
            # cumulative day volume; a drop means it restarted (e.g. yesterday's total on a pre-open snapshot), so the
            # new value is the volume since the restart
            delta = cum if cum < st.cum_volume else cum - st.cum_volume
            st.cum_volume = cum
        st.last_ltt, st.last_price = ltt, price
        if not in_session:
            self.stats["outside_session"] += 1
            return
        if not traded:
            self.stats["no_trade"] += 1
            return
        self._apply(key, st, t, price, delta)

    def _apply(self, key: tuple[str, str], st: _Inst, t: datetime, price: float, volume: int) -> None:
        minute = t.replace(second=0, microsecond=0)
        if self.final_through is not None and minute < self.final_through:
            self.stats["late"] += 1
            self._advance(t)
            return
        bar = st.open.get(minute)
        if bar is None:
            bar = st.open[minute] = Bar(key[1], key[0], minute, price, price, price, price)
        else:
            bar.high, bar.low, bar.close = max(bar.high, price), min(bar.low, price), price
        if st.gap_pending:  # the minute that resumes after a gap: its volume is unreliable
            bar.gap_before, st.gap_pending = True, False
        bar.volume += volume
        bar.ticks += 1
        self._advance(t)

    # ---- finalisation -----------------------------------------------------------------------------------------------
    def advance(self, now: datetime) -> list[Bar]:
        """Move exchange time to `now` (aware) from a timer, e.g. when the feed is quiet at the close."""
        return self._advance(now.astimezone(IST))

    def _advance(self, t: datetime) -> list[Bar]:
        if self.exchange_now is not None and t <= self.exchange_now:
            return []
        self.exchange_now = t
        cutoff = (t - FINAL_AFTER).replace(second=0, microsecond=0) + MINUTE  # minute m is final once m + 63 s <= t
        if self.final_through is not None and cutoff <= self.final_through:
            return []
        self.final_through = cutoff
        done: list[Bar] = []
        for st in self._inst.values():
            for m in [m for m in st.open if m < cutoff]:
                done.append(st.open.pop(m))
        done.sort(key=lambda b: (b.minute, b.segment, b.security_id))
        for b in done:
            self.stats["bars"] += 1
            self.on_bar(b)
        return done

    def flushed_through(self) -> datetime | None:
        """Every minute before this has been emitted (M32.15's `live_flushed`)."""
        return self.final_through

    def session_flushed(self, day: date) -> bool:
        w = self._window(day)
        return w is None or (self.final_through is not None and self.final_through >= w[1])

