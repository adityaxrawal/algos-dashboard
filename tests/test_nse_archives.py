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


def test_old_day_with_404_for_both_bhavcopy_and_index_close_is_a_holiday(archive):
    # 2025 holidays: NSE answers 404 for both files instead of serving a stale bhavcopy.
    arc, _ = archive({})
    arc.ingest("bhavcopy", date(2025, 12, 25))
    arc.ingest("index_close", date(2025, 12, 25))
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
