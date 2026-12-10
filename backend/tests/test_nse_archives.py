"""M17 / QS-DATA-06 — NSE public archives: parsers, point-in-time dates and the ingest log.

Fixtures in tests/fixtures/nse_samples/ are trimmed copies of the real files (fetched 2026-12-03).
"""

from __future__ import annotations

import math
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from algo_dashboard.clock import SimulatedClock
from algo_dashboard.data import nse_archives as na
from algo_dashboard.db import Database

FIX = Path(__file__).parent / "fixtures" / "nse_samples"
D = date(2026, 12, 2)


def _b(name: str) -> bytes:
    return (FIX / name).read_bytes()


# --- parsers -------------------------------------------------------------------------------------------------------


def test_parse_bhavcopy_reads_rows_with_delivery_and_trims_padding():
    df = na.parse_bhavcopy(_b("sec_bhavdata_full_02122026.csv"), D)
    assert len(df) == 7
    rel = df.set_index("symbol").loc["RELIANCE"]
    assert rel["series"] == "EQ" and rel["close"] == 1349.10 and rel["deliv_qty"] == 8785051
    assert rel["deliv_per"] == 54.43 and rel["volume"] == 16139138


def test_parse_bhavcopy_dash_delivery_becomes_missing_not_zero():
    df = na.parse_bhavcopy(_b("sec_bhavdata_full_02122026.csv"), D).set_index("symbol")
    assert math.isnan(df.loc["21STCENMGM", "deliv_per"]) and math.isnan(df.loc["21STCENMGM", "deliv_qty"])


def test_parse_bhavcopy_stale_file_on_a_holiday_is_no_session():
    # NSE answers 200 on 2026-11-24 (holiday) with the 23-Nov file.
    with pytest.raises(na.NoSession):
        na.parse_bhavcopy(_b("sec_bhavdata_full_24112026_stale.csv"), date(2026, 11, 24))


def test_parse_fo_ban_reads_symbols_and_nil_day():
    assert set(na.parse_fo_ban(_b("fo_secban_02122026.csv"), D)["symbol"]) == {"APLAPOLLO", "MANAPPURAM"}
    assert na.parse_fo_ban(_b("fo_secban_03012022_nil.csv"), date(2022, 1, 3)).empty


def test_parse_fo_ban_wrong_date_is_rejected():
    with pytest.raises(na.NoSession):
        na.parse_fo_ban(_b("fo_secban_02122026.csv"), date(2026, 12, 3))


def test_parse_participant_oi_has_all_participants_and_snake_case_columns():
    df = na.parse_participant_oi(_b("fao_participant_oi_02122026.csv"), D)
    assert list(df["client_type"]) == ["Client", "DII", "FII", "Pro", "TOTAL"]
    fii = df.set_index("client_type").loc["FII"]
    assert fii["future_index_long"] == 37946 and fii["future_index_short"] == 128150
    assert "total_short_contracts" in df.columns


def test_parse_participant_oi_wrong_date_is_rejected():
    with pytest.raises(na.NoSession):
        na.parse_participant_oi(_b("fao_participant_oi_02122026.csv"), date(2026, 12, 1))


def test_parse_index_close_reads_official_close():
    df = na.parse_index_close(_b("ind_close_all_02122026.csv"), D).set_index("index_name")
    assert df.loc["Nifty 50", "close"] == 25670.0 and df.loc["Nifty 50", "high"] == 25813.85


def test_parsers_reject_html_error_pages():
    with pytest.raises(na.ParseError):
        na.parse_index_close(_b("not_found.html"), D)


# --- point-in-time availability --------------------------------------------------------------------------------------


def test_available_at_is_after_the_close_for_end_of_day_files():
    at = na.available_at("bhavcopy", D)
    assert at == datetime(2026, 12, 2, 15, 30, tzinfo=timezone.utc)  # 21:00 IST


