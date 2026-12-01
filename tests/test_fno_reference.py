"""M12a — F&O reference data: lot-size history, expiry rules, expiry generation, contract symbols."""

from __future__ import annotations

from datetime import date

import pytest

from algo_dashboard.data.calendar import NSECalendar
from algo_dashboard.data.fno_reference import (
    FnoReference,
    format_option_symbol,
    generate_expiries,
    parse_contract_symbol,
)
from algo_dashboard.db import Database
from algo_dashboard.errors import AppError


@pytest.fixture()
def ref(tmp_path):
    return FnoReference(Database(tmp_path / "algo.db"))


# ---- seeds & lot sizes ---------------------------------------------------------------------------


def test_migration_seeds_current_lot_sizes_as_unverified(ref):
    rows = {r["symbol"]: r for r in ref.lot_sizes()}
    assert {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"} <= set(rows)
    assert all(r["verified"] is False for r in rows.values())  # we never claim what we could not verify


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
    for args in [("", "weekly", "2024-01-01", 3), ("X", "daily", "2024-01-01", 3), ("X", "weekly", "bad", 3), ("X", "weekly", "2024-01-01", 7)]:
        with pytest.raises(AppError) as e:
            ref.set_expiry_rule(*args)
        assert e.value.error_code == "INVALID_PARAMS"


# ---- contract symbols -----------------------------------------------------------------------------------


def test_option_and_future_symbols_roundtrip():
    s = format_option_symbol("nifty", date(2025, 3, 27), 24500, "ce")
    assert s == "NIFTY-27MAR2025-24500-CE"
    assert parse_contract_symbol(s) == {"underlying": "NIFTY", "kind": "OPT", "expiry": date(2025, 3, 27), "strike": 24500.0, "option_type": "CE"}
    assert format_option_symbol("NIFTY", date(2025, 3, 27), 24512.5, "PE") == "NIFTY-27MAR2025-24512.5-PE"
    assert parse_contract_symbol("NIFTY-FUT-27MAR2025") == {"underlying": "NIFTY", "kind": "FUT", "expiry": date(2025, 3, 27), "strike": None, "option_type": None}
    for bad in ("RELIANCE", "NIFTY-27MAR2025-abc-CE", "NIFTY-99XXX2025-24500-CE", "NIFTY-27MAR2025-24500-XX"):
        assert parse_contract_symbol(bad) is None
