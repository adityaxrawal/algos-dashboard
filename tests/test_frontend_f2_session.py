"""Frontend plan F2 — BUG-9: the market-hours panel reads the NSE calendar (holidays, Muhurat) instead of weekday rules."""

from __future__ import annotations

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import test_backtest_api as _api
from test_backtest_api import _LocalUvicorn

import algo_dashboard.api as api_mod
from algo_dashboard.data.calendar import NSECalendar
from algo_dashboard.services.market_session import session_for

env = _api.env
IST = ZoneInfo("Asia/Kolkata")
CAL = NSECalendar()


def at(d: str, hhmm: str) -> datetime:
    return datetime.combine(date.fromisoformat(d), time.fromisoformat(hhmm), tzinfo=IST)


def test_regular_day_has_preopen_and_cash_hours():
    s = session_for(date(2026, 12, 2), at("2026-12-02", "09:05"), CAL)
    assert (
        s["is_trading_day"]
        and s["pre_open"] == "09:00"
        and s["open"] == "09:15"
        and s["close"] == "15:30"
    )
    assert (
        s["state"] == "PRE-OPEN" and s["reason"] == "Regular" and s["special"] is False
    )


def test_state_follows_the_clock_on_a_regular_day():
    d = "2026-12-02"
    states = {
        t: session_for(date.fromisoformat(d), at(d, t), CAL)["state"]
        for t in ("08:00", "10:00", "15:29", "15:30")
    }
    assert states == {
        "08:00": "CLOSED",
        "10:00": "OPEN",
        "15:29": "OPEN",
        "15:30": "CLOSED",
    }


def test_a_holiday_is_closed_all_day_with_its_name():
    s = session_for(date(2026, 1, 26), at("2026-01-26", "11:00"), CAL)
    assert (
        s["is_trading_day"] is False
        and s["state"] == "CLOSED"
        and s["reason"] == "Republic Day"
    )
    assert s["open"] is None and s["close"] is None


def test_muhurat_sunday_is_open_in_its_window_only():
    d = "2026-11-08"  # a Sunday with a Muhurat session 14:20-15:30
    assert date.fromisoformat(d).weekday() == 6
    inside = session_for(date.fromisoformat(d), at(d, "14:30"), CAL)
    assert (
        inside["state"] == "OPEN"
        and inside["special"] is True
        and "Muhurat" in inside["reason"]
    )
    assert (
        inside["open"] == "14:20"
        and inside["close"] == "15:30"
        and inside["pre_open"] is None
    )
    assert session_for(date.fromisoformat(d), at(d, "10:00"), CAL)["state"] == "CLOSED"


def test_weekend_is_closed():
    s = session_for(date(2026, 12, 5), at("2026-12-05", "11:00"), CAL)
    assert s["state"] == "CLOSED" and s["reason"] == "Weekend"


def test_a_past_or_future_date_has_no_live_state():
    s = session_for(date(2026, 12, 2), at("2026-12-05", "11:00"), CAL)
    assert s["state"] is None and s["is_trading_day"] is True


def test_http_endpoint(env):
    import requests

    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url + "/api/v1/market/session"
        r = requests.get(base, params={"date": "2026-01-26"}, timeout=5)
        assert r.status_code == 200 and r.json()["reason"] == "Republic Day"
        assert requests.get(base, timeout=5).json()["date"]  # defaults to today (IST)
        assert requests.get(base, params={"date": "nope"}, timeout=5).status_code == 400