def test_ban_list_is_available_before_the_open_of_its_trade_date():
    at = na.available_at("fo_ban", D)
    assert at == datetime(2026, 12, 2, 2, 30, tzinfo=timezone.utc)  # 08:00 IST, before the 09:15 open


# --- ingest ----------------------------------------------------------------------------------------------------------


class FakeFetcher:
    def __init__(self, responses: dict[str, tuple[int, bytes]]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def get(self, url: str) -> tuple[int, bytes]:
        self.calls.append(url)
        for key, resp in self.responses.items():
            if key in url:
                if isinstance(resp, Exception):
                    raise resp
                return resp
        return 404, _b("not_found.html")


@pytest.fixture
def archive(tmp_path):
    clock = SimulatedClock(datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc))
    db = Database(tmp_path / "algo.db")

    def make(responses):
        fetcher = FakeFetcher(responses)
        return na.NSEArchive(tmp_path / "data", db, fetcher=fetcher, clock=clock, delay_s=0), fetcher

    return make


def test_ingest_ok_stores_raw_parsed_and_logs(archive, tmp_path):
    arc, _ = archive({"sec_bhavdata_full_02122026": (200, _b("sec_bhavdata_full_02122026.csv"))})
    res = arc.ingest("bhavcopy", D)
    assert res.status == "ok" and res.rows == 7 and len(res.sha256) == 64
    assert (tmp_path / "data" / "nse" / "bhavcopy" / "raw" / "2026-12-02.csv").exists()
    frame = arc.load("bhavcopy", D, D)
    assert len(frame) == 7 and (frame["available_at"] == pd.Timestamp("2026-12-02 15:30", tz="UTC")).all()
    assert arc.log("bhavcopy")[0]["status"] == "ok"


def test_ingest_is_idempotent_on_rerun(archive):
    arc, _ = archive({"sec_bhavdata_full_02122026": (200, _b("sec_bhavdata_full_02122026.csv"))})
    arc.ingest("bhavcopy", D)
    arc.ingest("bhavcopy", D, force=True)
    assert len(arc.load("bhavcopy", D, D)) == 7 and len(arc.log("bhavcopy")) == 1


def test_ingest_skips_dates_already_ok_without_fetching(archive):
    arc, fetcher = archive({"sec_bhavdata_full_02122026": (200, _b("sec_bhavdata_full_02122026.csv"))})
    arc.ingest("bhavcopy", D)
    assert arc.ingest("bhavcopy", D).status == "ok" and len(fetcher.calls) == 1


def test_ingest_stale_holiday_file_is_logged_no_session_and_not_stored(archive, tmp_path):
    arc, _ = archive({"sec_bhavdata_full_24112026": (200, _b("sec_bhavdata_full_24112026_stale.csv"))})
    res = arc.ingest("bhavcopy", date(2026, 11, 24))
    assert res.status == "no_session" and res.rows == 0
    assert not (tmp_path / "data" / "nse" / "bhavcopy" / "raw" / "2026-11-24.csv").exists()
    assert arc.load("bhavcopy", date(2026, 11, 24), date(2026, 11, 24)).empty


def test_ingest_does_not_refetch_a_known_no_session_day(archive):
    arc, fetcher = archive({"sec_bhavdata_full_24112026": (200, _b("sec_bhavdata_full_24112026_stale.csv"))})
    arc.ingest("bhavcopy", date(2026, 11, 24))
    assert arc.ingest("bhavcopy", date(2026, 11, 24)).status == "no_session" and len(fetcher.calls) == 1


def test_excel_file_served_under_a_csv_name_is_a_parse_error():
    # NSE served an .xlsx workbook at the bhavcopy .csv URL for 2022-08-08.
    with pytest.raises(na.ParseError, match="Excel"):
        na.parse_bhavcopy(b"PK\x03\x04\x14\x00[Content_Types].xml", date(2022, 8, 8))


