"""Fix plan P4-3 — `algod data-status [--json] [--section ...]` (decisions D-18, D-26..D-29).

One schema for `data-health`, `data-report`, `nse-report` and `fno-coverage`, by section: bars, nse, fno, press,
margins, reference (trading and events calendars) and nightly. Always computed in full (D-26); `--section` computes only
that section. Exit 1 when a monitored dataset is red, as `data-health` (D-29). The old commands stay (D-18)."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from algo_dashboard import cli
from algo_dashboard.clock import ReplayClock
from algo_dashboard.data import fno_coverage
from algo_dashboard.data.calendar import NSECalendar
from algo_dashboard.data.nse_archives import IngestResult, NSEArchive
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import Database
from algo_dashboard.services import data_health, data_status

NOW = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)
MAKEFILE = Path(__file__).resolve().parents[2] / "Makefile"


def _fake_fno(cache, ref, underlying, start, end, **kw):
    return {"underlying": underlying, "from": start.isoformat(), "to": end.isoformat(),
            "sessions": {"sessions": 5, "expected": 210, "written": 200, "empty": 6, "not_fetched": 4,
                         "written_pct": 95.24, "incomplete_count": 1, "incomplete_sessions": [{"day": "x"}]},
            "probes": [], "below_threshold": ["probe-a"] if underlying == "NIFTY" else []}


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_clock", lambda: ReplayClock(NOW))
    monkeypatch.setattr(fno_coverage, "coverage_report", _fake_fno)
    monkeypatch.setattr(cli, "_client", lambda s: (_ for _ in ()).throw(AssertionError("data-status made a client")))
    idx = pd.DatetimeIndex(pd.to_datetime(["2026-12-05", "2026-12-08"])).tz_localize("Asia/Kolkata")
    frame = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1}, index=idx)  # 12-05 is a Saturday
    BarStore(tmp_path).save("AAA", frame, "daily", raw=False)
    archive = NSEArchive(tmp_path, Database(tmp_path / "algo.db"), clock=ReplayClock(NOW))
    archive._record(IngestResult("bhavcopy", date(2026, 12, 8), "ok", rows=1))
    archive._record(IngestResult("bhavcopy", date(2026, 12, 9), "error", error="boom"))
    return tmp_path


def _run(capsys, *argv) -> tuple[int, dict]:
    code = 0
    try:
        cli.main(["data-status", "--json", *argv])
    except SystemExit as exc:
        code = exc.code
    return code, json.loads(capsys.readouterr().out)


def test_every_health_row_is_in_exactly_one_section_and_the_summary_is_data_healths(data_dir, capsys):
    _, rep = _run(capsys)
    assert list(rep["sections"]) == list(data_status.SECTIONS)
    ids = [d["id"] for s in rep["sections"].values() for d in s.get("datasets", [])]
    health = data_health.compute(data_dir, Database(data_dir / "algo.db"), NSECalendar(), NOW, token={})
    assert sorted(ids) == sorted(d["id"] for d in health["datasets"]) and len(ids) == len(set(ids))
    assert rep["summary"] == health["summary"]
    assert [d["id"] for d in rep["sections"]["reference"]["datasets"]] == ["calendar", "events", "data_backup"]


def test_bars_section_carries_the_quality_summary(data_dir, capsys):
    _, rep = _run(capsys, "--section", "bars")
    q = rep["sections"]["bars"]["quality"]["daily"]
    assert q["series"] == 1 and q["holiday_bars"] == 1 and q["failed"] == 1 and q["failed_symbols"] == ["AAA"]


def test_nse_section_carries_the_archive_quality_summary(data_dir, capsys):
    _, rep = _run(capsys, "--section", "nse")
    q = rep["sections"]["nse"]["quality"]["bhavcopy"]
    assert q["counts"]["ok"] == 1 and q["errors"] == 1 and q["from"] == "2026-12-08"


def test_fno_section_carries_the_coverage_summary(data_dir, capsys):
    _, rep = _run(capsys, "--section", "fno")
    cov = rep["sections"]["fno"]["coverage"]["NIFTY"]
    assert cov["not_fetched"] == 4 and cov["below_threshold"] == ["probe-a"] and "incomplete_sessions" not in cov


def test_a_section_computes_only_itself(data_dir, capsys, monkeypatch):
    monkeypatch.setattr(BarStore, "quality_report", lambda *a, **k: (_ for _ in ()).throw(AssertionError("bars read")))
    monkeypatch.setattr(fno_coverage, "coverage_report", lambda *a, **k: (_ for _ in ()).throw(AssertionError("fno read")))
    _, rep = _run(capsys, "--section", "nightly")
    assert list(rep["sections"]) == ["nightly"] and "state" in rep["sections"]["nightly"]


def test_exit_1_when_a_monitored_dataset_is_red(data_dir, capsys):
    code, rep = _run(capsys, "--section", "nse")  # bhavcopy has an error in the last 30 days: red
    assert rep["sections"]["nse"]["status"] == "red" and rep["summary"]["red"] == ["bhavcopy"]
    assert code == 1


def test_human_output_has_a_header_per_section(data_dir, capsys):
    with pytest.raises(SystemExit):
        cli.main(["data-status"])
    out = capsys.readouterr().out
    for s in data_status.SECTIONS:
        assert f"== {s}" in out


def test_make_data_check_runs_data_status_in_place_of_the_overlap():
    target = MAKEFILE.read_text().split("\ndata-check:", 1)[1].split("\n\n", 1)[0]
    assert "data-status --full" not in target  # always full (D-26): no flag
    assert "$(ALGOD) data-status" in target
    assert "nse-report" not in target and "$(ALGOD) data-health" not in target
    for kept in ("nse-holidays", "index-close-check", "fut-continuous", "constituents-check"):
        assert kept in target
