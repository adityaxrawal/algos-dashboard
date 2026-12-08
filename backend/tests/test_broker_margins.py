"""M26.1 — Dhan's public margin sheet: intraday/MTF/T+5 leverage and the ASM/GSM/ESM/SMS surveillance lists.

Fixtures are trimmed copies of the real tabs downloaded 2026-12-08 (note rows above the header, "5 x" / "5x" / "4.55x"
/ "-" spellings, BSE scrip codes, the BSE ASM tab's different column order)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from algo_dashboard.clock import SimulatedClock
from algo_dashboard.data.broker_margins import (
    LEVERAGE_TAB,
    MarginSheetError,
    import_margin_sheet,
    load_snapshot,
    parse_leverage,
    parse_leverage_tab,
    parse_surveillance_tab,
    sheet_tabs,
)

FIX = Path(__file__).parent / "fixtures" / "dhan_margin_sheet"
SHEET = "SHEET"
TAB_FILES = {
    "1663719548": "leverage.csv", "1525483995": "gsm_nse.csv", "627655467": "gsm_bse.csv", "290894275": "asm_nse.csv",
    "1769180848": "asm_bse.csv", "1546662021": "esm_nse.csv", "800812612": "sms_bse.csv",
}


class FakeSheet:
    """Serves the fixture page and tabs; `edit(file, fn)` changes one tab's text for the next import."""

    def __init__(self):
        self.text = {g: (FIX / f).read_text() for g, f in TAB_FILES.items()}
        self.calls: list[str] = []

    def get(self, url: str) -> tuple[int, bytes]:
        self.calls.append(url)
        if "/htmlview" in url:
            return 200, (FIX / "htmlview.html").read_bytes()
        gid = url.rsplit("gid=", 1)[1]
        return 200, self.text[gid].encode()

    def edit(self, gid: str, fn) -> None:
        self.text[gid] = fn(self.text[gid])


def _clock(day: int) -> SimulatedClock:
    return SimulatedClock(datetime(2026, 12, day, 4, 0, tzinfo=UTC))


@pytest.mark.parametrize(("text", "want"), [("5 x", "5"), ("5x", "5"), ("4.55x", "4.55"), ("1 X", "1"), ("-", None), ("", None)])
def test_leverage_strings(text, want):
    assert parse_leverage(text) == (Decimal(want) if want else None)


def test_leverage_garbage_fails_loudly():
    with pytest.raises(MarginSheetError):
        parse_leverage("five")


def test_sheet_tabs_are_found_by_name():
    tabs = sheet_tabs(FakeSheet(), SHEET)
    assert tabs[LEVERAGE_TAB] == "1663719548" and tabs["ASM Scrips (BSE)"] == "1769180848" and len(tabs) == 7


def test_leverage_tab_skips_note_rows_and_reads_the_symbol_from_scrip_name():
    df = parse_leverage_tab((FIX / "leverage.csv").read_text())
    assert len(df) == 11
    are = df[df["symbol"] == "ARE&M"].iloc[0]
    assert are["isin"] == "INE885A01032" and are["intraday"] == Decimal(5) and are["mtf"] == Decimal("3.35") and are["t5"] is None
    kaya = df[df["symbol"] == "KAYA"].iloc[0]
    assert kaya["intraday"] is None and kaya["t5"] == Decimal(1)


def test_a_changed_header_fails_loudly():
    text = (FIX / "leverage.csv").read_text().replace("ISIN No", "ISIN Number")
    with pytest.raises(MarginSheetError, match="ISIN No"):
        parse_leverage_tab(text)


def test_surveillance_tabs_read_nse_symbols_bse_codes_and_the_bse_asm_column_order():
    nse = parse_surveillance_tab((FIX / "asm_nse.csv").read_text(), "ASM Scrips (NSE)")
    assert set(nse["exchange"]) == {"NSE"} and set(nse["list"]) == {"ASM"}
    a2z = nse[nse["symbol"] == "A2ZINFRA"].iloc[0]
    assert a2z["isin"] == "INE619I01012" and a2z["stage"] == "LTASM - I (13)"
    bse = parse_surveillance_tab((FIX / "asm_bse.csv").read_text(), "ASM Scrips (BSE)")
    row = bse.iloc[0]
    assert row["exchange"] == "BSE" and row["symbol"] == "506543" and row["isin"] == "INE468C01017" and row["stage"] == "I"
    sms = parse_surveillance_tab((FIX / "sms_bse.csv").read_text(), "Unsolicited SMS Scrips (BSE)")
    assert sms.iloc[0]["symbol"] == "MOHITIND" and sms.iloc[0]["list"] == "SMS" and sms.iloc[0]["isin"] == ""