def test_any_parser_failure_is_logged_and_the_range_continues(archive):
    arc, _ = archive(
        {
            "sec_bhavdata_full_01122026": (200, b"SYMBOL, SERIES, DATE1\nA, EQ, \"x\ry\"z\r\n"),
            "sec_bhavdata_full_02122026": (200, _b("sec_bhavdata_full_02122026.csv")),
        }
    )
    results = arc.ingest_range("bhavcopy", date(2026, 12, 1), D)
    assert [r.status for r in results] == ["error", "ok"]


def test_ingest_404_is_not_published(archive):
    arc, _ = archive({})
    assert arc.ingest("index_close", D).status == "not_published"


def test_ingest_network_error_is_logged_and_retried_next_time(archive):
    arc, fetcher = archive({"ind_close_all_02122026": ConnectionError("boom")})
    assert arc.ingest("index_close", D).status == "error"
    fetcher.responses["ind_close_all_02122026"] = (200, _b("ind_close_all_02122026.csv"))
    assert arc.ingest("index_close", D).status == "ok"


def test_ingest_weekend_is_skipped_without_a_request(archive):
    arc, fetcher = archive({})
    assert arc.ingest("bhavcopy", date(2026, 11, 29)).status == "no_session" and fetcher.calls == []


def test_ingest_range_covers_each_weekday(archive):
    arc, fetcher = archive({"sec_bhavdata_full_02122026": (200, _b("sec_bhavdata_full_02122026.csv"))})
    results = arc.ingest_range("bhavcopy", date(2026, 11, 30), date(2026, 12, 6))
    assert [r.trade_date for r in results] == [date(2026, 11, 30) + pd.Timedelta(days=i) for i in range(5)]
    assert len(fetcher.calls) == 5


def test_ingest_range_includes_weekend_special_sessions(archive):
    # 2025-02-01 (Saturday) was the Union Budget special session: a known session in the calendar.
    arc, fetcher = archive({})
    results = arc.ingest_range("index_close", date(2025, 1, 31), date(2025, 2, 2))
    assert [r.trade_date for r in results] == [date(2025, 1, 31), date(2025, 2, 1)]
    assert any("01022025" in u for u in fetcher.calls) and not any("02022025" in u for u in fetcher.calls)


def test_forced_single_weekend_date_is_fetched(archive):
    # Pre-2021 weekend sessions (e.g. Budget day 2015-02-28) are not in the calendar; --force on that one date fetches.
    arc, fetcher = archive({})
    assert [r.trade_date for r in arc.ingest_range("index_close", date(2015, 2, 28), date(2015, 2, 28), force=True)] \
        == [date(2015, 2, 28)]
    assert fetcher.calls and arc.ingest_range("index_close", date(2015, 3, 1), date(2015, 3, 1)) == []
    # A forced range still skips ordinary weekends.
    forced = arc.ingest_range("index_close", date(2015, 3, 6), date(2015, 3, 9), force=True)
    assert [r.trade_date for r in forced] == [date(2015, 3, 6), date(2015, 3, 9)]


def test_ingest_refuses_unknown_dataset(archive):
    arc, _ = archive({})
    with pytest.raises(ValueError):
        arc.ingest("../etc", D)


# --- holidays derived from the archive -------------------------------------------------------------------------------


def test_derived_holidays_are_weekdays_where_bhavcopy_had_no_session(archive):
    arc, _ = archive(
        {
            "sec_bhavdata_full_24112026": (200, _b("sec_bhavdata_full_24112026_stale.csv")),
            "sec_bhavdata_full_02122026": (200, _b("sec_bhavdata_full_02122026.csv")),
        }
    )
    arc.ingest("bhavcopy", date(2026, 11, 24))
    arc.ingest("bhavcopy", D)
    arc.ingest("bhavcopy", date(2026, 11, 25))  # 404 -> not_published: unknown, never called a holiday
    assert arc.derived_holidays(date(2026, 11, 1), date(2026, 12, 31)) == [date(2026, 11, 24)]


