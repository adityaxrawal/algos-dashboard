"""M16 — verify F&O reference data against the Dhan instrument master (current values only; history stays unverified)."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from algo_dashboard.data.fno_reference import FnoReference
from algo_dashboard.db import Database
from algo_dashboard.errors import AppError

AS_OF = date(2026, 12, 2)


@pytest.fixture()
def ref(tmp_path):
    return FnoReference(Database(tmp_path / "algo.db"))


def _master(rows):
    return pd.DataFrame(rows, columns=["underlying_symbol", "instrument", "lot_size", "sm_expiry_date", "expiry_flag"])


def _tuesdays(n, start=date(2026, 12, 1)):
    from datetime import timedelta

    return [(start + timedelta(days=7 * i)).isoformat() for i in range(n)]


def test_lot_size_matching_the_seed_adds_a_verified_row_from_today_and_keeps_history_unverified(ref):
    out = ref.sync_from_master(_master([("FINNIFTY", "OPTIDX", 60.0, "2026-12-29", "M")]), AS_OF)
    assert out["lot_sizes"]["confirmed"] == ["FINNIFTY"] and out["lot_sizes"]["changed"] == []
    assert ref.lot_size_on("FINNIFTY", date(2026, 12, 2)) == (60, True)
    assert ref.lot_size_on("FINNIFTY", date(2024, 1, 1)) == (60, False)  # the master says nothing about the past
    again = ref.sync_from_master(_master([("FINNIFTY", "OPTIDX", 60.0, "2026-12-29", "M")]), AS_OF)
    assert again["lot_sizes"]["unchanged"] == ["FINNIFTY"] and len([r for r in ref.lot_sizes("FINNIFTY")]) == 2  # idempotent


def test_an_already_verified_lot_that_matches_is_left_alone(ref):
    out = ref.sync_from_master(_master([("NIFTY", "OPTIDX", 65.0, "2026-12-29", "M")]), AS_OF)  # verified from bhavcopies (M19)
    assert out["lot_sizes"]["unchanged"] == ["NIFTY"] and ref.lot_size_on("NIFTY", AS_OF) == (65, True)


def test_lot_size_that_disagrees_is_reported_and_the_seed_is_kept_for_the_past(ref):
    out = ref.sync_from_master(_master([("MIDCPNIFTY", "FUTIDX", 140.0, "2026-12-29", "M")]), AS_OF)
    assert out["lot_sizes"]["changed"] == [{"symbol": "MIDCPNIFTY", "was": 120, "now": 140}]
    assert ref.lot_size_on("MIDCPNIFTY", date(2026, 12, 2)) == (140, True)
    assert ref.lot_size_on("MIDCPNIFTY", date(2026, 1, 1)) == (120, False)


def test_new_stock_underlyings_get_lot_sizes_and_mixed_lots_are_not_guessed(ref):
    out = ref.sync_from_master(_master([("RELIANCE", "FUTSTK", 500.0, "2026-12-29", "M"), ("ODD", "FUTSTK", 100.0, "2026-12-29", "M"), ("ODD", "OPTSTK", 200.0, "2026-12-29", "M")]), AS_OF)
    assert ref.lot_size_on("RELIANCE", AS_OF) == (500, True)
    assert out["lot_sizes"]["conflicts"] == ["ODD"] and ref.lot_size_on("ODD", AS_OF) is None


def test_expiry_weekday_is_the_mode_so_one_holiday_shift_does_not_fool_it(ref):
    dates = _tuesdays(5)
    dates[2] = "2026-12-16"  # Wednesday: shifted for a holiday
    rows = [("FINNIFTY", "OPTIDX", 60.0, d, "W") for d in dates]
    out = ref.sync_from_master(_master(rows), AS_OF)
    assert out["expiry_rules"]["confirmed"] == [{"underlying": "FINNIFTY", "kind": "weekly", "weekday": 1}]
    assert ref.expiries("FINNIFTY", "weekly", date(2026, 12, 1), date(2026, 12, 31)) != []


def test_expiry_weekday_mismatch_is_reported_and_too_little_evidence_is_not_acted_on(ref):
    thursdays = ["2026-12-03", "2026-12-10", "2026-12-17", "2026-12-24"]
    out = ref.sync_from_master(_master([("NIFTY", "OPTIDX", 65.0, d, "W") for d in thursdays] + [("FINNIFTY", "OPTIDX", 60.0, "2026-12-29", "M")]), AS_OF)
    assert out["expiry_rules"]["changed"] == [{"underlying": "NIFTY", "kind": "weekly", "was": 1, "now": 3}]
    assert out["expiry_rules"]["insufficient"] == [{"underlying": "FINNIFTY", "kind": "monthly", "distinct_dates": 1}]


def test_first_own_rule_copies_the_wildcard_history_so_the_past_still_has_expiries(ref):
    before = ref.expiries("FINNIFTY", "monthly", date(2024, 1, 1), date(2024, 12, 31))
    assert before  # via the '*' seed
    ref.sync_from_master(_master([("FINNIFTY", "OPTIDX", 60.0, d, "M") for d in ("2026-12-29", "2027-01-26", "2027-02-23")]), AS_OF)
    assert ref.expiries("FINNIFTY", "monthly", date(2024, 1, 1), date(2024, 12, 31)) == before


def test_stock_expiries_are_pooled_into_the_wildcard_rule(ref):
    rows = [(s, "FUTSTK", 100.0, d, "M") for s in ("AAA", "BBB", "CCC") for d in ("2026-12-29",)] + [("AAA", "FUTSTK", 100.0, "2027-01-26", "M"), ("AAA", "FUTSTK", 100.0, "2027-02-23", "M")]
    out = ref.sync_from_master(_master(rows), AS_OF)
    assert {"underlying": "*", "kind": "monthly", "weekday": 1} in out["expiry_rules"]["confirmed"]


def test_bad_frame_is_a_precondition_error(ref):
    with pytest.raises(AppError) as e:
        ref.sync_from_master(pd.DataFrame({"x": [1]}), AS_OF)
    assert e.value.error_code == "PRECONDITION_FAILED"