def test_import_writes_a_dated_snapshot_and_diffs_against_the_previous_one(tmp_path):
    sheet = FakeSheet()
    first = import_margin_sheet(sheet, SHEET, tmp_path, clock=_clock(8))
    day1 = tmp_path / "reference" / "margins" / "2026-12-08"
    assert (day1 / "leverage.parquet").exists() and (day1 / "surveillance.parquet").exists()
    assert (day1 / "raw" / "leverage-for-intraday-margin.csv").exists()
    assert first.previous is None and first.leverage_rows == 11 and first.surveillance_rows == 6 * 4 - 1  # AAATECH is listed twice in ASM (NSE)

    sheet.edit("1663719548", lambda t: t.replace("1,ARE&M,INE885A01032,5 x", "1,ARE&M,INE885A01032,2 x")
               .replace("4494,KAYA,INE587G01015,-,-,1 x,,\n", ""))
    sheet.edit("290894275", lambda t: t + "5,NEWCO,Newco Limited,INE000000001,STASM - I (11)\n")
    second = import_margin_sheet(sheet, SHEET, tmp_path, clock=_clock(9))
    assert second.previous == "2026-12-08"
    assert second.diff["leverage"]["changed"] == [{"symbol": "ARE&M", "intraday": ["5", "2"]}]
    assert second.diff["leverage"]["removed"] == ["KAYA"] and second.diff["leverage"]["added"] == []
    assert second.diff["surveillance"]["added"] == ["NSE ASM NEWCO"]

    lev, surv, day = load_snapshot(tmp_path)
    assert day.isoformat() == "2026-12-09" and "KAYA" not in set(lev["symbol"]) and "NEWCO" in set(surv["symbol"])


def test_load_snapshot_picks_the_latest_on_or_before_a_date(tmp_path):
    sheet = FakeSheet()
    import_margin_sheet(sheet, SHEET, tmp_path, clock=_clock(8))
    import_margin_sheet(sheet, SHEET, tmp_path, clock=_clock(10))
    from datetime import date

    assert load_snapshot(tmp_path, on_or_before=date(2026, 12, 9))[2] == date(2026, 12, 8)
    assert load_snapshot(tmp_path, on_or_before=date(2026, 12, 7)) is None


def test_a_missing_tab_fails_loudly(tmp_path):
    sheet = FakeSheet()
    sheet.get = lambda url: (200, b"<html>no tabs</html>") if "/htmlview" in url else (200, b"")
    with pytest.raises(MarginSheetError, match="tab"):
        import_margin_sheet(sheet, SHEET, tmp_path, clock=_clock(8))


def test_cli_imports_with_the_sheet_id_from_settings(tmp_path, monkeypatch, capsys):
    import argparse

    from algo_dashboard import cli
    from algo_dashboard.config import Settings

    sheet = FakeSheet()
    monkeypatch.setattr(cli, "_margin_fetcher", lambda: sheet)
    cli.cmd_margins_import(argparse.Namespace(sheet_id=None), Settings(data_dir=tmp_path))
    assert "1zqhM3geRNW_ZzEx62y0W5U2ZlaXxG-NDn0V8sJk5TQ4" in sheet.calls[0]
    out = capsys.readouterr().out
    assert "11 leverage rows" in out and "first snapshot" in out
    assert list((tmp_path / "reports").glob("margins-import-*.json"))


def test_snapshot_is_stored_in_the_db_and_a_same_day_reimport_replaces_it(tmp_path):
    from algo_dashboard.data.broker_margins import save_snapshot_to_db
    from algo_dashboard.db import Database

    db = Database(tmp_path / "algo.db")
    sheet = FakeSheet()
    import_margin_sheet(sheet, SHEET, tmp_path, clock=_clock(8), db=db)
    with db.connection() as conn:
        row = conn.execute("SELECT intraday, mtf, t5 FROM equity_leverage WHERE symbol = 'ARE&M'").fetchone()
        assert tuple(row) == ("5", "3.35", None)
        assert conn.execute("SELECT COUNT(*) FROM surveillance WHERE snapshot_date = '2026-12-08'").fetchone()[0] == 23
    sheet.edit("1663719548", lambda t: t.replace("4494,KAYA,INE587G01015,-,-,1 x,,\n", ""))
    import_margin_sheet(sheet, SHEET, tmp_path, clock=_clock(8), db=db)
    with db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM equity_leverage WHERE snapshot_date = '2026-12-08'").fetchone()[0] == 10
    assert callable(save_snapshot_to_db)