# --- quality report (QS-DATA-09) -------------------------------------------------------------------------------------


def test_quality_report_counts_statuses_and_lists_unattempted_weekdays(archive):
    arc, _ = archive(
        {
            "sec_bhavdata_full_24112026": (200, _b("sec_bhavdata_full_24112026_stale.csv")),
            "sec_bhavdata_full_02122026": (200, _b("sec_bhavdata_full_02122026.csv")),
        }
    )
    arc.ingest("bhavcopy", date(2026, 11, 24))
    arc.ingest("bhavcopy", D)
    rep = arc.quality_report("bhavcopy", date(2026, 11, 23), date(2026, 12, 2))
    assert rep["counts"] == {"ok": 1, "no_session": 1, "not_published": 0, "error": 0}
    assert date(2026, 11, 23) in rep["not_attempted"] and D not in rep["not_attempted"]
    assert rep["duplicates"] == 0 and rep["violations"] == []


def test_quality_report_flags_rows_that_break_basic_sanity(archive):
    bad = _b("sec_bhavdata_full_02122026.csv").replace(b"TCS, EQ, 02-Dec-2026, 2625.10, 2588.60, 2595.80", b"TCS, EQ, 02-Dec-2026, 2625.10, 2588.60, 2500.00")
    arc, _ = archive({"sec_bhavdata_full_02122026": (200, bad)})
    arc.ingest("bhavcopy", D)
    rep = arc.quality_report("bhavcopy", D, D)
    assert any("TCS" in v for v in rep["violations"])  # high 2500 < close 2522.30


def test_quality_report_flags_participant_totals_that_do_not_balance(archive):
    bad = _b("fao_participant_oi_02122026.csv").replace(b"TOTAL,276709,276709", b"TOTAL,276709,276700")
    arc, _ = archive({"fao_participant_oi_02122026": (200, bad)})
    arc.ingest("participant_oi", D)
    assert arc.quality_report("participant_oi", D, D)["violations"]


# --- CLI ---------------------------------------------------------------------------------------------------------------


def test_cli_nse_fetch_then_report(tmp_path, monkeypatch, capsys):
    import json

    monkeypatch.setenv("ALGOD_NSE_CONTRACTS", "off")  # a 7-row fixture is below the real files' row-count contract

    from algo_dashboard import cli

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    fetcher = FakeFetcher({"sec_bhavdata_full_02122026": (200, _b("sec_bhavdata_full_02122026.csv"))})
    real = cli._nse_archive
    monkeypatch.setattr(cli, "_nse_archive", lambda s: _with(real(s), fetcher))
    cli.main(["nse-fetch", "bhavcopy", "--from", "2026-12-01", "--to", "2026-12-02"])
    assert json.loads(capsys.readouterr().out) == {"bhavcopy": {"not_published": 1, "ok": 1}}
    cli.main(["nse-report", "bhavcopy", "--from", "2026-12-01", "--to", "2026-12-02"])
    assert json.loads(capsys.readouterr().out)["rows"] == 7


def _with(arc, fetcher):
    arc.fetcher, arc.delay_s = fetcher, 0
    return arc


def test_migration_v16_upgrades_a_v15_database_with_data():
    import sqlite3

    from algo_dashboard.db import migrations as m

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    m._ensure_migrations_table(conn)
    for version, name, sql in m.MIGRATIONS:
        if version <= 15:
            conn.executescript(sql)
            conn.execute("INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, 'x')", (version, name))
    conn.execute("INSERT INTO lot_sizes (symbol, effective_from, lot_size) VALUES ('X', '2024-01-01', 10)")
    conn.commit()
    assert 16 in m.apply_migrations(conn)
    assert conn.execute("SELECT lot_size FROM lot_sizes WHERE symbol='X'").fetchone()[0] == 10
    assert conn.execute("SELECT COUNT(*) FROM nse_ingests").fetchone()[0] == 0


def _redated(name: str, old: bytes, new: bytes) -> bytes:
    return _b(name).replace(old, new)


