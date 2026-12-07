"""BUG-9 — the trading session of one date, from the NSE calendar (holidays, Muhurat and other special sessions)."""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from ..data.calendar import NSECalendar

IST = ZoneInfo("Asia/Kolkata")
PRE_OPEN = time(9, 0)


def _hm(t: time | None) -> str | None:
    return t.strftime("%H:%M") if t else None


def session_for(day: date, now: datetime, calendar: NSECalendar | None = None) -> dict[str, Any]:
    """Day facts (open/close/reason) plus, for today only, the live state at `now` (IST)."""
    info = (calendar or NSECalendar()).session_info(day)
    pre_open = PRE_OPEN if info.is_trading_day and not info.is_special else None
    state: str | None = None
    local = now.astimezone(IST)
    if local.date() == day:
        state = "CLOSED"
        if info.is_trading_day and info.open_time and info.close_time:
            t = local.time()
            if pre_open and pre_open <= t < info.open_time:
                state = "PRE-OPEN"
            elif info.open_time <= t < info.close_time:
                state = "OPEN"
    return {
        "date": day.isoformat(),
        "is_trading_day": info.is_trading_day,
        "special": info.is_special,
        "reason": info.reason,
        "pre_open": _hm(pre_open),
        "open": _hm(info.open_time),
        "close": _hm(info.close_time),
        "state": state,
    }
