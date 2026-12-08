"""M25.7 — the event calendar the gate reads: every row typed, labelled and sourced; 2011 onward complete."""

from __future__ import annotations

from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from algo_dashboard.data.events import load_event_calendar, load_events

SHIPPED = Path(__file__).resolve().parents[2] / "config" / "events.csv"


def test_loader_rejects_a_row_without_a_source(tmp_path):
    p = tmp_path / "events.csv"
    p.write_text("date,type,label,source\n2024-02-01,budget,Interim Union Budget,https://example.org/b\n"
                 "2024-02-08,rbi_policy,RBI policy,\n")
    with pytest.raises(ValueError, match="row 2: .*source"):
        load_event_calendar(p)


@pytest.mark.parametrize("line,msg", [
    ("2024-2-8,rbi_policy,RBI,https://x.org", "date"),
    ("2024-02-08,rates,RBI,https://x.org", "type"),
    ("2024-02-08,rbi_policy,,https://x.org", "label"),
    ("2024-02-08,rbi_policy,RBI,ftp://x.org", "source"),
])
def test_loader_rejects_malformed_rows(tmp_path, line, msg):
    p = tmp_path / "events.csv"
    p.write_text("date,type,label,source\n" + line + "\n")
    with pytest.raises(ValueError, match=msg):
        load_event_calendar(p)


def test_loader_returns_typed_events_and_the_legacy_reader_still_works(tmp_path):
    p = tmp_path / "events.csv"
    p.write_text("date,type,label,source\n2024-06-04,election,Lok Sabha Election Results,https://www.eci.gov.in/x\n")
    ev = load_event_calendar(p)
    assert ev[0].day == date(2024, 6, 4) and ev[0].type == "election" and ev[0].source.startswith("https://")
    assert load_events(p) == {date(2024, 6, 4)}


def test_shipped_calendar_is_complete_from_2011():
    events = load_event_calendar(SHIPPED)  # also proves every row is sourced
    by = Counter((e.day.year, e.type) for e in events)
    for year in range(2011, 2027):
        assert by[(year, "budget")] >= 1, year
        assert by[(year, "rbi_policy")] >= 6, year  # 8 reviews a year until 2013, then bi-monthly (+ off-cycle moves)
    assert {e.day for e in events if e.type == "election"} == {date(2014, 5, 16), date(2019, 5, 23), date(2024, 6, 4)}
    assert date(2025, 10, 1) in {e.day for e in events if e.type == "rbi_policy"}  # not 8 Oct: RBI statement of 1 Oct 2025
