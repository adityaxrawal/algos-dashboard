"""Frontend plan F3 — PAR-7: the event calendar (config/events.csv) is editable from Settings, validated and audited.

Owner decision (2026-12-05): UI edits write the CSV directly, with an audit entry.
"""

from __future__ import annotations

import json

import pytest
import requests
import test_backtest_api as _api
from test_backtest_api import _LocalUvicorn

import algo_dashboard.api as api_mod
from algo_dashboard.data.events import load_events
from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.services import events as ev

env = _api.env


def _ev(date="2026-02-01", type="budget", label="Union Budget", source=""):
    return {"date": date, "type": type, "label": label, "source": source}


def test_a_legacy_two_column_file_is_read_with_inferred_types(tmp_path):
    p = tmp_path / "events.csv"
    p.write_text(
        "date,label\n2026-02-01,Union Budget\n2026-02-06,RBI Policy\n2026-03-18,FOMC\n2024-06-04,Lok Sabha Election Results\n2026-05-01,Something else\n"
    )
    types = {i["date"]: i["type"] for i in ev.load(p)}
    assert types == {
        "2026-02-01": "budget",
        "2026-02-06": "rbi_policy",
        "2026-03-18": "fomc",
        "2024-06-04": "election",
        "2026-05-01": "other",
    }


def test_save_writes_sorted_csv_the_strategy_loader_still_reads_and_audits(tmp_path):
    db = Database(tmp_path / "algo.db")
    p = tmp_path / "config" / "events.csv"
    out = ev.save(p, [_ev("2026-02-06", "rbi_policy", "RBI Policy"), _ev()], db)
    assert [i["date"] for i in out] == ["2026-02-01", "2026-02-06"]
    assert p.read_text().splitlines()[0] == "date,type,label,source"
    assert {d.isoformat() for d in load_events(p)} == {
        "2026-02-01",
        "2026-02-06",
    }  # data/events.py unchanged
    with db.connection() as conn:
        row = conn.execute(
            "SELECT * FROM audit_log WHERE action = 'events.update'"
        ).fetchone()
    d = json.loads(row["details_json"])
    assert (
        d["added"] == 2
        and d["removed"] == 0
        and d["rows"] == 2
        and len(d["sha256"]) == 64
    )


def test_audit_counts_added_removed_and_changed(tmp_path):
    db = Database(tmp_path / "algo.db")
    p = tmp_path / "events.csv"
    ev.save(
        p,
        [
            _ev(),
            _ev("2026-02-06", "rbi_policy", "RBI Policy"),
            _ev("2026-03-18", "fomc", "FOMC"),
        ],
        db,
    )
    ev.save(
        p,
        [
            _ev(label="Union Budget 2026"),
            _ev("2026-03-18", "fomc", "FOMC"),
            _ev("2026-04-08", "rbi_policy", "RBI Policy"),
        ],
        db,
    )
    with db.connection() as conn:
        d = json.loads(
            conn.execute(
                "SELECT details_json FROM audit_log WHERE action='events.update' ORDER BY id DESC"
            ).fetchone()[0]
        )
    assert (d["added"], d["removed"], d["changed"]) == (1, 1, 1)


@pytest.mark.parametrize(
    "bad,needle",
    [
        (_ev(date="2026-13-01"), "row 1"),
        (_ev(date="02/01/2026"), "date"),
        (_ev(type="party"), "type"),
        (_ev(label=" "), "label"),
        (_ev(source="javascript:alert(1)"), "source"),
        (_ev(label="x" * 200), "label"),
    ],
)
def test_validation_names_the_row_and_field(tmp_path, bad, needle):
    with pytest.raises(AppError) as e:
        ev.save(tmp_path / "events.csv", [bad], Database(tmp_path / "algo.db"))
    assert e.value.http_status == 400 and needle in e.value.message
    assert not (tmp_path / "events.csv").exists()  # nothing half-written


def test_duplicate_date_and_type_is_rejected_but_two_events_one_day_are_fine(tmp_path):
    db = Database(tmp_path / "algo.db")
    with pytest.raises(AppError, match="duplicate"):
        ev.save(tmp_path / "e.csv", [_ev(), _ev()], db)
    ev.save(tmp_path / "e.csv", [_ev(), _ev(type="other", label="Special session")], db)


def test_parse_csv_import_accepts_legacy_and_new_columns_and_reports_bad_rows(tmp_path):
    items = ev.parse_csv("date,label\n2026-02-01,Union Budget\n")
    assert items == [_ev(source="")]
    items = ev.parse_csv(
        "date,type,label,source\n2026-02-06,rbi_policy,RBI Policy,https://rbi.org.in/x\n"
    )
    assert items[0]["source"] == "https://rbi.org.in/x"
    with pytest.raises(AppError, match="date"):
        ev.parse_csv("label\nUnion Budget\n")


def test_http_get_put_and_import(env):
    (env / "config").mkdir()
    (env / "config" / "events.csv").write_text("date,label\n2026-02-01,Union Budget\n")
    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url + "/api/v1/data/events"
        g = requests.get(base, timeout=5).json()
        assert (
            g["items"][0]["type"] == "budget"
            and "budget" in g["types"]
            and g["used_by"]
        )
        r = requests.put(
            base,
            json={"items": [_ev(), _ev("2026-02-06", "rbi_policy", "RBI Policy")]},
            timeout=5,
        )
        assert r.status_code == 200 and len(r.json()["items"]) == 2
        assert (
            requests.put(
                base, json={"items": [_ev(type="nope")]}, timeout=5
            ).status_code
            == 400
        )
        p = requests.post(
            base + "/parse", json={"csv": "date,label\n2026-03-18,FOMC\n"}, timeout=5
        ).json()
        assert p["items"][0]["type"] == "fomc"
        assert (env / "config" / "events.csv").read_text().count(
            "\n"
        ) == 3  # the import preview wrote nothing
