"""The point-in-time universes end on the day they were built (`valid_to` = build date), so without a rebuild today's
members are empty: found 2026-12-11 when `dhan-probe` crashed on nifty500-pit ending 2026-12-04. The nightly now
rebuilds each configured universe to today from the reviewed change log (one step per universe), and data health
flags a universe that ends before the last session."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from algo_dashboard.data.calendar import NSECalendar
from algo_dashboard.db import Database
from algo_dashboard.ops.data_settings import DataCommandSettings
from algo_dashboard.ops.nightly import build_steps
from algo_dashboard.services import data_health as dh

TODAY = date(2026, 12, 11)


def test_default_universes_are_nifty500_and_nifty50_from_2011():
    assert DataCommandSettings().pit_universes == ("nifty500:2011-03-01", "nifty50:2011-03-01")


def test_nightly_rebuilds_each_universe_to_today_after_the_constituents_scan():
    steps = build_steps("algod", TODAY, DataCommandSettings())
    names = [s.name for s in steps]
    scan = names.index("constituents-scan")
    assert names[scan + 1:scan + 3] == ["universe-nifty500", "universe-nifty50"]
    by = {s.name: s.argv for s in steps}
    assert by["universe-nifty500"] == ["algod", "constituents-build", "nifty500", "--from", "2011-03-01",
                                      "--to", "2026-12-11"]
    assert by["universe-nifty50"][-1] == "2026-12-11"


def test_universe_list_is_overridable_from_the_environment():
    s = DataCommandSettings.load({"ALGOD_NIGHTLY_PIT_UNIVERSES": "nifty100:2015-01-01"})
    assert s.pit_universes == ("nifty100:2015-01-01",)
    names = [st.name for st in build_steps("algod", TODAY, s)]
    assert "universe-nifty100" in names and "universe-nifty500" not in names


@pytest.mark.parametrize("raw", ["nifty500", "nifty500:2011-13-01", "../x:2011-03-01", ":2011-03-01"])
def test_bad_universe_entries_are_refused(raw):
    with pytest.raises(ValueError, match="ALGOD_NIGHTLY_PIT_UNIVERSES"):
        DataCommandSettings.load({"ALGOD_NIGHTLY_PIT_UNIVERSES": raw})


# ---- data health: a universe that ends before the last nightly run -------------------------------------------------

CAL = NSECalendar()
# Fri 2026-12-11 23:00 IST: tonight's nightly (22:00) has started, so the expected date is 2026-12-11.
NIGHT = datetime(2026, 12, 11, 17, 30, tzinfo=timezone.utc)


def _universe(root, name: str, last: str) -> None:
    (root / "universes").mkdir(parents=True, exist_ok=True)
    (root / "universes" / f"{name}.csv").write_text(
        f"symbol,valid_from,valid_to\nAAA,2011-03-01,2015-01-01\nBBB,2011-03-01,{last}\nCCC,2020-01-01,{last}\n")


@pytest.mark.parametrize(("last", "status", "lag"), [
    ("2026-12-11", "green", 0),
    ("2026-12-10", "amber", 1),
    ("2026-12-04", "red", 5),
])
def test_universe_row_follows_the_last_valid_to(tmp_path, last, status, lag):
    _universe(tmp_path, "nifty500-pit", last)
    rows = dh._universes(tmp_path, CAL, NIGHT)
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == "universe_nifty500-pit" and row["group"] == "Reference" and row["monitored"] is True
    assert (row["last_date"], row["status"], row["lag_days"], row["rows"]) == (last, status, lag, 2)


def test_no_universe_files_means_no_rows(tmp_path):
    assert dh._universes(tmp_path, CAL, NIGHT) == []


def test_universe_rows_are_part_of_data_health(tmp_path):
    _universe(tmp_path, "nifty50-pit", "2026-12-04")
    h = dh.compute(tmp_path, Database(tmp_path / "algo.db"), CAL, NIGHT, home=tmp_path / "home")
    assert "universe_nifty50-pit" in h["summary"]["red"]
