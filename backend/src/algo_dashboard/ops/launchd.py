"""macOS launchd plist + caffeinate generator for unattended NSE market-hours operation (Phase 0 Q8)."""

from __future__ import annotations

import plistlib
import shlex
from pathlib import Path

# Datasets NSE still publishes daily (bhavcopy_legacy ended 2024-07-05). Ban list for tomorrow comes out tonight.
NIGHTLY_NSE_DATASETS = ("bhavcopy", "fo_ban", "participant_oi", "index_close", "delivery_mto")


# Login Items (System Settings) show the file name of an agent's program, so each agent runs a launcher named after its job
# (owner 2026-12-11: short `algod-…` names; launchd labels unchanged, the runbook and data health use them).
LAUNCHERS = {
    "com.algod.api": "algod-server",
    "com.algod.caffeinate": "algod-keep-awake",
    "com.algod.nightly": "algod-nightly",
    "com.algod.morning-check": "algod-morning-check",
    "com.algod.scheduler": "algod-eod-report",
}


def _default_bin_dir() -> Path:
    return Path.home() / "Library" / "Application Support" / "algo-dashboard" / "bin"


def launcher_commands(*, repo_dir: Path, python_bin: Path | None = None) -> dict[str, list[str]]:
    """The command each launcher runs (what the agents ran directly before the launchers)."""
    repo = Path(repo_dir).resolve()
    py = str(python_bin or (repo / ".venv" / "bin" / "python"))
    algod = str(Path(py).parent / "algod")
    return {
        "algod-server": [py, "-m", "uvicorn", "algo_dashboard.api:app", "--host", "127.0.0.1", "--port", "8000"],
        # Prevent sleep for 7h (25,200s) starting 08:45 Mon-Fri -> covers 08:45..15:45 IST
        "algod-keep-awake": ["/usr/bin/caffeinate", "-dimsu", "-t", "25200"],
        # NSE archive files appear ~18:00-19:30 IST; the nightly job runs at 22:00 IST Mon-Fri (`algod nightly`, see
        # ops/nightly.py); caffeinate keeps the Mac awake while it runs (the Dhan fetch takes a while).
        "algod-nightly": ["/usr/bin/caffeinate", "-is", algod, "nightly"],
        # Fix plan P2-6 (D-2): at 08:00 IST check that last night's run happened and every dataset is fresh; red ones are
        # emailed through the alerts outbox. It cannot report a Mac that is off (accepted in the ADR).
        "algod-morning-check": ["/usr/bin/caffeinate", "-is", algod, "data-health", "--alert"],
        # Weekday EOD maintenance at 15:40 IST (cron local wall time on macOS IST host)
        "algod-eod-report": [algod, "eod-report", "--flush-alerts"],
    }


def launcher_script(argv: list[str]) -> str:
    return f"#!/bin/sh\n# written by `algod generate-launchd`; edit ops/launchd.py instead\nexec {shlex.join(argv)}\n"


def build_launchd_plists(
    *,
    repo_dir: Path,
    python_bin: Path | None = None,
    logs_dir: Path | None = None,
    bin_dir: Path | None = None,
) -> dict[str, bytes]:
    """Apple Property List XML payloads for `api`, `scheduler`, `caffeinate`, the nightly data job and the morning check;
    each runs its launcher in `bin_dir` (see `LAUNCHERS`)."""
    repo = Path(repo_dir).resolve()
    logs = Path(logs_dir or (Path.home() / "Library" / "Logs" / "algo-dashboard"))
    bins = Path(bin_dir or _default_bin_dir())
    del python_bin  # the launchers hold the commands (launcher_commands)

    def agent(label: str, log: str, **extra) -> bytes:
        return plistlib.dumps({
            "Label": label,
            "ProgramArguments": [str(bins / LAUNCHERS[label])],
            **extra,
            "StandardOutPath": str(logs / f"{log}.out.log"),
            "StandardErrorPath": str(logs / f"{log}.err.log"),
        })

    def weekdays(hour: int, minute: int) -> list[dict[str, int]]:
        return [{"Weekday": wd, "Hour": hour, "Minute": minute} for wd in range(1, 6)]

    return {
        "com.algod.nightly.plist": agent("com.algod.nightly", "nightly", WorkingDirectory=str(repo),
                                         StartCalendarInterval=weekdays(22, 0)),
        "com.algod.morning-check.plist": agent("com.algod.morning-check", "morning-check", WorkingDirectory=str(repo),
                                               StartCalendarInterval=weekdays(8, 0)),
        "com.algod.api.plist": agent("com.algod.api", "api", WorkingDirectory=str(repo), RunAtLoad=True, KeepAlive=True),
        "com.algod.scheduler.plist": agent("com.algod.scheduler", "scheduler", WorkingDirectory=str(repo),
                                           StartCalendarInterval=weekdays(15, 40)),
        "com.algod.caffeinate.plist": agent("com.algod.caffeinate", "caffeinate", StartCalendarInterval=weekdays(8, 45)),
    }


def install_launchd_plists(
    *,
    repo_dir: Path,
    target_dir: Path | None = None,
    logs_dir: Path | None = None,
    bin_dir: Path | None = None,
    python_bin: Path | None = None,
) -> list[Path]:
    """Write the launchers (mode 755) and the agents; returns the agent paths."""
    out_dir = Path(target_dir or (Path.home() / "Library" / "LaunchAgents"))
    out_dir.mkdir(parents=True, exist_ok=True)
    l_dir = Path(logs_dir or (Path.home() / "Library" / "Logs" / "algo-dashboard"))
    l_dir.mkdir(parents=True, exist_ok=True)
    bins = Path(bin_dir or _default_bin_dir())
    bins.mkdir(parents=True, exist_ok=True)

    for name, argv in launcher_commands(repo_dir=repo_dir, python_bin=python_bin).items():
        path = bins / name
        path.write_text(launcher_script(argv))
        path.chmod(0o755)
    payloads = build_launchd_plists(repo_dir=repo_dir, logs_dir=l_dir, bin_dir=bins)
    written: list[Path] = []
    for name, content in payloads.items():
        path = out_dir / name
        path.write_bytes(content)
        written.append(path)
    return written
