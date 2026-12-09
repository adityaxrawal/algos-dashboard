"""M32.23 — live capture: Dhan feed -> 1-minute builder -> live.db, for one session day.

Instruments are the data sync's targets (live universe members, indices, deployed symbols). Each (re)connect resets
the builder's volume baselines; every finished minute is written in one transaction; a timer finalises quiet minutes.

Gap fill (`data_sync.intraday_gap_fill`, off until probe V3 shows the intraday API serves today's minutes): started
mid-session, today's completed minutes from the open to now are fetched for every instrument; after a drop, the
dropped window. They are stored as `intraday_fetch` (preferred over `ws` for the same minute). Off -> the gap stays
visible until the official EOD bars replace the day.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from ..clock import IST, RealClock
from ..data.calendar import NSECalendar
from ..data.layout import DataLayout
from ..data.live_bars import Bar, LiveBarBuilder
from ..data.live_store import LiveStore
from ..db import Database

logger = logging.getLogger(__name__)

TICK_S = 2.0
MINUTE = timedelta(minutes=1)
_INSTRUMENT = {"NSE_EQ": "EQUITY", "IDX_I": "INDEX"}


def instruments_for(db: Database, data_dir: str | Path, config: dict[str, Any], today: date) -> list[tuple[str, str]]:
    from .data_sync import targets

    return sorted((t.segment, sid) for sid, t in targets(db, data_dir, config, today).items()
                  if t.segment in ("NSE_EQ", "IDX_I"))


class LiveCapture:
    def __init__(self, db: Database, data_dir: str | Path, config: dict[str, Any], *,
                 feed_factory: Callable[..., Any], day: date, instruments: list[tuple[str, str]],
                 client_factory: Callable[[], Any] | None = None, clock=None, calendar: NSECalendar | None = None,
                 on_event: Callable[[str, dict[str, Any]], None] = lambda k, d: None) -> None:
        self.db, self.data_dir, self.config = db, Path(data_dir), config
        self.clock = clock or RealClock()
        self.calendar = calendar or NSECalendar()
        self.day = day
        self.instruments = list(instruments)
        self.client_factory = client_factory
        self.on_event_cb = on_event
        self.store = LiveStore(DataLayout(data_dir), calendar=self.calendar)
        self._lock = threading.Lock()
        self._pending: list[Bar] = []
        self.builder = LiveBarBuilder(self._pending.append, day=day, calendar=self.calendar,
                                      ltt_epoch=str(config.get("ltt_epoch") or "ist_as_utc"))
        self.connected_once = False
        self.last_bar_minute: datetime | None = None
        self.down_since: datetime | None = None
        self.fills: list[dict[str, Any]] = []
        self.feed = feed_factory(self.instruments, self._on_packet, self._on_event)
        self._stop = threading.Event()
        self._timer: threading.Thread | None = None
        self._fill_threads: list[threading.Thread] = []

    # ---- lifecycle --------------------------------------------------------------------------------------------------
    def start(self) -> None:
        self.feed.start()
        self._timer = threading.Thread(target=self._tick_loop, daemon=True, name="live-capture-timer")
        self._timer.start()

    def stop(self) -> None:
        self._stop.set()
        self.feed.stop()
        if self._timer is not None:
            self._timer.join(5)
        for t in self._fill_threads:
            t.join(5)
        self.tick()

    def _tick_loop(self) -> None:
        while not self._stop.wait(TICK_S):
            try:
                self.tick()
            except Exception:  # the timer outlives one bad write; the next tick retries
                logger.exception("live capture: tick failed")

    # ---- feed callbacks (the feed thread) ----------------------------------------------------------------------------
    def _on_packet(self, p: dict[str, Any], _rx: float) -> None:
        with self._lock:
            self.builder.on_packet(p)
            self._flush_locked()

    def _on_event(self, kind: str, detail: dict[str, Any]) -> None:
        now = self.clock.now_utc().astimezone(IST)
        if kind == "connected":
            with self._lock:
                self.builder.on_connect()
            if not self.connected_once:
                self.connected_once = True
                start = self._session_open()
                if start is not None and now > start:
                    self._gap_fill(start, now, "start")
            elif self.down_since is not None:
                self._gap_fill(self.down_since, now, "reconnect")
            self.down_since = None
        elif kind in ("backoff", "cooldown", "waiting_token", "connecting") and self.connected_once and self.down_since is None:
            self.down_since = (self.last_bar_minute + MINUTE) if self.last_bar_minute is not None else now
        self.on_event_cb(kind, detail)

    # ---- bars -------------------------------------------------------------------------------------------------------
    def tick(self, now: datetime | None = None) -> None:
        """Finalise minutes by the clock (a quiet feed at the close still flushes its last bars)."""
        with self._lock:
            self.builder.advance(now or self.clock.now_utc())
            self._flush_locked()

    def _flush_locked(self) -> None:
        if not self._pending:
            return
        bars, self._pending[:] = list(self._pending), []
        by_minute: dict[datetime, list[Bar]] = {}
        for b in bars:
            by_minute.setdefault(b.minute, []).append(b)
        for minute in sorted(by_minute):
            self.store.write_bars(by_minute[minute], source="ws", now=self.clock.now_utc())
            self.last_bar_minute = minute if self.last_bar_minute is None else max(self.last_bar_minute, minute)
        self.on_event_cb("bars", {"minute": self.last_bar_minute.isoformat() if self.last_bar_minute else None,
                                  "count": len(bars)})

    def live_flushed(self, day: date) -> bool:
        """M32.15's hook: has every minute of `day` been written?"""
        if day != self.day:
            return True
        with self._lock:
            return self.builder.session_flushed(day)

    # ---- gap fill (M32.23) ------------------------------------------------------------------------------------------
    def _session_open(self) -> datetime | None:
        w = self.calendar.session_window(self.day)
        return None if w is None else datetime.combine(self.day, w[0], tzinfo=IST)

    def _gap_fill(self, start: datetime, end: datetime, why: str) -> None:
        if not self.config.get("intraday_gap_fill") or self.client_factory is None:
            self.fills.append({"why": why, "from": start, "to": end, "skipped": "intraday_gap_fill is off"})
            return
        t = threading.Thread(target=self._fill, args=(start, end, why), daemon=True, name=f"live-gap-fill-{why}")
        self._fill_threads.append(t)
        t.start()

    def _fill(self, start: datetime, end: datetime, why: str) -> None:
        """Completed minutes in [start, end) from the intraday API, per instrument, in the sync budget lane."""
        import pandas as pd

        from ..data import dhan_budget

        end_minute = end.replace(second=0, microsecond=0)
        rep = {"why": why, "from": start, "to": end_minute, "instruments": 0, "bars": 0, "errors": 0}
        if end_minute <= start:
            self.fills.append(rep)
            return
        client = self.client_factory()
        for seg, sid in self.instruments:
            if self._stop.is_set():
                break
            try:
                with dhan_budget.lane("sync"):
                    frame = client.intraday_minute(sid, seg, _INSTRUMENT.get(seg, "EQUITY"),
                                                   start.strftime("%Y-%m-%d %H:%M:%S"), end_minute.strftime("%Y-%m-%d %H:%M:%S"),
                                                   interval=1)
            except (RuntimeError, OSError, ValueError) as exc:  # Dhan errors, budget, network: that gap stays visible
                rep["errors"] += 1
                logger.warning("live gap fill %s %s: %s", seg, sid, exc)
                continue
            if frame is None or not len(frame):
                continue
            idx = pd.DatetimeIndex(frame.index)
            idx = idx.tz_localize(IST) if idx.tz is None else idx.tz_convert(IST)
            bars = [{"security_id": sid, "segment": seg, "minute": ts.to_pydatetime(), "open": r["open"], "high": r["high"],
                     "low": r["low"], "close": r["close"], "volume": int(r.get("volume") or 0), "ticks": 0}
                    for ts, (_, r) in zip(idx, frame.iterrows(), strict=True) if start <= ts.to_pydatetime() < end_minute]
            rep["bars"] += self.store.write_bars(bars, source="intraday_fetch", now=self.clock.now_utc())
            rep["instruments"] += 1
        self.fills.append(rep)