def test_old_day_with_404_for_both_bhavcopy_and_index_close_is_a_holiday(archive):
    # 2025 holidays: NSE answers 404 for both files instead of serving a stale bhavcopy.
    files = {}
    for dd in ("24", "26"):
        files[f"sec_bhavdata_full_{dd}122025"] = (200, _redated("sec_bhavdata_full_02122026.csv", b"02-Dec-2026", f"{dd}-Dec-2025".encode()))
        files[f"ind_close_all_{dd}122025"] = (200, _redated("ind_close_all_02122026.csv", b"02-12-2026", f"{dd}-12-2025".encode()))
    arc, _ = archive(files)
    for dataset in ("bhavcopy", "index_close"):
        arc.ingest_range(dataset, date(2025, 12, 24), date(2025, 12, 26))
    assert arc.derived_holidays(date(2025, 12, 1), date(2025, 12, 31)) == [date(2025, 12, 25)]


def test_404_on_bhavcopy_alone_or_a_recent_day_is_not_a_holiday(archive):
    arc, _ = archive({"ind_close_all_24122025": (200, _b("ind_close_all_02122026.csv"))})
    arc.ingest("bhavcopy", date(2025, 12, 24))  # index_close never fetched -> unknown
    arc.ingest("bhavcopy", date(2026, 12, 1))
    arc.ingest("index_close", date(2026, 12, 1))  # both 404 but only 2 days before the clock (2026-12-03)
    assert arc.derived_holidays(date(2025, 12, 1), date(2026, 12, 31)) == []


def test_t0_series_close_is_not_flagged_as_inconsistent(archive):
    # T+0 rows carry the regular EQ close as CLOSE_PRICE (verified on 2024-03-28 files).
    t0 = b"TCS, T0, 02-Dec-2026, 2625.10, 2500.00, 2501.00, 2500.00, 2501.00, 2522.30, 2500.50, 4, 0.10, 3, 4, 100.00\n"
    arc, _ = archive({"sec_bhavdata_full_02122026": (200, _b("sec_bhavdata_full_02122026.csv") + t0)})
    arc.ingest("bhavcopy", D)
    assert arc.quality_report("bhavcopy", D, D)["violations"] == []


# --- older formats (back-fill as far as NSE goes) ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "day", "symbols"),
    [
        ("fo_secban_02012008.csv", date(2008, 1, 2), {"ARVINDMILL", "ESSAROIL", "HINDOILEXP", "PARSVNATH", "RAJESHEXPO"}),
        ("fo_secban_01042008_nil.csv", date(2008, 4, 1), set()),
        ("fo_secban_04012010_nil.csv", date(2010, 1, 4), set()),
        ("fo_secban_03012011.csv", date(2011, 1, 3), set()),
        ("fo_secban_01012014.csv", date(2014, 1, 1), {"APOLLOTYRE"}),
    ],
)
def test_parse_fo_ban_old_header_formats(name, day, symbols):
    assert set(na.parse_fo_ban(_b(name), day)["symbol"]) == symbols


def test_parse_bhavcopy_from_an_excel_file():
    df = na.parse_bhavcopy(_b("sec_bhavdata_full_08082022.xlsx"), date(2022, 8, 8)).set_index("symbol")
    assert df.loc["20MICRONS", "close"] == 111.15 and df.loc["20MICRONS", "deliv_per"] == 33.89
    assert df.loc["20MICRONS", "series"] == "EQ"


def test_excel_bhavcopy_for_another_date_is_no_session():
    with pytest.raises(na.NoSession):
        na.parse_bhavcopy(_b("sec_bhavdata_full_08082022.xlsx"), date(2022, 8, 9))


