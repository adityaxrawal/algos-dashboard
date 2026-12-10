"""macOS launchd plist + caffeinate generator for unattended NSE market-hours operation (Phase 0 Q8)."""

from __future__ import annotations

import plistlib
from pathlib import Path

# Datasets NSE still publishes daily (bhavcopy_legacy ended 2024-07-05). Ban list for tomorrow comes out tonight.
NIGHTLY_NSE_DATASETS = ("bhavcopy", "fo_ban", "participant_oi", "index_close", "delivery_mto")


def build_launchd_plists(
    *,
    repo_dir: Path,
    python_bin: Path | None = None,
    logs_dir: Path | None = None,
) -> dict[str, bytes]:
    """Build Apple Property List XML payloads for `api`, `scheduler`, `caffeinate` and the nightly data job."""
    repo = Path(repo_dir).resolve()
    py = str(python_bin or (repo / ".venv" / "bin" / "python"))
    algod = str(Path(py).parent / "algod")
    logs = Path(logs_dir or (Path.home() / "Library" / "Logs" / "algo-dashboard"))

    api_plist = {
        "Label": "com.algod.api",
        "ProgramArguments": [py, "-m", "uvicorn", "algo_dashboard.api:app", "--host", "127.0.0.1", "--port", "8000"],
        "WorkingDirectory": str(repo),
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(logs / "api.out.log"),
        "StandardErrorPath": str(logs / "api.err.log"),
    }

    # Weekday EOD maintenance at 15:40 IST (cron local wall time on macOS IST host)
    scheduler_plist = {
        "Label": "com.algod.scheduler",
        "ProgramArguments": [algod, "eod-report", "--flush-alerts"],
        "WorkingDirectory": str(repo),
        "StartCalendarInterval": [
            {"Weekday": wd, "Hour": 15, "Minute": 40} for wd in range(1, 6)
        ],
        "StandardOutPath": str(logs / "scheduler.out.log"),
        "StandardErrorPath": str(logs / "scheduler.err.log"),
    }

    # Prevent sleep for 7h (25,200s) starting 08:45 Mon-Fri -> covers 08:45..15:45 IST
    caffeinate_plist = {
        "Label": "com.algod.caffeinate",
        "ProgramArguments": ["/usr/bin/caffeinate", "-dimsu", "-t", "25200"],
        "StartCalendarInterval": [
            {"Weekday": wd, "Hour": 8, "Minute": 45} for wd in range(1, 6)
        ],
        "StandardOutPath": str(logs / "caffeinate.out.log"),
        "StandardErrorPath": str(logs / "caffeinate.err.log"),
    }

    # NSE archive files appear ~18:00-19:30 IST; the nightly job runs at 22:00 IST Mon-Fri: the NSE files plus Dhan daily and
    # 5-minute bars (`algod nightly`, see ops/nightly.py). A 7-day window retries any missed day; stored days are skipped.
    # caffeinate keeps the Mac awake while it runs (the Dhan fetch takes a while).
    nightly_plist = {
        "Label": "com.algod.nightly",
        "ProgramArguments": ["/usr/bin/caffeinate", "-is", algod, "nightly"],
        "WorkingDirectory": str(repo),
        "StartCalendarInterval": [{"Weekday": wd, "Hour": 22, "Minute": 0} for wd in range(1, 6)],
        "StandardOutPath": str(logs / "nightly.out.log"),
        "StandardErrorPath": str(logs / "nightly.err.log"),
    }

    # Fix plan P2-6 (D-2): at 08:00 IST check that last night's run happened and every dataset is fresh; red ones are
    # emailed through the alerts outbox. It cannot report a Mac that is off (accepted in the ADR).
    morning_plist = {
        "Label": "com.algod.morning-check",
        "ProgramArguments": ["/usr/bin/caffeinate", "-is", algod, "data-health", "--alert"],
        "WorkingDirectory": str(repo),
        "StartCalendarInterval": [{"Weekday": wd, "Hour": 8, "Minute": 0} for wd in range(1, 6)],
        "StandardOutPath": str(logs / "morning-check.out.log"),
        "StandardErrorPath": str(logs / "morning-check.err.log"),
    }

    return {
        "com.algod.nightly.plist": plistlib.dumps(nightly_plist),
        "com.algod.morning-check.plist": plistlib.dumps(morning_plist),
        "com.algod.api.plist": plistlib.dumps(api_plist),
        "com.algod.scheduler.plist": plistlib.dumps(scheduler_plist),
        "com.algod.caffeinate.plist": plistlib.dumps(caffeinate_plist),
    }


def install_launchd_plists(
    *,
    repo_dir: Path,
    target_dir: Path | None = None,
    logs_dir: Path | None = None,
) -> list[Path]:
    out_dir = Path(target_dir or (Path.home() / "Library" / "LaunchAgents"))
    out_dir.mkdir(parents=True, exist_ok=True)
    l_dir = Path(logs_dir or (Path.home() / "Library" / "Logs" / "algo-dashboard"))
    l_dir.mkdir(parents=True, exist_ok=True)

    payloads = build_launchd_plists(repo_dir=repo_dir, logs_dir=l_dir)
    written: list[Path] = []
    for name, content in payloads.items():
        path = out_dir / name
        path.write_bytes(content)
        written.append(path)
    return written
