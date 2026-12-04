"""M17 follow-up — extract index changes from NSE Indices press releases (real texts, trimmed before "About")."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from algo_dashboard.data.constituents import extract_press_release_changes

FIX = Path(__file__).parent / "fixtures" / "nse_samples" / "press_releases"
NAMES = ("Nifty 500", "CNX 500", "S&P CNX 500")


def _x(name: str):
    return extract_press_release_changes((FIX / f"{name}.txt").read_text(), NAMES, source=name)


def test_semi_annual_review_section_gives_all_changes_with_effective_date():
    res = _x("ind_prs22082025")
    removes = {c["symbol"] for c in res.changes if c["action"] == "remove"}
    adds = {c["symbol"] for c in res.changes if c["action"] == "add"}
    assert len(removes) == 18 and len(adds) == 18
    assert {"GNFC", "RAYMOND", "WESTLIFE"} <= removes and {"ABLBL", "ENRIN", "MAHSCOOTER", "PGHH"} <= adds
    assert {c["effective_date"] for c in res.changes} == {date(2025, 9, 30)}
    assert all(c["source"] == "ind_prs22082025" for c in res.changes) and res.review is None


def test_other_index_sections_are_not_read():
    adds = {c["symbol"] for c in _x("ind_prs22082025").changes if c["action"] == "add"}
    assert "HINDZINC" not in adds and "INDIGO" not in adds  # Nifty 100 / Nifty 50 sections


def test_ad_hoc_replacement_on_amalgamation():
    res = _x("ind_prs04102024")
    assert [(c["action"], c["symbol"], c["effective_date"]) for c in res.changes] == [
        ("remove", "IDFC", date(2024, 10, 10)),
        ("add", "EMCURE", date(2024, 10, 10)),
    ]


def test_spin_off_exclusion_and_corporate_action_go_to_review_not_changes():
    for name in ("ind_prs05092023", "ind_prs05072024"):
        res = _x(name)
        assert res.changes == [] and res.review and "Nifty 500" in res.review


def test_index_launch_and_unrelated_index_are_ignored():
    for name in ("ind_prs31052024", "ind_prs01122026"):
        res = _x(name)
        assert res.changes == [] and res.review is None


def test_lettered_sections_are_read():
    res = _x("ind_prs23082024")  # "c) Nifty 500"
    adds = [c for c in res.changes if c["action"] == "add"]
    removes = [c for c in res.changes if c["action"] == "remove"]
    assert adds and len(adds) == len(removes)
    assert {c["effective_date"] for c in res.changes} == {date(2024, 9, 30)}


def test_review_note_shows_headline_and_every_effective_date():
    note = _x("ind_prs05092023").review
    assert note.startswith("Exclusion of Jio Financial Services Limited")
    assert "2023-07-20" in note and "2023-09-07" in note


def test_cli_extract_writes_draft_and_review_files_not_the_change_log(tmp_path, monkeypatch, capsys):
    import csv
    import json
    import shutil

    from algo_dashboard import cli

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    prs = tmp_path / "nse" / "constituents" / "press_releases"
    prs.mkdir(parents=True)
    for name in ("ind_prs04102024", "ind_prs05092023", "ind_prs31052024"):
        shutil.copy(FIX / f"{name}.txt", prs / f"{name}.txt")
    cli.main(["constituents-extract", "nifty500", "--names", "Nifty 500", "CNX 500"])
    out = json.loads(capsys.readouterr().out)
    assert out["changes"] == 2 and out["review"] == 1
    base = tmp_path / "nse" / "constituents" / "nifty500"
    rows = list(csv.DictReader((base / "changes_draft.csv").open()))
    assert [(r["effective_date"], r["symbol"], r["action"], r["source"]) for r in rows] == [
        ("2024-10-10", "IDFC", "remove", "ind_prs04102024.pdf"),
        ("2024-10-10", "EMCURE", "add", "ind_prs04102024.pdf"),
    ]
    assert "ind_prs05092023.pdf" in (base / "review.csv").read_text()
    assert not (base / "changes.csv").exists()


def test_scan_keeps_pdfs_with_text_skips_soft_404s_and_resumes(tmp_path, caplog):
    from algo_dashboard.clock import SimulatedClock
    from algo_dashboard.data.constituents import scan_press_releases

    pdf = (FIX / "ind_prs04102024.pdf").read_bytes()

    class Fetch:
        def __init__(self):
            self.calls: list[str] = []

        def get(self, url):
            self.calls.append(url)
            return 200, (pdf if url.endswith("ind_prs04102024.pdf") else b"<html>not found</html>")

    f = Fetch()
    caplog.set_level("INFO", logger="algo_dashboard.data.constituents")
    res = scan_press_releases(tmp_path, date(2024, 10, 3), date(2024, 10, 5), fetcher=f, clock=SimulatedClock(), delay_s=0)
    assert res == {"scanned": 3, "pdfs": 1, "errors": 0}
    assert (tmp_path / "ind_prs04102024.pdf").read_bytes() == pdf
    assert "IDFC" in (tmp_path / "ind_prs04102024.txt").read_text()
    assert "press release 2024-10-04: pdf" in caplog.text  # progress is visible while it runs
    again = scan_press_releases(tmp_path, date(2024, 10, 3), date(2024, 10, 5), fetcher=f, clock=SimulatedClock(), delay_s=0)
    assert again["scanned"] == 0 and len(f.calls) == 4  # 3 days + the one same-day suffix probe (_1, absent)


def test_rows_whose_company_name_wraps_onto_next_lines_are_kept():
    # 2019–2020 layout: "15", then "Johnson Controls - Hitachi Air Conditioning India", then "Ltd. JCHAC".
    res = _x("ind_prs25022019")
    removes = [c["symbol"] for c in res.changes if c["action"] == "remove"]
    adds = [c["symbol"] for c in res.changes if c["action"] == "add"]
    assert len(removes) == len(adds) == 25 and "JCHAC" in removes and res.review is None


def test_unbalanced_section_is_kept_and_flagged_for_review():
    # Fills a vacancy left by an earlier removal (Yes Bank): one add, no remove.
    # The release itself was voided later (see below), so it is read here under another source name.
    text = (FIX / "ind_prs19032020.txt").read_text()
    res = extract_press_release_changes(text, NAMES, source="unbalanced-sample.pdf")
    assert [(c["action"], c["symbol"]) for c in res.changes] == [("add", "ALKYLAMINE")]
    assert res.review and "1 add" in res.review and "0 remove" in res.review


def test_cli_check_writes_conflicts_for_the_draft(tmp_path, monkeypatch, capsys):
    import csv
    import json

    from algo_dashboard import cli

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    base = tmp_path / "nse" / "constituents" / "nifty500"
    (base / "snapshots").mkdir(parents=True)
    (base / "snapshots" / "2026-12-03.csv").write_text(
        "Company Name,Industry,Symbol,Series,ISIN Code\nA Ltd,X,NEWCO,EQ,INE000000001\n"
    )
    (base / "changes_draft.csv").write_text(
        "effective_date,symbol,action,source,company\n"
        "2024-03-28,OLDCO,add,a.pdf,A\n2024-03-28,B,remove,a.pdf,B\n2020-03-27,NEVER,add,b.pdf,N\n"
    )
    ref = tmp_path / "nse" / "reference"
    ref.mkdir(parents=True)
    (ref / "symbolchange.csv").write_text("NAME OF THE COMPANY,OLD SYMBOL,NEW SYMBOL,EFFECTIVE DATE\nA,OLDCO,NEWCO,01-JAN-2025\n")
    cli.main(["constituents-check", "nifty500"])
    out = json.loads(capsys.readouterr().out)
    assert out["conflicts"] == 1 and out["members_at_start"] == 1
    rows = list(csv.DictReader((base / "conflicts.csv").open()))
    assert [(r["symbol"], r["source"]) for r in rows] == [("NEVER", "b.pdf")]


def test_releases_voided_by_nse_give_no_changes_and_say_why():
    # NSE Indices, 13 May 2020: replacements announced on 18 Feb, 12 Mar and 19 Mar 2020 "shall stand null and void"
    # for every index except NIFTY 50 and NIFTY Bank.
    for name in ("ind_prs12032020", "ind_prs19032020"):
        for source in (name, f"{name}.pdf"):
            res = extract_press_release_changes((FIX / f"{name}.txt").read_text(), NAMES, source=source)
            assert res.changes == [] and res.review and "void" in res.review and "ind_prs13052020" in res.review


def test_voided_release_still_counts_for_the_indices_nse_excepted():
    text = (FIX / "ind_prs12032020.txt").read_text()
    res = extract_press_release_changes(text, ("NIFTY Bank", "Bank Nifty"), source="ind_prs12032020.pdf")
    assert {(c["action"], c["symbol"]) for c in res.changes} == {("remove", "YESBANK"), ("add", "BANDHANBNK")}


def test_a_lettered_heading_ends_the_index_section_above_it():
    # ind_prs12032020: "1) NIFTY Bank" is followed by "B. Replacement in NIFTY50 Value 20 index" (ITC in, IOC out),
    # which has no numbered sub-heading; its rows are not NIFTY Bank's.
    text = (FIX / "ind_prs12032020.txt").read_text()
    res = extract_press_release_changes(text, ("NIFTY Bank",), source="ind_prs12032020.pdf")
    assert "ITC" not in {c["symbol"] for c in res.changes}


class _SuffixFetch:
    """Serves the given file names as PDFs; everything else is the site's soft 404."""

    def __init__(self, pdf: bytes, names: set[str]):
        self.pdf, self.names, self.calls = pdf, names, []

    def get(self, url):
        self.calls.append(url.rsplit("/", 1)[-1])
        return 200, (self.pdf if self.calls[-1] in self.names else b"<html>not found</html>")