def test_parse_legacy_bhavcopy_2015_and_1995():
    new = na.parse_bhavcopy_legacy(_b("cm01JAN2015bhav.csv.zip"), date(2015, 1, 1)).set_index("symbol")
    assert new.loc["RELIANCE", "close"] == 887.9 and new.loc["RELIANCE", "volume"] == 677439
    assert new.loc["RELIANCE", "isin"] == "INE002A01018"
    old = na.parse_bhavcopy_legacy(_b("cm02JAN1995bhav.csv.zip"), date(1995, 1, 2)).set_index("symbol")
    assert old.loc["RELIANCE", "close"] == 341.2 and math.isnan(old.loc["RELIANCE", "trades"])


def test_parse_legacy_bhavcopy_wrong_date_is_no_session():
    with pytest.raises(na.NoSession):
        na.parse_bhavcopy_legacy(_b("cm01JAN2015bhav.csv.zip"), date(2015, 1, 2))


def test_legacy_bhavcopy_url_uses_year_month_folders():
    assert na.url_for("bhavcopy_legacy", date(1995, 1, 2)).endswith("/EQUITIES/1995/JAN/cm02JAN1995bhav.csv.zip")


def test_parse_delivery_mto():
    df = na.parse_delivery_mto(_b("MTO_01012015.DAT"), date(2015, 1, 1)).set_index("symbol")
    assert df.loc["20MICRONS", "deliv_qty"] == 25374 and df.loc["20MICRONS", "deliv_per"] == 67.48
    assert df.loc["20MICRONS", "volume"] == 37604 and df.loc["20MICRONS", "series"] == "EQ"
    with pytest.raises(na.NoSession):
        na.parse_delivery_mto(_b("MTO_01012015.DAT"), date(2015, 1, 2))


def test_legacy_years_holiday_from_two_independent_404s(archive):
    files = {
        f"MTO_{dd}012015": (200, _redated("MTO_01012015.DAT", b"01-JAN-2015", f"{dd}-JAN-2015".encode())) for dd in ("23", "27")
    } | {
        f"ind_close_all_{dd}012015": (200, _redated("ind_close_all_02122026.csv", b"02-12-2026", f"{dd}-01-2015".encode()))
        for dd in ("23", "27")
    }
    arc, _ = archive(files)
    for dataset in ("delivery_mto", "index_close"):
        arc.ingest_range(dataset, date(2015, 1, 23), date(2015, 1, 27))
    assert arc.derived_holidays(date(2015, 1, 1), date(2015, 1, 31)) == [date(2015, 1, 26)]


def test_a_day_with_any_file_present_is_never_a_holiday(archive):
    arc, _ = archive({"MTO_26012015": (200, _b("MTO_01012015.DAT").replace(b"01-JAN-2015", b"26-JAN-2015"))})
    arc.ingest("bhavcopy_legacy", date(2015, 1, 26))
    arc.ingest("index_close", date(2015, 1, 26))
    arc.ingest("delivery_mto", date(2015, 1, 26))
    assert arc.derived_holidays(date(2015, 1, 1), date(2015, 1, 31)) == []


def test_404s_outside_a_datasets_lifetime_do_not_make_holidays(archive):
    # bhavcopy (full) did not exist in 2015; index_close did not answer either -> nothing is known, no holiday.
    arc, _ = archive({"sec_bhavdata_full_02122026": (200, _b("sec_bhavdata_full_02122026.csv"))})
    arc.ingest("bhavcopy", date(2015, 1, 27))
    arc.ingest("participant_oi", date(2015, 1, 27))
    arc.ingest("bhavcopy", D)  # bhavcopy's first stored file is 2026-12-02, so its 2015 404 is outside its lifetime
    assert arc.derived_holidays(date(2015, 1, 1), date(2015, 1, 31)) == []


def test_parse_index_close_2015_slash_dates():
    df = na.parse_index_close(_b("ind_close_all_30042015.csv"), date(2015, 4, 30))
    assert len(df) == 3 and df["close"].notna().all()


