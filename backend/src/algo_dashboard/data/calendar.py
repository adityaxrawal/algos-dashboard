"""NSE trading calendar: 2024-2026 holidays from NSE circulars, 2011-2023 derived from the NSE archive; special sessions."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

# Official 2024-2026 NSE Trading Holidays (NSE Circulars)
NSE_HOLIDAYS_2024: dict[date, str] = {
    date(2024, 1, 22): "Special holiday (Ram Mandir consecration; derived from NSE archive 2026-12-03)",
    date(2024, 1, 26): "Republic Day",
    date(2024, 3, 8): "Mahashivratri",
    date(2024, 3, 25): "Holi",
    date(2024, 3, 29): "Good Friday",
    date(2024, 4, 11): "Id-Ul-Fitr",
    date(2024, 4, 17): "Shri Ram Navami",
    date(2024, 5, 1): "Maharashtra Day",
    date(2024, 5, 20): "Lok Sabha election, Mumbai (derived from NSE archive 2026-12-03)",
    date(2024, 6, 17): "Bakri Id",
    date(2024, 7, 17): "Moharram",
    date(2024, 8, 15): "Independence Day",
    date(2024, 10, 2): "Mahatma Gandhi Jayanti",
    date(2024, 11, 15): "Gurunanak Jayanti",
    date(2024, 11, 20): "Maharashtra assembly election (derived from NSE archive 2026-12-03)",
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
    date(2026, 1, 15): "Special holiday (derived from NSE archive 2026-12-03; reason unverified)",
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

# 2021-2023: derived from the NSE bhavcopy archive on 2026-12-03 (QS-DATA-06; `NSEArchive.derived_holidays`).
# Each weekday where NSE served another session's file, or 404 for both bhavcopy and index close. Names not in the
# archive; Muhurat sessions of these years are not listed (times unverified).
NSE_HOLIDAYS_2021: dict[date, str] = {
    date(2021, 1, 26): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2021, 3, 11): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2021, 3, 29): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2021, 4, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2021, 4, 14): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2021, 4, 21): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2021, 5, 13): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2021, 7, 21): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2021, 8, 19): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2021, 9, 10): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2021, 10, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2021, 11, 4): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2021, 11, 5): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2021, 11, 19): "Trading holiday (derived from NSE bhavcopy archive)",
}

NSE_HOLIDAYS_2022: dict[date, str] = {
    date(2022, 1, 26): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2022, 3, 1): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2022, 3, 18): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2022, 4, 14): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2022, 4, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2022, 5, 3): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2022, 8, 9): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2022, 8, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2022, 8, 31): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2022, 10, 5): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2022, 10, 26): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2022, 11, 8): "Trading holiday (derived from NSE bhavcopy archive)",
}

NSE_HOLIDAYS_2023: dict[date, str] = {
    date(2023, 1, 26): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2023, 3, 7): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2023, 3, 30): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2023, 4, 4): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2023, 4, 7): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2023, 4, 14): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2023, 5, 1): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2023, 6, 29): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2023, 8, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2023, 9, 19): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2023, 10, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2023, 10, 24): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2023, 11, 14): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2023, 11, 27): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2023, 12, 25): "Trading holiday (derived from NSE bhavcopy archive)",
}

# 2011-2020: derived from the NSE bhavcopy archive on 2026-12-08 (`algod nse-holidays`; M25.5, for the L08 history).
# A weekday with only an evening Muhurat session has a bhavcopy, so it is a session here, not a holiday.
NSE_HOLIDAYS_2011_2020: dict[date, str] = {
    date(2011, 1, 26): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2011, 3, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2011, 4, 12): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2011, 4, 14): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2011, 4, 22): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2011, 8, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2011, 8, 31): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2011, 9, 1): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2011, 10, 6): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2011, 10, 27): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2011, 11, 7): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2011, 11, 10): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2011, 12, 6): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2012, 1, 26): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2012, 2, 20): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2012, 3, 8): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2012, 4, 5): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2012, 4, 6): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2012, 5, 1): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2012, 8, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2012, 8, 20): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2012, 9, 19): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2012, 10, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2012, 10, 24): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2012, 11, 14): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2012, 11, 28): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2012, 12, 25): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2013, 3, 27): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2013, 3, 29): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2013, 4, 19): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2013, 4, 24): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2013, 5, 1): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2013, 8, 9): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2013, 8, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2013, 9, 9): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2013, 10, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2013, 10, 16): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2013, 11, 4): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2013, 11, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2013, 12, 25): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 2, 27): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 3, 17): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 4, 8): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 4, 14): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 4, 18): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 4, 24): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 5, 1): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 7, 29): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 8, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 8, 29): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 10, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 10, 3): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 10, 6): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 10, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 10, 24): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 11, 4): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 11, 6): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2014, 12, 25): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2015, 1, 26): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2015, 2, 17): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2015, 3, 6): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2015, 4, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2015, 4, 3): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2015, 4, 14): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2015, 5, 1): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2015, 9, 17): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2015, 9, 25): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2015, 10, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2015, 10, 22): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2015, 11, 12): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2015, 11, 25): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2015, 12, 25): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 1, 26): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 3, 7): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 3, 24): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 3, 25): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 4, 14): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 4, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 4, 19): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 7, 6): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 8, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 9, 5): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 9, 13): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 10, 11): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 10, 12): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 10, 31): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2016, 11, 14): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2017, 1, 26): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2017, 2, 24): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2017, 3, 13): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2017, 4, 4): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2017, 4, 14): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2017, 5, 1): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2017, 6, 26): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2017, 8, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2017, 8, 25): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2017, 10, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2017, 10, 20): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2017, 12, 25): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 1, 26): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 2, 13): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 3, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 3, 29): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 3, 30): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 5, 1): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 8, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 8, 22): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 9, 13): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 9, 20): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 10, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 10, 18): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 11, 8): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 11, 23): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2018, 12, 25): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 3, 4): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 3, 21): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 4, 17): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 4, 19): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 4, 29): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 5, 1): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 6, 5): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 8, 12): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 8, 15): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 9, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 9, 10): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 10, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 10, 8): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 10, 21): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 10, 28): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 11, 12): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2019, 12, 25): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2020, 2, 21): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2020, 3, 10): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2020, 4, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2020, 4, 6): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2020, 4, 10): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2020, 4, 14): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2020, 5, 1): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2020, 5, 25): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2020, 10, 2): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2020, 11, 16): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2020, 11, 30): "Trading holiday (derived from NSE bhavcopy archive)",
    date(2020, 12, 25): "Trading holiday (derived from NSE bhavcopy archive)",
}

ALL_NSE_HOLIDAYS: dict[date, str] = {
    **NSE_HOLIDAYS_2011_2020,
    **NSE_HOLIDAYS_2021,
    **NSE_HOLIDAYS_2022,
    **NSE_HOLIDAYS_2023,
    **NSE_HOLIDAYS_2024,
    **NSE_HOLIDAYS_2025,
    **NSE_HOLIDAYS_2026,
}

# Last day covered by an official NSE holiday circular. After it every weekday counts as a session (no guessing);
# data health turns amber 30 days before and red after (M32.10). Raise it with the next year's circular.
OFFICIAL_THROUGH = date(2026, 12, 31)

# Special sessions (DR sessions, Budget weekend sessions, Muhurat Trading)
DEFAULT_SPECIAL_SESSIONS: dict[date, tuple[time, time, str]] = {
    date(2021, 11, 4): (time(18, 15), time(19, 15), "Muhurat Trading 2021 (time unverified: before Dhan's 5-year minute history)"),
    date(2022, 10, 24): (time(18, 15), time(19, 15), "Muhurat Trading 2022 (time from Dhan 1-min bars)"),
    date(2023, 11, 12): (time(18, 15), time(19, 15), "Muhurat Trading 2023 (time from Dhan 1-min bars)"),
    date(2024, 1, 20): (time(9, 15), time(15, 30), "Special Live Session"),
    date(2024, 3, 2): (time(9, 15), time(12, 30), "DR Special Live Session"),
    date(2024, 5, 18): (time(9, 15), time(12, 30), "DR Special Live Session"),
    date(2024, 11, 1): (time(18, 0), time(19, 0), "Muhurat Trading 2024"),
    date(2025, 2, 1): (time(9, 15), time(15, 30), "Union Budget Special Session"),
    date(2025, 10, 21): (time(13, 45), time(14, 45), "Muhurat Trading 2025"),
    date(2026, 2, 1): (time(9, 15), time(15, 30), "Union Budget Special Session"),
    date(2026, 11, 8): (time(14, 20), time(15, 30), "Muhurat Trading 2026"),
}


# M32.7/M32.12: Dhan's bars for a session are treated as official (settled) from this IST time on (probe V4 may move it;
# the sync's setting `data_sync.eod_ready_time` overrides it). A session that closes late (Muhurat) settles 45 min after.
EOD_READY_IST = time(16, 15)
EOD_SETTLE_AFTER_CLOSE = timedelta(minutes=45)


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
        official_through: date | None = None,
    ) -> None:
        self.official_through: date = official_through or OFFICIAL_THROUGH
        self.holidays: dict[date, str] = dict(ALL_NSE_HOLIDAYS)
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
        through = raw.get("official_through")
        return cls(holidays=holidays, special_sessions=special, official_through=date.fromisoformat(through) if through else None)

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

    def last_official_session(self, now: datetime, eod_ready: time = EOD_READY_IST) -> date:
        """The newest session whose official bars are settled at `now` (aware; naive = IST): today once the EOD-ready time
        (or 45 min after a later close) has passed, else the previous trading day."""
        from ..clock import IST

        now_ist = now.replace(tzinfo=IST) if now.tzinfo is None else now.astimezone(IST)
        today = now_ist.date()
        window = self.session_window(today)
        if window is not None:
            settle = (datetime.combine(today, window[1]) + EOD_SETTLE_AFTER_CLOSE).time()
            if now_ist.time() >= max(eod_ready, settle):
                return today
        return self.prev_trading_day(today)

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
