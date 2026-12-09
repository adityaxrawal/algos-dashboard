"""The nightly data job: NSE archive files + Dhan daily/5-min bars + NSE price/constituent files, with a status file.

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

INDICES = ["NIFTY:13", "BANKNIFTY:25", "INDIAVIX:21"]
STATUS_FILE = "nightly-status.json"


@dataclass(frozen=True)
class Step:
    name: str
    argv: list[str]
    needs_stocks: bool = False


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


def build_steps(algod: str, today: date, stocks: list[str]) -> list[Step]:
    week_ago = (today - timedelta(days=7)).isoformat()
    month_ago = (today - timedelta(days=30)).isoformat()
    idx = ["--segment", "IDX_I", "--instrument", "INDEX"]
    eq = ["--segment", "NSE_EQ", "--instrument", "EQUITY"]

    def hist(symbols: list[str], extra: list[str], tf: list[str]) -> list[str]:
        return [algod, "fetch-history", "--symbols", *symbols, *extra, *tf, "--from", week_ago]

    return [
        Step("nse-fetch", [algod, "nse-fetch", *NIGHTLY_NSE_DATASETS, "--days", "7"]),
        Step("dhan indices daily", hist(INDICES, idx, [])),
        Step("dhan indices 5m", hist(INDICES, idx, ["--timeframe", "5m"])),
        Step("dhan stocks daily", hist(stocks, eq, []), needs_stocks=True),
        Step("dhan stocks 5m", hist(stocks, eq, ["--timeframe", "5m"]), needs_stocks=True),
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
    index: str = "nifty500",
) -> dict[str, Any]:
    logs = DataLayout(data_dir).logs()
    logs.mkdir(parents=True, exist_ok=True)
    log_name = f"nightly-{today.isoformat()}.log"
    status: dict[str, Any] = {
        "state": "running", "started_at": now().isoformat(), "ended_at": None, "exit_code": None, "steps": [], "log": log_name,
    }
    path = logs / STATUS_FILE
    _write_status(path, status)

    rc_ids, out = runner.capture([algod, "dhan-ids", index])
    stocks = out.split() if rc_ids == 0 else []
    with (logs / log_name).open("a") as log:
        log.write(f"== nightly {today.isoformat()} started {status['started_at']} ({len(stocks)} stocks)\n")
        for step in build_steps(algod, today, stocks):
            t0 = now()
            if step.needs_stocks and not stocks:
                rc = 2
                log.write(f"-- {step.name}: no Dhan security ids for {index} (dhan-ids rc={rc_ids}); skipped\n")
            else:
                rc = runner.run(step.argv, log)
            status["steps"].append({"name": step.name, "rc": rc, "seconds": round((now() - t0).total_seconds(), 1)})
            _write_status(path, status)
        failed = [s["name"] for s in status["steps"] if s["rc"] != 0]
        log.write(f"== nightly finished; failed steps: {', '.join(failed) or 'none'}\n")
    status.update(state="failed" if failed else "ok", exit_code=1 if failed else 0, ended_at=now().isoformat())
    _write_status(path, status)
    return status