@pytest.mark.parametrize(
    ("name", "day"),
    [("fao_participant_oi_16012012.csv", date(2012, 1, 16)), ("fao_participant_oi_15042025.csv", date(2025, 4, 15))],
)
def test_parse_participant_oi_full_month_and_no_space_titles(name, day):
    df = na.parse_participant_oi(_b(name), day)
    assert list(df["client_type"])[-1] == "TOTAL" and "future_stock_short" in df.columns


def test_parse_delivery_mto_2002_layout_without_headers():
    df = na.parse_delivery_mto(_b("MTO_15012002.DAT"), date(2002, 1, 15)).set_index("symbol")
    assert df.loc["ABB", "deliv_qty"] == 6290 and math.isnan(df.loc["ABB", "volume"])
    with pytest.raises(na.NoSession):
        na.parse_delivery_mto(_b("MTO_15012002.DAT"), date(2002, 1, 16))


def test_index_close_with_month_first_date_is_accepted():
    # April 2023 files carry e.g. "04-06-2023" for 6 April.
    df = na.parse_index_close(_b("ind_close_all_06042023_mmdd.csv"), date(2023, 4, 6))
    assert df.loc[0, "close"] == 17557.05


@pytest.mark.parametrize(
    ("name", "day"),
    [
        ("fao_participant_oi_17072014_no_title.csv", date(2014, 7, 17)),  # header row first, no title line
        ("fao_participant_oi_24022014_no_header.csv", date(2014, 2, 24)),  # title, then data rows with no header
        ("fao_participant_oi_03122018_typo.csv", date(2018, 12, 3)),  # "Decemebr 03, 2018"
        ("fao_participant_oi_14112019_no_comma.csv", date(2019, 11, 14)),  # "Nov 14 2019"""
        ("fao_participant_oi_19082024_quoted_year.csv", date(2024, 8, 19)),  # 'Aug 19,"2024"""""', tab in a header
        ("fao_participant_oi_04102017_cr.csv", date(2017, 10, 4)),  # bare CR after the title line
        ("fao_participant_oi_28022020_space_comma.csv", date(2020, 2, 28)),  # "Feb 28 ,2020"
        ("fao_participant_oi_08062021_no_year.csv", date(2021, 6, 8)),  # "Jun 08" (no year)
    ],
)
def test_parse_participant_oi_irregular_layouts(name, day):
    df = na.parse_participant_oi(_b(name), day)
    assert list(df["client_type"]) == ["Client", "DII", "FII", "Pro", "TOTAL"]
    assert {"future_index_long", "future_stock_short", "total_short_contracts"} <= set(df.columns)
    total = df.set_index("client_type").loc["TOTAL"]
    assert total["total_long_contracts"] == total["total_short_contracts"]


def test_parse_participant_oi_irregular_title_still_checks_the_date():
    with pytest.raises(na.NoSession):
        na.parse_participant_oi(_b("fao_participant_oi_03122018_typo.csv"), date(2018, 12, 4))


def test_parse_delivery_mto_title_missing_its_first_letter():
    # 2017-2019 files: "rade Date <30-MAR-2017>" (the T is gone).
    df = na.parse_delivery_mto(_b("MTO_30032017_rade.DAT"), date(2017, 3, 30)).set_index("symbol")
    assert df.loc["20MICRONS", "deliv_qty"] == 17008 and df.loc["20MICRONS", "volume"] == 24653
    with pytest.raises(na.NoSession):
        na.parse_delivery_mto(_b("MTO_30032017_rade.DAT"), date(2017, 3, 31))


def test_parse_legacy_bhavcopy_two_digit_year():
    df = na.parse_bhavcopy_legacy(_b("cm13JUL2020bhav.csv.zip"), date(2020, 7, 13)).set_index("symbol")
    assert df.loc["20MICRONS", "close"] == 33.45


def test_parse_participant_oi_title_without_a_year_still_checks_day_and_month():
    with pytest.raises(na.NoSession):
        na.parse_participant_oi(_b("fao_participant_oi_08062021_no_year.csv"), date(2021, 6, 9))
