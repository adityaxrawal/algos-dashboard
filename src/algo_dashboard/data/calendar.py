"""Official NSE trading calendar, special sessions (Muhurat), and half-day support."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, time, timedelta
from pathlib import Path

# Official 2024-2026 NSE Trading Holidays (NSE Circulars)
NSE_HOLIDAYS_2024: dict[date, str] = {
    date(2024, 1, 26): "Republic Day",
    date(2024, 3, 8): "Mahashivratri",
    date(2024, 3, 25): "Holi",
    date(2024, 3, 29): "Good Friday",
    date(2024, 4, 11): "Id-Ul-Fitr",
    date(2024, 4, 17): "Shri Ram Navami",
    date(2024, 5, 1): "Maharashtra Day",
    date(2024, 6, 17): "Bakri Id",
    date(2024, 7, 17): "Moharram",
    date(2024, 8, 15): "Independence Day",
    date(2024, 10, 2): "Mahatma Gandhi Jayanti",
    date(2024, 11, 15): "Gurunanak Jayanti",
    date(2024, 12, 25): "Christmas",
}

NSE_HOLIDAYS_2025: dict[date, str] = {
    date(2025, 2, 26): "Mahashivratri",
    date(2025, 3, 14): "Holi",
    date(2025, 3, 31): "Id-Ul-Fitr",
    date(2025, 4, 10): "Shri Mahavir Jayanti",
    date(2025, 4, 14): "Dr. Baba Saheb Ambedkar Jayanti",
    date(2025, 4, 18): "Good Friday",
    date(2025, 5, 1): "Maharashtra Day",
    date(2025, 8, 15): "Independence Day",
    date(2025, 8, 27): "Ganesh Chaturthi",
    date(2025, 10, 2): "Mahatma Gandhi Jayanti / Dussehra",
    date(2025, 10, 22): "Diwali-Balipratipada",
    date(2025, 11, 5): "Prakash Gurpurb Sri Guru Nanak Dev",
    date(2025, 12, 25): "Christmas",
}

NSE_HOLIDAYS_2026: dict[date, str] = {
    date(2026, 1, 26): "Republic Day",
    date(2026, 3, 3): "Holi",
    date(2026, 3, 26): "Shri Ram Navami",
    date(2026, 3, 31): "Shri Mahavir Jayanti",
    date(2026, 4, 3): "Good Friday",
    date(2026, 4, 14): "Dr. Baba Saheb Ambedkar Jayanti",
    date(2026, 5, 1): "Maharashtra Day",
    date(2026, 5, 28): "Bakri Id",
    date(2026, 6, 26): "Muharram",
    date(2026, 9, 14): "Ganesh Chaturthi",
    date(2026, 10, 2): "Mahatma Gandhi Jayanti",
    date(2026, 10, 20): "Dussehra",
    date(2026, 11, 10): "Diwali-Balipratipada",
    date(2026, 11, 24): "Prakash Gurpurb Sri Guru Nanak Dev",
    date(2026, 12, 25): "Christmas",
}

# Special sessions (DR sessions, Budget weekend sessions, Muhurat Trading)
DEFAULT_SPECIAL_SESSIONS: dict[date, tuple[time, time, str]] = {
    date(2024, 1, 20): (time(9, 15), time(15, 30), "Special Live Session"),
    date(2024, 3, 2): (time(9, 15), time(12, 30), "DR Special Live Session"),
    date(2024, 5, 18): (time(9, 15), time(12, 30), "DR Special Live Session"),
    date(2024, 11, 1): (time(18, 0), time(19, 0), "Muhurat Trading 2024"),
    date(2025, 2, 1): (time(9, 15), time(15, 30), "Union Budget Special Session"),
    date(2025, 10, 21): (time(13, 45), time(14, 45), "Muhurat Trading 2025"),
    date(2026, 2, 1): (time(9, 15), time(15, 30), "Union Budget Special Session"),
    date(2026, 11, 8): (time(14, 20), time(15, 30), "Muhurat Trading 2026"),
}


@dataclass(frozen=True)
class SessionInfo:
    session_date: date
    is_trading_day: bool
    open_time: time | None
    close_time: time | None
    reason: str = ""
    is_special: bool = False


class NSECalendar:
    """Authoritative NSE holiday & special-session calendar (never guessed)."""

    def __init__(
        self,
        holidays: dict[date, str] | None = None,
        special_sessions: dict[date, tuple[time, time, str]] | None = None,
    ) -> None:
        self.holidays: dict[date, str] = {
            **NSE_HOLIDAYS_2024,
            **NSE_HOLIDAYS_2025,
            **NSE_HOLIDAYS_2026,
        }
        if holidays:
            self.holidays.update(holidays)
        self.special_sessions: dict[date, tuple[time, time, str]] = dict(DEFAULT_SPECIAL_SESSIONS)
        if special_sessions:
            self.special_sessions.update(special_sessions)

    @classmethod
    def from_json(cls, path: str | Path) -> NSECalendar:
        p = Path(path)
        if not p.exists():
            return cls()
        raw = json.loads(p.read_text())
        holidays = {date.fromisoformat(k): str(v) for k, v in (raw.get("holidays") or {}).items()}
        special = {}
        for k, v in (raw.get("special_sessions") or {}).items():
            o_str, c_str = v["open"], v["close"]
            special[date.fromisoformat(k)] = (time.fromisoformat(o_str), time.fromisoformat(c_str), str(v.get("label", "Special")))
        return cls(holidays=holidays, special_sessions=special)

    def session_info(self, d: date) -> SessionInfo:
        if d in self.special_sessions:
            op, cl, label = self.special_sessions[d]
            return SessionInfo(d, True, op, cl, reason=label, is_special=True)
        if d in self.holidays:
            return SessionInfo(d, False, None, None, reason=self.holidays[d])
        if d.weekday() >= 5:
            return SessionInfo(d, False, None, None, reason="Weekend")
        return SessionInfo(d, True, time(9, 15), time(15, 30), reason="Regular")

    def is_trading_day(self, d: date) -> bool:
        return self.session_info(d).is_trading_day

    def session_window(self, d: date) -> tuple[time, time] | None:
        info = self.session_info(d)
        if not info.is_trading_day or info.open_time is None or info.close_time is None:
            return None
        return info.open_time, info.close_time

    def next_trading_day(self, d: date) -> date:
        cur = d + timedelta(days=1)
        while not self.is_trading_day(cur):
            cur += timedelta(days=1)
        return cur

    def prev_trading_day(self, d: date) -> date:
        cur = d - timedelta(days=1)
        while not self.is_trading_day(cur):
            cur -= timedelta(days=1)
        return cur

    def trading_days_between(self, start: date, end: date) -> list[date]:
        if end < start:
            return []
        days: list[date] = []
        cur = start
        while cur <= end:
            if self.is_trading_day(cur):
                days.append(cur)
            cur += timedelta(days=1)
        return days

    def trading_days_count(self, start: date, end: date) -> int:
        return len(self.trading_days_between(start, end))