def test_scan_fetches_second_and_later_releases_of_the_same_day(tmp_path):
    # NSE names a day's second release ind_prsDDMMYYYY_1.pdf (e.g. the Feb 2022 review is ind_prs24022022_1.pdf).
    from algo_dashboard.clock import SimulatedClock
    from algo_dashboard.data.constituents import scan_press_releases

    pdf = (FIX / "ind_prs04102024.pdf").read_bytes()
    f = _SuffixFetch(pdf, {"ind_prs04102024.pdf", "ind_prs04102024_1.pdf", "ind_prs04102024_2.pdf"})
    res = scan_press_releases(tmp_path, date(2024, 10, 3), date(2024, 10, 5), fetcher=f, clock=SimulatedClock(), delay_s=0)
    assert res["pdfs"] == 3 and res["errors"] == 0
    for name in ("ind_prs04102024", "ind_prs04102024_1", "ind_prs04102024_2"):
        assert (tmp_path / f"{name}.pdf").exists() and (tmp_path / f"{name}.txt").exists()
    assert "ind_prs04102024_3.pdf" in f.calls and "ind_prs04102024_4.pdf" not in f.calls  # stops at the first gap
    assert "ind_prs05102024_1.pdf" not in f.calls and "ind_prs03102024_1.pdf" not in f.calls  # no release, no probe
    n = len(f.calls)
    scan_press_releases(tmp_path, date(2024, 10, 3), date(2024, 10, 5), fetcher=f, clock=SimulatedClock(), delay_s=0)
    assert len(f.calls) == n  # resumes: nothing fetched again