# ---- M32.24: the daily supervisor ---------------------------------------------------------------------------------

REFRESH_AT = (8, 45)                   # IST: refresh the universe and start capturing (pre-open starts 09:00)
STOP_AFTER_CLOSE = timedelta(minutes=5)


_ACTIVE: dict[str, Any] = {"supervisor": None}


def active_status() -> dict[str, Any]:
    """The server's live capture as the API reports it (nothing when this process runs none)."""
    sup = _ACTIVE["supervisor"]
    return sup.status() if sup is not None else {"running": False}


class CaptureSupervisor:
    """Runs live capture on trading days while `data_sync.live_capture` is on: at 08:45 IST it refreshes the instrument
    master (applying symbol renames), takes today's point-in-time members + indices + deployed symbols, queues backfills
    for new members and starts (or re-subscribes) the feed; five minutes after the close it finalises, stops and prunes
    live.db. `tick()` is called every ~30 s by a server thread; it is idempotent."""

    def __init__(self, db: Database, data_dir: str | Path, *, feed_factory, client_factory=None, clock=None,
                 calendar: NSECalendar | None = None, refresh_master: Callable[[], None] = lambda: None,
                 on_event: Callable[[str, dict[str, Any]], None] = lambda k, d: None) -> None:
        self.db, self.data_dir = db, Path(data_dir)
        self.feed_factory, self.client_factory = feed_factory, client_factory
        self.clock = clock or RealClock()
        self.calendar = calendar or NSECalendar()
        self.refresh_master = refresh_master
        self.on_event = on_event
        self.capture: LiveCapture | None = None
        self.last_refresh: dict[str, Any] = {}

    def tick(self) -> str:
        from . import data_sync_config

        cfg = data_sync_config.get(self.db)
        now = self.clock.now_utc().astimezone(IST)
        today = now.date()
        if not cfg["live_capture"]:
            self._stop()
            return "off"
        w = self.calendar.session_window(today)
        if w is None:
            self._stop()
            return "closed"
        close = datetime.combine(today, w[1], tzinfo=IST)
        if now < datetime.combine(today, time(*REFRESH_AT), tzinfo=IST):
            return "waiting"
        if now >= close + STOP_AFTER_CLOSE:
            self._stop(final=close + STOP_AFTER_CLOSE)
            return "after_close"
        from .data_sync import get_state

        if get_state(self.db).get("last_universe_refresh") != today.isoformat():
            self.daily_refresh(today, cfg)
        if self.capture is None or self.capture.day != today:
            self._stop()
            self.capture = LiveCapture(self.db, self.data_dir, cfg, feed_factory=self.feed_factory, day=today,
                                       instruments=instruments_for(self.db, self.data_dir, cfg, today),
                                       client_factory=self.client_factory, clock=self.clock, calendar=self.calendar,
                                       on_event=self.on_event)
            self.capture.start()
        return "running"

    def daily_refresh(self, today: date, cfg: dict[str, Any]) -> dict[str, Any]:
        from ..data import renames
        from ..data.catalog import security_map
        from .data_sync import enqueue, plan_from_db, set_state

        before = security_map(self.data_dir)
        try:
            self.refresh_master()
        except (RuntimeError, OSError, ValueError) as exc:  # the cached master still works; renames wait for a good one
            logger.warning("live capture: instrument master refresh failed: %s", exc)
        moved = [renames.apply(self.data_dir, self.db, sid, old, new, on=today.isoformat())
                 for sid, old, new in renames.detect(before, security_map(self.data_dir))]
        instruments = instruments_for(self.db, self.data_dir, cfg, today)
        diff = {"subscribe": 0, "unsubscribe": 0}
        if self.capture is not None and self.capture.day == today:
            diff = self.capture.feed.set_instruments(instruments)
            self.capture.instruments = instruments
        backfills = [t for t in plan_from_db(self.db, self.data_dir, self.clock.now_utc(), cfg, self.calendar)
                     if t.kind == "backfill"]
        queued = enqueue(self.db, backfills, self.clock.now_utc())
        set_state(self.db, {"last_universe_refresh": today.isoformat()})
        self.last_refresh = {"day": today.isoformat(), "instruments": len(instruments), "renames": moved,
                             "backfills_queued": queued, **diff}
        self.on_event("universe_refreshed", self.last_refresh)
        return self.last_refresh

    def _stop(self, final: datetime | None = None) -> None:
        cap, self.capture = self.capture, None
        if cap is None:
            return
        if final is not None:
            cap.tick(final)
        cap.stop()
        try:
            cap.store.prune(cap.day)
        except Exception:  # retention is housekeeping; tomorrow's prune catches up
            logger.warning("live capture: prune failed", exc_info=True)

    def live_flushed(self, day: date) -> bool:
        return True if self.capture is None else self.capture.live_flushed(day)

    def status(self) -> dict[str, Any]:
        cap = self.capture
        if cap is None:
            return {"running": False, "last_refresh": self.last_refresh or None}
        return {"running": True, "day": cap.day.isoformat(), "feed": getattr(cap.feed, "state", None),
                "connected": getattr(cap.feed, "state", None) == "connected", "instruments": len(cap.instruments),
                "seen": cap.builder.seen(),
                "last_bar": cap.last_bar_minute.isoformat() if cap.last_bar_minute else None,
                "late_ticks": cap.builder.stats.get("late", 0), "last_refresh": self.last_refresh or None}

    def run_forever(self, stop: threading.Event, every_s: float = 30.0) -> None:
        while not stop.is_set():
            try:
                self.tick()
            except Exception:  # the supervisor must outlive one bad tick
                logger.exception("live capture: supervisor tick failed")
            stop.wait(every_s)
        self._stop()


