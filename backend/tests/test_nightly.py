"""Frontend plan F2 — the nightly job also fetches Dhan bars and records what happened (owner decision 2026-12-05)."""

from __future__ import annotations

import json
import plistlib
from datetime import date, datetime, timezone
from pathlib import Path

from algo_dashboard.ops.launchd import NIGHTLY_NSE_DATASETS, build_launchd_plists
from algo_dashboard.ops.nightly import build_steps, run_nightly

TODAY = date(2026, 12, 4)
NOW = datetime(2026, 12, 4, 16, 30, tzinfo=timezone.utc)


class FakeRunner:
    def __init__(self, fail: set[str] | None = None, ids: str = "AAA:1 BBB:2") -> None:
        self.calls: list[list[str]] = []
        self.fail, self.ids = fail or set(), ids

    def capture(self, argv):
        self.calls.append(argv)
        return 0, self.ids

    def run(self, argv, log):
        self.calls.append(argv)
        log.write(f"$ {' '.join(argv)}\n")
        return 1 if any(f in argv for f in self.fail) else 0


def test_steps_mirror_the_evening_routine_and_include_dhan_bars():
    names = [s.name for s in build_steps("algod", TODAY, ["AAA:1", "BBB:2"])]
    assert names == [
        "nse-fetch", "dhan indices daily", "dhan indices 5m", "dhan stocks daily", "dhan stocks 5m", "nse-prices", "constituents-scan",
        "margins-import",
    ]
    assert build_steps("algod", TODAY, [])[-1].argv == ["algod", "margins-import"]
    nse = build_steps("algod", TODAY, [])[0].argv
    assert nse[:2] == ["algod", "nse-fetch"] and set(nse[2:-2]) == set(NIGHTLY_NSE_DATASETS) and nse[-2:] == ["--days", "7"]
    stocks = build_steps("algod", TODAY, ["AAA:1", "BBB:2"])[3].argv
    assert "AAA:1" in stocks and "--timeframe" not in stocks and stocks[stocks.index("--from") + 1] == "2026-11-27"
    five = build_steps("algod", TODAY, ["AAA:1"])[4].argv
    assert five[five.index("--timeframe") + 1] == "5m"


def test_run_writes_status_log_and_exit_code(tmp_path):
    r = FakeRunner()
    st = run_nightly(tmp_path, "algod", r, now=lambda: NOW, today=TODAY)
    assert st["state"] == "ok" and st["exit_code"] == 0 and len(st["steps"]) == 8
    saved = json.loads((tmp_path / "logs" / "nightly-status.json").read_text())
    assert saved["state"] == "ok" and saved["log"] == "nightly-2026-12-04.log"
    assert "nse-fetch" in (tmp_path / "logs" / saved["log"]).read_text()


def test_a_failing_step_does_not_stop_the_rest_and_marks_the_run_failed(tmp_path):
    r = FakeRunner(fail={"nse-prices"})
    st = run_nightly(tmp_path, "algod", r, now=lambda: NOW, today=TODAY)
    assert st["state"] == "failed" and st["exit_code"] == 1
    assert [s["rc"] for s in st["steps"]].count(1) == 1
    assert st["steps"][-1]["name"] == "margins-import"  # ran after the failure


def test_no_dhan_ids_means_the_stock_steps_fail_visibly(tmp_path):
    st = run_nightly(tmp_path, "algod", FakeRunner(ids=""), now=lambda: NOW, today=TODAY)
    by = {s["name"]: s["rc"] for s in st["steps"]}
    assert by["dhan stocks daily"] != 0 and by["dhan stocks 5m"] != 0 and st["state"] == "failed"


def test_status_says_running_while_it_runs(tmp_path):
    seen = []

    class Peek(FakeRunner):
        def run(self, argv, log):
            seen.append(json.loads((tmp_path / "logs" / "nightly-status.json").read_text())["state"])
            return super().run(argv, log)

    run_nightly(tmp_path, "algod", Peek(), now=lambda: NOW, today=TODAY)
    assert set(seen) == {"running"}


def test_launchd_runs_algod_nightly_weekdays_at_22_awake(tmp_path):
    plists = build_launchd_plists(repo_dir=Path.cwd(), logs_dir=tmp_path)
    assert "com.algod.nse-nightly.plist" not in plists  # replaced: one job, not two fetching the same NSE files
    job = plistlib.loads(plists["com.algod.nightly.plist"])
    args = job["ProgramArguments"]
    assert args[0] == "/usr/bin/caffeinate" and args[1] == "-is" and args[-1] == "nightly" and args[-2].endswith("algod")
    assert job["StartCalendarInterval"] == [{"Weekday": wd, "Hour": 22, "Minute": 0} for wd in range(1, 6)]


def test_data_health_cli_exits_zero_when_nothing_is_red_and_one_when_something_is(tmp_path, monkeypatch, capsys):
    import pytest

    from algo_dashboard import cli
    from algo_dashboard.db import Database

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    # Runs on the real clock: keep the holiday-list horizon (M32.10, own tests) out of this exit-code check.
    from datetime import date

    monkeypatch.setattr("algo_dashboard.data.calendar.OFFICIAL_THROUGH", date(9999, 12, 31))
    cli.main(["data-health"])  # empty store: everything "missing", nothing red
    assert "summary: green" in capsys.readouterr().out
    db = Database(tmp_path / "algo.db")
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO nse_ingests (dataset, trade_date, status, rows, sha256, raw_path, error, fetched_at) VALUES ('bhavcopy','2020-01-01','ok',1,'','','','x')"
        )
    with pytest.raises(SystemExit) as e:
        cli.main(["data-health"])
    assert e.value.code == 1 and "red" in capsys.readouterr().out