def test_scan_probes_suffixes_for_days_scanned_before_suffixes_were_known(tmp_path):
    from algo_dashboard.clock import SimulatedClock
    from algo_dashboard.data.constituents import scan_press_releases

    pdf = (FIX / "ind_prs04102024.pdf").read_bytes()
    (tmp_path / "ind_prs04102024.pdf").write_bytes(pdf)
    (tmp_path / "scanned.txt").write_text("03102024\n04102024\n05102024\n")  # an older scan: base names only
    f = _SuffixFetch(pdf, {"ind_prs04102024_1.pdf"})
    res = scan_press_releases(tmp_path, date(2024, 10, 3), date(2024, 10, 5), fetcher=f, clock=SimulatedClock(), delay_s=0)
    assert f.calls == ["ind_prs04102024_1.pdf", "ind_prs04102024_2.pdf"] and res["pdfs"] == 1
    assert (tmp_path / "ind_prs04102024_1.txt").exists()


@pytest.mark.parametrize(
    ("name", "effective", "removes", "adds"),
    [
        # "1. S&P CNX 500 Index:" (2011), header split over lines, "with effect from" before "effective from"
        ("ind_prs17032011", date(2011, 3, 24), {"NIRMA"}, {"ORBITCORP"}),
        # "(5) CNX 500 Index" (2013)
        ("ind_prs27082013", date(2013, 9, 27), {"20MICRONS", "JETAIRWAYS", "SPARC"}, {"ESSDEE"}),
        # "4.  CNX 500 index:" (2015)
        ("ind_prs21012015", date(2015, 2, 2), {"GUJRATGAS", "INGVYSYABK"}, {"DYNAMATECH", "MBLINFRA"}),
        # "1) NIFTY 500 Index" (2017)
        ("ind_prs16012017", date(2017, 1, 23), {"DISHMAN", "MFSL", "OCL", "SFCL"}, {"ADVENZYMES", "RBLBANK"}),
    ],
)
def test_older_section_headings_are_read(name, effective, removes, adds):
    res = _x(name)
    got_removes = {c["symbol"] for c in res.changes if c["action"] == "remove"}
    got_adds = {c["symbol"] for c in res.changes if c["action"] == "add"}
    assert removes <= got_removes and adds <= got_adds and len(got_removes) == len(got_adds)
    assert {c["effective_date"] for c in res.changes} == {effective}


