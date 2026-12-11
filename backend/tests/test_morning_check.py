"""Fix plan P2-6 (decision D-2): an 08:00 IST launchd job runs `data-health --alert`, and data health turns the nightly
red when the last scheduled run (weekday 22:00 IST) did not happen. Known limit: a dead or offline Mac sends nothing."""

from __future__ import annotations

import json
import plistlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

from algo_dashboard.ops.launchd import build_launchd_plists, launcher_commands
from algo_dashboard.services.data_health import _nightly, _summary

IST = timezone(timedelta(hours=5, minutes=30))
TUE_8AM = datetime(2026, 12, 8, 8, 0, tzinfo=IST)  # the Monday 22:00 run is due


def _home(tmp_path: Path, installed: bool = True) -> Path:
    home = tmp_path / "home"
    agents = home / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    if installed:
        (agents / "com.algod.nightly.plist").write_bytes(b"x")
    return home


def _status(tmp_path, started: datetime, state: str = "ok"):
    logs = tmp_path / "data" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "nightly-status.json").write_text(json.dumps({"state": state, "started_at": started.isoformat(), "steps": []}))


def test_last_nights_ok_run_is_ok(tmp_path):
    _status(tmp_path, datetime(2026, 12, 7, 22, 0, 3, tzinfo=IST))
    assert _nightly(tmp_path / "data", TUE_8AM, _home(tmp_path))["state"] == "ok"


def test_a_run_from_two_nights_ago_is_missed_and_red(tmp_path):
    _status(tmp_path, datetime(2026, 12, 4, 22, 0, 3, tzinfo=IST))  # Friday; Monday's run never happened
    n = _nightly(tmp_path / "data", TUE_8AM, _home(tmp_path))
    assert n["state"] == "missed" and n["missed_run"] == "2026-12-07T22:00:00+05:30"
    assert _summary([], n, {})["red"] == ["nightly"]


def test_no_status_at_all_is_missed_when_installed_before_the_due_run(tmp_path):
    import os

    (tmp_path / "data").mkdir()
    home = _home(tmp_path)
    plist = home / "Library" / "LaunchAgents" / "com.algod.nightly.plist"
    os.utime(plist, (TUE_8AM.timestamp() - 5 * 86400,) * 2)  # installed last week
    assert _nightly(tmp_path / "data", TUE_8AM, home)["state"] == "missed"


def test_a_fresh_install_with_no_run_yet_is_not_missed(tmp_path):
    import os

    (tmp_path / "data").mkdir()
    home = _home(tmp_path)
    plist = home / "Library" / "LaunchAgents" / "com.algod.nightly.plist"
    os.utime(plist, (TUE_8AM.timestamp() - 3600,) * 2)  # installed at 07:00 today
    assert _nightly(tmp_path / "data", TUE_8AM, home)["state"] == "never"


def test_nothing_is_missed_when_the_nightly_is_not_installed(tmp_path):
    (tmp_path / "data").mkdir()
    assert _nightly(tmp_path / "data", TUE_8AM, _home(tmp_path, installed=False))["state"] == "never"


def test_monday_morning_expects_fridays_run(tmp_path):
    _status(tmp_path, datetime(2026, 12, 4, 22, 0, 3, tzinfo=IST))
    mon_8am = datetime(2026, 12, 7, 8, 0, tzinfo=IST)
    assert _nightly(tmp_path / "data", mon_8am, _home(tmp_path))["state"] == "ok"


def test_a_run_due_less_than_two_hours_ago_is_not_missed_yet(tmp_path):
    _status(tmp_path, datetime(2026, 12, 4, 22, 0, 3, tzinfo=IST))
    mon_2330 = datetime(2026, 12, 7, 23, 30, tzinfo=IST)
    assert _nightly(tmp_path / "data", mon_2330, _home(tmp_path))["state"] == "ok"


def test_launchd_has_a_morning_check_at_8_on_weekdays(tmp_path):
    plists = build_launchd_plists(repo_dir=tmp_path, python_bin=tmp_path / "bin" / "python")
    p = plistlib.loads(plists["com.algod.morning-check.plist"])
    assert p["ProgramArguments"][0].endswith("/algod-morning-check")  # the launcher (Login Items name)
    cmd = launcher_commands(repo_dir=tmp_path, python_bin=tmp_path / "bin" / "python")["algod-morning-check"]
    assert cmd == ["/usr/bin/caffeinate", "-is", str(tmp_path / "bin" / "algod"), "data-health", "--alert"]
    assert p["StartCalendarInterval"] == [{"Weekday": wd, "Hour": 8, "Minute": 0} for wd in range(1, 6)]
