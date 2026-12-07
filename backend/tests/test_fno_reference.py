"""M12a — F&O reference data: lot-size history, expiry rules, expiry generation, contract symbols."""

from __future__ import annotations

from datetime import date

import pytest

from algo_dashboard.data.calendar import NSECalendar
from algo_dashboard.data.fno_reference import (
    FnoReference,
    format_option_symbol,
    generate_expiries,
    near_expiry_flag,
    parse_contract_symbol,
)
from algo_dashboard.db import Database
from algo_dashboard.errors import AppError


@pytest.fixture()
def ref(tmp_path):
    return FnoReference(Database(tmp_path / "algo.db"))


# ---- seeds & lot sizes ---------------------------------------------------------------------------


def test_migration_seeds_current_lot_sizes_as_unverified(ref):
    seeds = {r["symbol"]: r for r in ref.lot_sizes() if r["effective_from"] == "2000-01-01"}
    assert {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"} <= set(seeds)
    assert all(r["verified"] is False for r in seeds.values())  # we never claim what we could not verify


def test_nifty_and_banknifty_lot_history_is_verified_from_nse_sources(ref):
    """M19: NSE circulars (FAOP/47854, 56233, 61415, 64625) and F&O bhavcopies; keyed by contract expiry."""
    for sym, day, lot in [("NIFTY", date(2021, 7, 22), 75), ("NIFTY", date(2021, 7, 29), 50), ("NIFTY", date(2024, 4, 25), 50),
                          ("NIFTY", date(2024, 5, 2), 25), ("NIFTY", date(2024, 12, 26), 25), ("NIFTY", date(2025, 1, 2), 75),
                          ("NIFTY", date(2025, 1, 30), 25), ("NIFTY", date(2025, 2, 6), 75), ("NIFTY", date(2025, 12, 30), 75),
                          ("NIFTY", date(2026, 1, 6), 65), ("BANKNIFTY", date(2023, 7, 20), 25), ("BANKNIFTY", date(2023, 7, 27), 15),
                          ("BANKNIFTY", date(2025, 1, 30), 15), ("BANKNIFTY", date(2025, 2, 26), 30), ("BANKNIFTY", date(2025, 6, 26), 30),
                          ("BANKNIFTY", date(2025, 7, 31), 35), ("BANKNIFTY", date(2025, 12, 30), 35), ("BANKNIFTY", date(2026, 1, 27), 30)]:
        assert ref.lot_size_on(sym, day) == (lot, True), (sym, day)
    assert ref.lot_size_on("NIFTY", date(2020, 1, 2)) == (65, False)  # before any NSE source: still the unverified seed


def test_lot_size_on_picks_the_latest_entry_not_after_the_date(ref):
    ref.set_lot_size("TESTIDX", "2020-01-01", 75, verified=True, note="a")
    ref.set_lot_size("TESTIDX", "2024-04-26", 25, verified=True, note="b")
    ref.set_lot_size("TESTIDX", "2024-11-20", 75, verified=False, note="c")
    assert ref.lot_size_on("TESTIDX", date(2019, 1, 1)) is None            # before the first entry
    assert ref.lot_size_on("TESTIDX", date(2022, 6, 1)) == (75, True)
    assert ref.lot_size_on("TESTIDX", date(2024, 4, 26)) == (25, True)     # effective on the date itself
    assert ref.lot_size_on("TESTIDX", date(2025, 1, 1)) == (75, False)
    assert ref.lot_size_on("nosuch", date(2025, 1, 1)) is None


def test_lot_size_validation_and_replace_and_delete(ref):
    for args in [("", "2024-01-01", 25), ("X", "bad", 25), ("X", "2024-01-01", 0), ("X", "2024-01-01", -5), ("X", "2024-01-01", 10_000_000)]:
        with pytest.raises(AppError) as e:
            ref.set_lot_size(*args)
        assert e.value.error_code == "INVALID_PARAMS"
    ref.set_lot_size("X", "2024-01-01", 25)
    ref.set_lot_size("X", "2024-01-01", 50, verified=True)  # same key replaces
    assert ref.lot_size_on("X", date(2024, 2, 1)) == (50, True)
    ref.delete_lot_size("X", "2024-01-01")
    assert ref.lot_size_on("X", date(2024, 2, 1)) is None
    with pytest.raises(AppError) as nf:
        ref.delete_lot_size("X", "2024-01-01")
    assert nf.value.http_status == 404


def test_unverified_range_report(ref):
    ref.set_lot_size("Y", "2020-01-01", 10, verified=True)
    ref.set_lot_size("Y", "2023-01-01", 20, verified=False)
    assert ref.unverified_lot_symbols("Y", date(2020, 6, 1), date(2022, 12, 31)) == []
    assert ref.unverified_lot_symbols("Y", date(2022, 6, 1), date(2023, 6, 1)) == ["Y"]
    assert ref.unverified_lot_symbols("NOSUCH", date(2022, 6, 1), date(2023, 6, 1)) == ["NOSUCH"]  # no entry at all = unverified


# ---- expiry generation -------------------------------------------------------------------------------


CAL = NSECalendar()


def test_weekly_rule_follows_a_weekday_change():
    rules = [{"effective_from": "2000-01-01", "weekday": 3}, {"effective_from": "2025-09-01", "weekday": 1}]  # Thu -> Tue
    got = generate_expiries(rules, "weekly", date(2025, 8, 20), date(2025, 9, 10), CAL)
    assert got == [date(2025, 8, 21), date(2025, 8, 28), date(2025, 9, 2), date(2025, 9, 9)]


def test_holiday_expiry_moves_to_the_previous_trading_day():
    rules = [{"effective_from": "2000-01-01", "weekday": 3}]
    got = generate_expiries(rules, "weekly", date(2024, 8, 8), date(2024, 8, 16), CAL)
    assert date(2024, 8, 14) in got and date(2024, 8, 15) not in got  # Independence Day was a Thursday
    assert got == [date(2024, 8, 8), date(2024, 8, 14)]


def test_monthly_rule_is_the_last_weekday_of_the_month():
    rules = [{"effective_from": "2000-01-01", "weekday": 3}, {"effective_from": "2025-09-01", "weekday": 1}]
    got = generate_expiries(rules, "monthly", date(2025, 7, 1), date(2025, 10, 31), CAL)
    assert got == [date(2025, 7, 31), date(2025, 8, 28), date(2025, 9, 30), date(2025, 10, 28)]


def test_a_none_rule_stops_that_kind_of_expiry():
    rules = [{"effective_from": "2000-01-01", "weekday": 3}, {"effective_from": "2023-09-04", "weekday": 2},
             {"effective_from": "2024-11-14", "weekday": -1}]  # Thu -> Wed -> weeklies end
    got = generate_expiries(rules, "weekly", date(2024, 10, 28), date(2024, 12, 31), CAL)
    assert got == [date(2024, 10, 30), date(2024, 11, 6), date(2024, 11, 13)]
    assert generate_expiries(rules, "monthly", date(2025, 1, 1), date(2025, 3, 31), CAL) == []


def test_a_special_session_is_not_an_expiry_day():
    """21 Oct 2025 was Muhurat trading (one evening hour): NIFTY's Tuesday expiry moved back to Monday 20 Oct."""
    rules = [{"effective_from": "2025-09-01", "weekday": 1}]
    got = generate_expiries(rules, "weekly", date(2025, 10, 14), date(2025, 10, 28), CAL)
    assert got == [date(2025, 10, 14), date(2025, 10, 20), date(2025, 10, 28)]


def test_no_rules_means_no_expiries():
    assert generate_expiries([], "weekly", date(2025, 1, 1), date(2025, 2, 1), CAL) == []


def test_nearest_expiry_by_code_and_rule_lookup_falls_back_to_wildcard(ref):
    ref.set_expiry_rule("TESTIDX", "weekly", "2000-01-01", 3)
    assert ref.expiry_for("TESTIDX", "weekly", date(2024, 8, 6), code=1) == date(2024, 8, 8)
    assert ref.expiry_for("TESTIDX", "weekly", date(2024, 8, 8), code=1) == date(2024, 8, 8)   # on the expiry day it is still "near"
    assert ref.expiry_for("TESTIDX", "weekly", date(2024, 8, 6), code=2) == date(2024, 8, 14)  # next one, holiday-shifted
    # stocks have no rule of their own -> the "*" monthly default applies
    assert ref.expiry_for("RELIANCE", "monthly", date(2024, 8, 6), code=1) == date(2024, 8, 29)
    assert ref.expiry_for("RELIANCE", "weekly", date(2024, 8, 6), code=1) is None  # no weekly rule anywhere


def test_expiry_rule_validation(ref):
    for args in [("", "weekly", "2024-01-01", 3), ("X", "daily", "2024-01-01", 3), ("X", "weekly", "bad", 3), ("X", "weekly", "2024-01-01", 7), ("X", "weekly", "2024-01-01", -2)]:
        with pytest.raises(AppError) as e:
            ref.set_expiry_rule(*args)
        assert e.value.error_code == "INVALID_PARAMS"


def test_the_monthly_expiry_replaces_the_weekly_in_its_week(ref):
    """BANKNIFTY Sep 2023 - Feb 2024: weeklies on Wednesday, monthlies on the last Thursday, and NO Wednesday weekly in the
    monthly week (NSE bhavcopies): e.g. 24 Jan 2024 had none, the 25 Jan monthly was that week's expiry."""
    ref.set_expiry_rule("BANKNIFTY", "weekly", "2023-09-01", 2)
    ref.set_expiry_rule("BANKNIFTY", "monthly", "2023-09-01", 3)
    ref.set_expiry_rule("BANKNIFTY", "weekly", "2024-11-14", -1)
    got = ref.expiries("BANKNIFTY", "weekly", date(2024, 1, 15), date(2024, 2, 8))
    assert got == [date(2024, 1, 17), date(2024, 1, 25), date(2024, 1, 31), date(2024, 2, 7)]
    assert ref.expiry_for("BANKNIFTY", "weekly", date(2024, 1, 22)) == date(2024, 1, 25)
    assert ref.expiries("BANKNIFTY", "weekly", date(2024, 12, 1), date(2025, 2, 28)) == []  # weeklies ended: monthlies are not "weekly"


def test_a_none_rule_is_accepted(ref):
    assert ref.set_expiry_rule("BANKNIFTY", "weekly", "2024-11-14", -1, verified=True)["weekday"] == -1


# ---- contract symbols -----------------------------------------------------------------------------------


def test_near_expiry_flag_switches_banknifty_to_monthly_after_its_last_weekly(ref):
    """M25.1: the back-fill asks Dhan for WEEK or MONTH per session; BANKNIFTY weeklies ended with the 13 Nov 2024 expiry."""
    assert near_expiry_flag(ref, "BANKNIFTY", date(2024, 11, 7)) == "WEEK"
    assert near_expiry_flag(ref, "BANKNIFTY", date(2024, 11, 13)) == "WEEK"  # its own expiry day is still a weekly session
    assert near_expiry_flag(ref, "BANKNIFTY", date(2024, 11, 14)) == "MONTH"
    assert near_expiry_flag(ref, "BANKNIFTY", date(2026, 6, 15)) == "MONTH"
    assert near_expiry_flag(ref, "banknifty", date(2023, 3, 1)) == "WEEK"


def test_near_expiry_flag_is_always_weekly_for_nifty(ref):
    for day in (date(2021, 12, 1), date(2024, 11, 14), date(2025, 9, 1), date(2025, 9, 2), date(2026, 12, 8)):
        assert near_expiry_flag(ref, "NIFTY", day) == "WEEK", day


def test_near_expiry_flag_follows_an_edited_rule(ref):
    ref.set_expiry_rule("NIFTY", "weekly", "2026-12-01", -1, verified=True)
    assert near_expiry_flag(ref, "NIFTY", date(2026, 11, 20)) == "WEEK"
    assert near_expiry_flag(ref, "NIFTY", date(2026, 12, 8)) == "MONTH"


def test_option_and_future_symbols_roundtrip():
    s = format_option_symbol("nifty", date(2025, 3, 27), 24500, "ce")
    assert s == "NIFTY-27MAR2025-24500-CE"
    assert parse_contract_symbol(s) == {"underlying": "NIFTY", "kind": "OPT", "expiry": date(2025, 3, 27), "strike": 24500.0, "option_type": "CE"}
    assert format_option_symbol("NIFTY", date(2025, 3, 27), 24512.5, "PE") == "NIFTY-27MAR2025-24512.5-PE"
    assert parse_contract_symbol("NIFTY-FUT-27MAR2025") == {"underlying": "NIFTY", "kind": "FUT", "expiry": date(2025, 3, 27), "strike": None, "option_type": None}
    for bad in ("RELIANCE", "NIFTY-27MAR2025-abc-CE", "NIFTY-99XXX2025-24500-CE", "NIFTY-27MAR2025-24500-XX"):
        assert parse_contract_symbol(bad) is None