@pytest.mark.parametrize("name", ["ind_prs16052008", "ind_prs03032005", "ind_prs23082005", "ind_prs21122009"])
def test_tables_without_a_symbol_column_go_to_review_not_guessed(name):
    # 2008 and earlier: "Sr. No. Company Name" or "Company Name Industry Name"; the last word is not a symbol.
    res = _x(name)
    assert res.changes == [] and res.review and "symbol" in res.review.lower()


def test_a_page_number_between_tables_does_not_swallow_the_included_heading():
    # ind_prs22022016_2 (the Feb 2016 review, a day's second release): page number "12" alone on a line just
    # before "The following scrips are being included:" (trimmed to the Nifty 500 section).
    res = _x("ind_prs22022016_2")
    removes = {c["symbol"] for c in res.changes if c["action"] == "remove"}
    adds = {c["symbol"] for c in res.changes if c["action"] == "add"}
    assert len(removes) == 75 and len(adds) == 76
    assert {"ESABINDIA", "WHEELS"} <= removes and {"8KMILES", "VGUARD", "ZEELEARN"} <= adds


def test_effective_date_without_from_and_from_the_close_date():
    from algo_dashboard.data.constituents import _effective_dates

    # "effective June 21, 2013" (no "from"); the release's garbled tables give no change, never a bogus one
    # ("1 3i Infotech Limited" once ran on into "INDIA INDEX SERVICES & PRODUCTS LIMITED": symbol LIMITED).
    text = (FIX / "ind_prs14062013.txt").read_text()
    assert _effective_dates(text)[0] == date(2013, 6, 21)
    # "with effect from December 7 , 2011" (space before the comma)
    assert _effective_dates((FIX / "ind_prs01122011.txt").read_text())[0] == date(2011, 12, 7)
    assert "LIMITED" not in {c["symbol"] for c in _x("ind_prs14062013").changes}
    # The text layer lost the date after "effective from"; only "(close of March 27, 2014)" is left: next weekday.
    res = _x("ind_prs27022014")
    assert {c["effective_date"] for c in res.changes} == {date(2014, 3, 28)}
    assert {"INNOIND", "NDTV"} <= {c["symbol"] for c in res.changes if c["action"] == "remove"}
    assert {"SONASTEER", "TRIDENT"} <= {c["symbol"] for c in res.changes if c["action"] == "add"}


def test_cli_draft_keeps_one_row_for_a_change_announced_twice(tmp_path, monkeypatch, capsys):
    # NSE repeated whole reviews in later releases (e.g. 16 Feb and 7 Mar 2017): the same change once, first source.
    import csv
    import shutil

    from algo_dashboard import cli

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    prs = tmp_path / "nse" / "constituents" / "press_releases"
    prs.mkdir(parents=True)
    shutil.copy(FIX / "ind_prs04102024.txt", prs / "ind_prs04102024.txt")
    shutil.copy(FIX / "ind_prs04102024.txt", prs / "ind_prs04102024_1.txt")
    cli.main(["constituents-extract", "nifty500", "--names", "Nifty 500"])
    rows = list(csv.DictReader((tmp_path / "nse" / "constituents" / "nifty500" / "changes_draft.csv").open()))
    assert [(r["symbol"], r["source"]) for r in rows] == [("IDFC", "ind_prs04102024.pdf"), ("EMCURE", "ind_prs04102024.pdf")]


def test_tables_printed_after_both_headings_take_the_headings_in_order():
    # ind_prs04022011: "being excluded:", "being included:", then Place/Date, then the two tables.
    res = _x("ind_prs04022011")
    assert {(c["action"], c["symbol"]) for c in res.changes} == {("remove", "HIMACHLFUT"), ("add", "RELMEDIA")}
    assert {c["effective_date"] for c in res.changes} == {date(2011, 2, 8)}
