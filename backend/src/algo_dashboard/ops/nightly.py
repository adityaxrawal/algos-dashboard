"""The nightly data job: NSE archive files + the Dhan data sync (`algod data-sync --once`) + NSE price/constituent files,
with a status file.

Mirrors `make data-update` (the evening routine) so a scheduled run and a manual one do the same thing. A failing step
never stops the later ones (each dataset is independent); the run is `failed` if any step failed. The status file
`data/logs/nightly-status.json` is what the dashboard's data-health screen reads.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import IO, Any, Protocol

from ..data.layout import DataLayout
from .launchd import NIGHTLY_NSE_DATASETS

STATUS_FILE = "nightly-status.json"


@dataclass(frozen=True)
class Step:
    name: str
    argv: list[str]


class Runner(Protocol):
    def capture(self, argv: list[str]) -> tuple[int, str]: ...
    def run(self, argv: list[str], log: IO[str]) -> int: ...


class SubprocessRunner:
    def capture(self, argv: list[str]) -> tuple[int, str]:
        p = subprocess.run(argv, capture_output=True, text=True, check=False)
        return p.returncode, p.stdout

    def run(self, argv: list[str], log: IO[str]) -> int:
        log.write(f"$ {' '.join(argv[:6])}{' …' if len(argv) > 6 else ''}\n")
        log.flush()
        return subprocess.run(argv, stdout=log, stderr=subprocess.STDOUT, check=False).returncode


def build_steps(algod: str, today: date) -> list[Step]:
    month_ago = (today - timedelta(days=30)).isoformat()
    return [
        Step("nse-fetch", [algod, "nse-fetch", *NIGHTLY_NSE_DATASETS, "--days", "7"]),
        # M32.18: Dhan bars come from the data sync (the server's code path); a no-op with a note while a server leads
        Step("data-sync", [algod, "data-sync", "--once"]),
        Step("nse-prices", [algod, "nse-prices"]),
        Step("constituents-scan", [algod, "constituents-scan", "--from", month_ago, "--to", today.isoformat()]),
        Step("margins-import", [algod, "margins-import"]),  # M26.6: Dhan's leverage + surveillance sheet
    ]


def _write_status(path: Path, status: dict[str, Any]) -> None:
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(status, indent=2))
    tmp.replace(path)


def run_nightly(
    data_dir: Path,
    algod: str,
    runner: Runner,
    *,
    now: Callable[[], datetime],
    today: date,
) -> dict[str, Any]:
    logs = DataLayout(data_dir).logs()
    logs.mkdir(parents=True, exist_ok=True)
    log_name = f"nightly-{today.isoformat()}.log"
    status: dict[str, Any] = {
        "state": "running", "started_at": now().isoformat(), "ended_at": None, "exit_code": None, "steps": [], "log": log_name,
    }
    path = logs / STATUS_FILE
    _write_status(path, status)

    with (logs / log_name).open("a") as log:
        log.write(f"== nightly {today.isoformat()} started {status['started_at']}\n")
        for step in build_steps(algod, today):
            t0 = now()
            rc = runner.run(step.argv, log)
            status["steps"].append({"name": step.name, "rc": rc, "seconds": round((now() - t0).total_seconds(), 1)})
            _write_status(path, status)
        failed = [s["name"] for s in status["steps"] if s["rc"] != 0]
        log.write(f"== nightly finished; failed steps: {', '.join(failed) or 'none'}\n")
    status.update(state="failed" if failed else "ok", exit_code=1 if failed else 0, ended_at=now().isoformat())
    _write_status(path, status)
    return status
