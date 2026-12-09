"""M32.22 — the provisional store: live 1-minute bars in `data/state/live.db`, apart from `algo.db`.

Own SQLite file (WAL) with its own append-only migrations (`live_schema`). Prices are decimal TEXT at 2 places (the
feed's float32 rounded to the paisa; never REAL). One transaction per minute (≤ ~520 rows).

Precedence when reading a minute: official (curated, from the EOD / catch-up sync) > `intraday_fetch` (a completed
minute from the intraday API, M32.23) > `ws` (built from the live feed). After the official 1-min fetch of a series
covering day D is done, that series' live bars of D are marked `superseded` and live-vs-official agreement is stored;
when the official fetch failed they stay, flagged `official_failed`, until a later catch-up succeeds. Ten trading
days are kept.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

from ..clock import IST, parse_utc, utc_iso
from .calendar import NSECalendar
from .layout import DataLayout

SOURCES = ("ws", "intraday_fetch")
RANK = {"official": 0, "intraday_fetch": 1, "ws": 2}
KEEP_TRADING_DAYS = 10
CLOSE_TOL = Decimal("0.05")  # one tick

MIGRATIONS: list[tuple[int, str]] = [
    (1, """
        CREATE TABLE IF NOT EXISTS live_bars (
            security_id TEXT NOT NULL,
            segment TEXT NOT NULL,
            day TEXT NOT NULL,
            minute TEXT NOT NULL,
            open TEXT NOT NULL,
            high TEXT NOT NULL,
            low TEXT NOT NULL,
            close TEXT NOT NULL,
            volume INTEGER NOT NULL DEFAULT 0,
            ticks INTEGER NOT NULL DEFAULT 0,
            gap_before INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL CHECK (source IN ('ws', 'intraday_fetch')),
            superseded INTEGER NOT NULL DEFAULT 0,
            official_failed INTEGER NOT NULL DEFAULT 0,
            written_at TEXT NOT NULL,
            PRIMARY KEY (security_id, minute, source)
        );
        CREATE INDEX IF NOT EXISTS ix_live_bars_day ON live_bars(day, security_id);
        CREATE TABLE IF NOT EXISTS live_agreement (
            day TEXT NOT NULL,
            security_id TEXT NOT NULL,
            live_bars INTEGER NOT NULL,
            official_bars INTEGER NOT NULL,
            both_bars INTEGER NOT NULL,
            close_within_tick INTEGER NOT NULL,
            live_volume INTEGER NOT NULL,
            official_volume INTEGER NOT NULL,
            computed_at TEXT NOT NULL,
            PRIMARY KEY (day, security_id)
        );
    """),
]


def _px(v: Any) -> str:
    return str(Decimal(str(round(float(v), 2))).quantize(Decimal("0.01")))


class LiveStore:
    def __init__(self, path: str | Path | DataLayout, *, calendar: NSECalendar | None = None) -> None:
        self.path = path.live_db() if isinstance(path, DataLayout) else Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.calendar = calendar or NSECalendar()
        self._local = threading.local()
        with self._conn() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE IF NOT EXISTS live_schema (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
            done = {r[0] for r in conn.execute("SELECT version FROM live_schema")}
            for v, sql in MIGRATIONS:
                if v not in done:
                    conn.executescript(f"BEGIN;\n{sql}\nINSERT INTO live_schema VALUES ({v}, '{utc_iso()}');\nCOMMIT;")  # nosec B608 - module-constant migrations, int version and our own UTC timestamp; executescript takes no params

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=30.0, isolation_level=None, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=30000")
            self._local.conn = conn
        yield conn

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    def version(self) -> int:
        with self._conn() as conn:
            return int(conn.execute("SELECT MAX(version) FROM live_schema").fetchone()[0] or 0)

    # ---- writes -----------------------------------------------------------------------------------------------------
    def write_bars(self, bars: Iterable[Any], source: str = "ws", now: datetime | None = None) -> int:
        """One transaction for a minute's bars (`live_bars.Bar` or dicts with the same fields)."""
        if source not in SOURCES:
            raise ValueError(f"source must be one of {SOURCES}")
        ts = utc_iso(now)
        rows = []
        for b in bars:
            d = b.as_dict() if hasattr(b, "as_dict") else dict(b)
            minute = d["minute"]
            rows.append((str(d["security_id"]), str(d["segment"]), minute.astimezone(IST).date().isoformat(), utc_iso(minute),
                         _px(d["open"]), _px(d["high"]), _px(d["low"]), _px(d["close"]), int(d.get("volume") or 0),
                         int(d.get("ticks") or 0), int(bool(d.get("gap_before"))), source, ts))
        if not rows:
            return 0
        with self._tx() as conn:
            conn.executemany(
                "INSERT INTO live_bars (security_id, segment, day, minute, open, high, low, close, volume, ticks, gap_before, "
                "source, written_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(security_id, minute, source) DO UPDATE SET open=excluded.open, high=excluded.high, "
                "low=excluded.low, close=excluded.close, volume=excluded.volume, ticks=excluded.ticks, "
                "gap_before=excluded.gap_before, written_at=excluded.written_at, superseded=0", rows)
        return len(rows)

    # ---- reads ------------------------------------------------------------------------------------------------------
    def read(self, security_id: str, start: datetime, end: datetime, *, include_superseded: bool = False) -> pd.DataFrame:
        """Live bars of one series in [start, end), the best source per minute (intraday_fetch over ws)."""
        sql = ("SELECT * FROM live_bars WHERE security_id = ? AND minute >= ? AND minute < ?"  # nosec B608 - literal fragments only; values are bound
               + ("" if include_superseded else " AND superseded = 0") + " ORDER BY minute")
        with self._conn() as conn:
            rows = [dict(r) for r in conn.execute(sql, (str(security_id), utc_iso(start), utc_iso(end)))]
        best: dict[str, dict[str, Any]] = {}
        for r in rows:
            cur = best.get(r["minute"])
            if cur is None or RANK[r["source"]] < RANK[cur["source"]]:
                best[r["minute"]] = r
        if not best:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "source", "gap_before",
                                         "official_failed"], index=pd.DatetimeIndex([], tz="UTC", name="timestamp"))
        frame = pd.DataFrame([{"timestamp": parse_utc(m), "open": float(r["open"]), "high": float(r["high"]),
                               "low": float(r["low"]), "close": float(r["close"]), "volume": int(r["volume"]),
                               "source": r["source"], "gap_before": bool(r["gap_before"]),
                               "official_failed": bool(r["official_failed"])} for m, r in sorted(best.items())])
        return frame.set_index(pd.DatetimeIndex(frame.pop("timestamp"), name="timestamp"))

    def merged(self, official: pd.DataFrame | None, security_id: str, start: datetime, end: datetime) -> pd.DataFrame:
        """Official 1-min bars (curated) where they exist, else the live bar of that minute; `provisional` marks live."""
        live = self.read(security_id, start, end)
        parts = []
        if official is not None and len(official):
            off = official.copy()
            off.index = pd.DatetimeIndex(pd.to_datetime(off.index, utc=True), name="timestamp")
            off = off[(off.index >= pd.Timestamp(start).tz_convert("UTC")) & (off.index < pd.Timestamp(end).tz_convert("UTC"))]
            off = off[["open", "high", "low", "close", "volume"]].assign(source="official", provisional=False,
                                                                         gap_before=False, official_failed=False)
            parts.append(off)
            live = live[~live.index.isin(off.index)]
        if len(live):
            parts.append(live.assign(provisional=True))
        if not parts:
            return live.assign(provisional=pd.Series(dtype=bool))
        out = pd.concat(parts).sort_index()
        return out[["open", "high", "low", "close", "volume", "source", "provisional", "gap_before", "official_failed"]]

    # ---- after the official fetch -----------------------------------------------------------------------------------
    def _days(self, start: str, end: str) -> list[str]:
        return [d.isoformat() for d in self.calendar.trading_days_between(date.fromisoformat(start), date.fromisoformat(end))]

    def official_done(self, security_id: str, days: list[str], official: pd.DataFrame | None,
                      now: datetime | None = None) -> dict[str, Any]:
        """Official bars of `days` are in: store agreement, then supersede that series' live bars of those days."""
        ts = utc_iso(now)
        report: dict[str, Any] = {}
        off = None
        if official is not None and len(official):
            off = official.copy()
            off.index = pd.DatetimeIndex(pd.to_datetime(off.index, utc=True))
        with self._tx() as conn:
            for day in days:
                live = conn.execute("SELECT minute, close, volume, source FROM live_bars WHERE security_id = ? AND day = ? "
                                    "AND superseded = 0", (str(security_id), day)).fetchall()
                if not live:
                    continue
                by_min: dict[str, sqlite3.Row] = {}
                for r in live:
                    if r["minute"] not in by_min or RANK[r["source"]] < RANK[by_min[r["minute"]]["source"]]:
                        by_min[r["minute"]] = r
                d0 = datetime.combine(date.fromisoformat(day), time(0), tzinfo=IST)
                o_day = off[(off.index >= d0) & (off.index < d0 + timedelta(days=1))] if off is not None else None
                o_map = {utc_iso(t.to_pydatetime()): row for t, row in o_day.iterrows()} if o_day is not None else {}
                both = [m for m in by_min if m in o_map]
                within = sum(1 for m in both if abs(Decimal(by_min[m]["close"]) - Decimal(_px(o_map[m]["close"]))) <= CLOSE_TOL)
                stats = {"live_bars": len(by_min), "official_bars": len(o_map), "both_bars": len(both),
                         "close_within_tick": within, "live_volume": sum(int(r["volume"]) for r in by_min.values()),
                         "official_volume": int(sum(int(o_map[m]["volume"]) for m in o_map)) if o_map else 0}
                conn.execute(
                    "INSERT INTO live_agreement (day, security_id, live_bars, official_bars, both_bars, close_within_tick, "
                    "live_volume, official_volume, computed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(day, security_id) DO UPDATE SET live_bars=excluded.live_bars, official_bars=excluded.official_bars, "
                    "both_bars=excluded.both_bars, close_within_tick=excluded.close_within_tick, "
                    "live_volume=excluded.live_volume, official_volume=excluded.official_volume, computed_at=excluded.computed_at",
                    (day, str(security_id), *stats.values(), ts))
                conn.execute("UPDATE live_bars SET superseded = 1, official_failed = 0 WHERE security_id = ? AND day = ?",
                             (str(security_id), day))
                report[day] = stats
        return report

    def official_failed(self, security_id: str, days: list[str]) -> int:
        marks = ",".join("?" for _ in days)
        if not days:
            return 0
        with self._tx() as conn:
            return conn.execute(f"UPDATE live_bars SET official_failed = 1 WHERE security_id = ? AND superseded = 0 "  # nosec B608 - placeholders only
                                f"AND day IN ({marks})", (str(security_id), *days)).rowcount

    def after_official(self, task: dict[str, Any], state: str, data_dir: str | Path) -> dict[str, Any] | None:
        """The sync worker's hook after a task ends: only 1-minute tasks touch live bars."""
        if task.get("tf") != "1m":
            return None
        days = self._days(task["window_start"], task["window_end"])
        if state == "done":
            from .store import BarStore

            return self.official_done(task["security_id"], days, BarStore(data_dir).load(task["symbol"], "1m"))
        if state == "failed":
            return {"flagged": self.official_failed(task["security_id"], days)}
        return None

    def agreement(self, day: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM live_agreement WHERE day = ? ORDER BY security_id", (day,))]

    def summary(self, days: int = KEEP_TRADING_DAYS) -> dict[str, Any]:
        """Per day of the newest `days`: provisional bars still in use (not superseded) and live-vs-official agreement."""
        with self._conn() as conn:
            prov = [dict(r) for r in conn.execute(
                "SELECT day, COUNT(DISTINCT security_id) AS series, COUNT(*) AS bars, SUM(official_failed) AS official_failed, "
                "SUM(gap_before) AS gaps FROM live_bars WHERE superseded = 0 GROUP BY day ORDER BY day DESC LIMIT ?", (days,))]
            agree = [dict(r) for r in conn.execute(
                "SELECT day, COUNT(*) AS series, SUM(both_bars) AS both_bars, SUM(close_within_tick) AS close_within_tick, "
                "SUM(live_bars) AS live_bars, SUM(official_bars) AS official_bars, SUM(live_volume) AS live_volume, "
                "SUM(official_volume) AS official_volume FROM live_agreement GROUP BY day ORDER BY day DESC LIMIT ?", (days,))]
        for a in agree:
            a["close_match_pct"] = round(100.0 * a["close_within_tick"] / a["both_bars"], 2) if a["both_bars"] else None
            a["volume_ratio"] = round(a["live_volume"] / a["official_volume"], 4) if a["official_volume"] else None
        return {"provisional_days": prov, "agreement": agree}

    def prune(self, today: date, keep: int = KEEP_TRADING_DAYS) -> int:
        """Drop live bars (and agreement rows) older than the last `keep` trading days."""
        d = today
        for _ in range(keep - 1):
            d = self.calendar.prev_trading_day(d)
        with self._tx() as conn:
            n = conn.execute("DELETE FROM live_bars WHERE day < ?", (d.isoformat(),)).rowcount
            conn.execute("DELETE FROM live_agreement WHERE day < ?", (d.isoformat(),))
        return n