def server_supervisor(db: Database, data_dir: str | Path) -> CaptureSupervisor:
    """The supervisor as the server runs it: the real Dhan feed (URL and token read from settings at every connect,
    so a renewed token is used), events on the telemetry bus (805 / token problems as alerts)."""
    from ..data.dhan_feed import DhanFeed
    from ..data.dhan_probe import FEED_URL
    from ..data.ws_feed import TELEMETRY_BUS
    from .broker import credentials_generation
    from .data_sync import dhan_client_factory
    from .instruments import sync_instrument_master

    def url() -> str:
        from ..config import Settings

        st = Settings.load()
        return FEED_URL.format(token=st.dhan_access_token, client_id=st.dhan_client_id)

    def emit(kind: str, detail: dict[str, Any]) -> None:
        level = "error" if kind in ("cooldown", "waiting_token") else "info"
        TELEMETRY_BUS.emit("live_feed", {"state": kind, **detail}, worker="live", level=level)
        if kind in ("cooldown", "waiting_token"):
            TELEMETRY_BUS.emit("alert", {"code": f"LIVE_FEED_{kind.upper()}", "message": f"live feed {kind}: "
                                         f"{detail.get('reason')}"}, worker="live", level="error")

    def feed_factory(items, on_packet, on_event):
        def both(kind: str, detail: dict[str, Any]) -> None:
            on_event(kind, detail)
            emit(kind, detail)

        return DhanFeed(url, items, on_packet=on_packet, on_event=both, credentials_generation=credentials_generation)

    sup = CaptureSupervisor(db, data_dir, feed_factory=feed_factory, client_factory=dhan_client_factory,
                             refresh_master=lambda: sync_instrument_master(lambda *a, **k: None,
                                                                           {"segments": ["NSE_EQ"], "refresh": True}),
                            on_event=lambda k, d: TELEMETRY_BUS.emit("live_capture", {"event": k, **d, "status": active_status()},
                                                                     worker="live"))
    _ACTIVE["supervisor"] = sup
    return sup
