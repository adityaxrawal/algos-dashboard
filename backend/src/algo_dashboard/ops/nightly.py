"""The nightly data job: NSE archive files + the Dhan data sync (`algod data-sync --once`) + NSE price/constituent files,
with a status file.

Mirrors `make data-update` (the evening routine) so a scheduled run and a manual one do the same thing. A failing step
never stops the later ones (each dataset is independent); the run is `failed` if any step failed. The status file
`data/logs/nightly-status.json` is what the dashboard's data-health screen reads.

Fix plan P2-2 / P2-3: one run at a time (`logs/nightly.lock`; a second run returns `busy` and writes nothing), a run
that died (status still `running`, lock free) is reported as `interrupted` by the next one, each step has a timeout,
and a failed step is retried once 5 minutes later, except for exit 2 (token) and 4 (budget), which would fail again.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import signal
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import IO, Any, Protocol

from ..data.layout import DataLayout
from .data_settings import DataCommandSettings

STATUS_FILE = "nightly-status.json"
PARTIAL_STATUS_FILE = "nightly-partial-status.json"  # P3-5: `--only` runs; never hides a failed or missed scheduled run
LOCK_FILE = "nightly.lock"
TIMEOUT_RC = 124  # what coreutils `timeout` returns
_DEFAULTS = DataCommandSettings()  # P5-5: the values below are the defaults; `.env` overrides apply at run time
STEP_TIMEOUT_S = _DEFAULTS.step_timeout_s
NSE_TIMEOUT_S = _DEFAULTS.nse_timeout_s
SYNC_TIMEOUT_S = _DEFAULTS.sync_timeout_s
CATCH_UP_DAYS = _DEFAULTS.catch_up_days  # P2-5 cap, same as nse-fetch --since-last-ok
TOKEN_HORIZON = timedelta(hours=_DEFAULTS.token_horizon_hours)  # a typical night: NSE files, the sync and the rest
RETRY_WAIT_S = _DEFAULTS.retry_wait_s  # D-11
NO_RETRY = frozenset({2, 4})  # token rejected, budget used up: a retry fails the same way


@dataclass(frozen=True)
class Step:
    name: str
    argv: list[str]
    timeout_s: float = STEP_TIMEOUT_S


class Runner(Protocol):
    def capture(self, argv: list[str]) -> tuple[int, str]: ...
    def run(self, argv: list[str], log: IO[str], timeout_s: float | None = None) -> int: ...


class NightlyBusy(Exception):
    pass


@contextlib.contextmanager
def nightly_lock(logs: Path) -> Iterator[None]:
    """One nightly run at a time; the OS drops the lock if the process dies."""
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / LOCK_FILE).open("a+") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise NightlyBusy("a nightly run is already in progress") from None
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def nightly_running(logs: Path) -> bool:
    """True while some process holds the nightly lock."""
    path = logs / LOCK_FILE
    if not path.exists():
        return False
    with path.open("a+") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return False


class SubprocessRunner:
    def capture(self, argv: list[str]) -> tuple[int, str]:
        p = subprocess.run(argv, capture_output=True, text=True, check=False)
        return p.returncode, p.stdout

    def run(self, argv: list[str], log: IO[str], timeout_s: float | None = None) -> int:
        log.write(f"$ {' '.join(argv[:6])}{' …' if len(argv) > 6 else ''}\n")
        log.flush()
        # Own process group, so a timeout kills the step's children too.
        p = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            return p.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(p.pid, signal.SIGTERM)
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(p.pid, signal.SIGKILL)
                p.wait()
            log.write(f"== step timed out after {timeout_s:.0f}s and was stopped\n")
            log.flush()
            return TIMEOUT_RC


def build_steps(algod: str, today: date, cfg: DataCommandSettings | None = None) -> list[Step]:
    cfg = cfg or DataCommandSettings.load()
    # P2-5: wide enough to catch up after a long outage; stored days cost no request
    window_start = (today - timedelta(days=cfg.catch_up_days)).isoformat()
    return [
        # P2-4: Dhan ids change when a stock moves between EQ and BE; the sync must resolve against today's master
        Step("instruments-eq", [algod, "instruments", "--segment", "NSE_EQ"], cfg.step_timeout_s),
        Step("instruments-fno", [algod, "instruments", "--segment", "NSE_FNO"], cfg.step_timeout_s),
        Step("nse-fetch", [algod, "nse-fetch", *cfg.nse_datasets, "--since-last-ok"], cfg.nse_timeout_s),
        # M32.18: Dhan bars come from the data sync (the server's code path); a no-op with a note while a server leads
        Step("data-sync", [algod, "data-sync", "--once"], cfg.sync_timeout_s),
        # P8-5: only symbols whose inputs changed; the Friday run rechecks everything
        Step("nse-prices", [algod, "nse-prices", *(["--full"] if today.weekday() == 4 else [])], cfg.step_timeout_s),
        Step("constituents-scan", [algod, "constituents-scan", "--from", window_start, "--to", today.isoformat()], cfg.step_timeout_s),
        # a point-in-time universe ends on its build date, so rebuild each to today from the reviewed change log
        # (new releases still change membership only after review; found 2026-12-11, dhan-probe saw no members)
        *(Step(f"universe-{index}", [algod, "constituents-build", index, "--from", start, "--to", today.isoformat()],
               cfg.step_timeout_s)
          for index, _, start in (u.partition(":") for u in cfg.pit_universes)),
        Step("margins-import", [algod, "margins-import"], cfg.step_timeout_s),  # M26.6: Dhan's leverage + surveillance sheet
        # fix plan P8-2 (ADR 0011): after the fetches; hard-links what did not change, so a night costs only what is new
        Step("data-backup", [algod, "backup", "--data"], cfg.nse_timeout_s),
        # fix plan P6-3: read-only; Dhan closes vs NSE's, feeds data-health's `reconciliation` row
        Step("data-reconcile", [algod, "data-reconcile"], cfg.step_timeout_s),
        # fix plan P4-2: read-only; its totals (holes per dataset) become this step's summary in the status file. It
        # reads the whole option cache (D-25), hence the longer timeout
        Step("data-audit", [algod, "data-audit"], cfg.nse_timeout_s),
    ]


SUMMARY_MAX_CHARS = 2000


def summary_from_output(text: str) -> dict[str, Any] | None:
    """P2-8: the last JSON object a step printed (its run summary), or None. Over SUMMARY_MAX_CHARS only its keys."""
    decoder = json.JSONDecoder()
    found = None
    i = text.find("{")
    while i != -1:
        try:
            obj, end = decoder.raw_decode(text, i)
        except ValueError:
            i = text.find("{", i + 1)
            continue
        if isinstance(obj, dict):
            found = obj
        i = text.find("{", end)
    if found is None:
        return None
    if len(json.dumps(found, default=str)) > SUMMARY_MAX_CHARS:
        return {"truncated": True, "keys": list(found)}
    return found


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
    sleep: Callable[[float], None] = time.sleep,
    token_expires_at: datetime | None = None,
    only: list[str] | None = None,
) -> dict[str, Any]:
    """`only` (P3-5, `algod nightly --only`): run just those steps, in the nightly's order, recorded to
    PARTIAL_STATUS_FILE. An unknown step name raises ValueError before anything runs."""
    if only is not None:
        known = [s.name for s in build_steps(algod, today)]
        unknown = sorted(set(only) - set(known))
        if unknown:
            raise ValueError(f"unknown nightly step(s): {', '.join(unknown)} (steps: {', '.join(known)})")
        only = [n for n in known if n in only]
    logs = DataLayout(data_dir).logs()
    try:
        with nightly_lock(logs):
            return _run_locked(logs, algod, runner, now=now, today=today, sleep=sleep, token_expires_at=token_expires_at,
                               only=only)
    except NightlyBusy as exc:
        return {"state": "busy", "note": str(exc), "steps": []}


def _previous_interrupted(path: Path) -> dict[str, Any] | None:
    """A status still `running` while we hold the lock means that run died (killed, crash, power off)."""
    try:
        old = json.loads(path.read_text()) if path.exists() else None
    except (OSError, ValueError):
        return None
    if not old or old.get("state") != "running":
        return None
    return {"state": "interrupted", "started_at": old.get("started_at"), "steps_done": len(old.get("steps") or [])}


def _token_warning(expires_at: datetime | None, start: datetime, cfg: DataCommandSettings | None = None) -> str | None:
    """P2-7: say so at the start when the Dhan token will lapse before a typical run ends, not at the Dhan step."""
    if expires_at is None:
        return None
    if expires_at <= start:
        return f"the Dhan token expired at {expires_at.isoformat()}: the Dhan steps will fail; renew it, then rerun"
    horizon = timedelta(hours=cfg.token_horizon_hours) if cfg else TOKEN_HORIZON
    if expires_at < start + horizon:
        return f"the Dhan token lapses at {expires_at.isoformat()}, during this run: later Dhan requests may fail"
    return None


def _run_locked(logs: Path, algod: str, runner: Runner, *, now: Callable[[], datetime], today: date,
                sleep: Callable[[float], None], token_expires_at: datetime | None = None,
                only: list[str] | None = None) -> dict[str, Any]:
    path = logs / (STATUS_FILE if only is None else PARTIAL_STATUS_FILE)
    previous = _previous_interrupted(path)
    log_name = f"nightly-{today.isoformat()}.log"
    status: dict[str, Any] = {
        "state": "running", "started_at": now().isoformat(), "ended_at": None, "exit_code": None, "steps": [], "log": log_name,
    }
    if previous:
        status["previous"] = previous
    if only is not None:
        status["only"] = only
    cfg = DataCommandSettings.load()
    warning = _token_warning(token_expires_at, now(), cfg)
    status["warnings"] = [warning] if warning else []
    _write_status(path, status)

    log_path = logs / log_name
    with log_path.open("a") as log:
        log.write(f"== nightly {today.isoformat()} started {status['started_at']}\n")
        if warning:
            log.write(f"== warning: {warning}\n")
        if previous:
            log.write(f"== the run started {previous['started_at']} was interrupted after {previous['steps_done']} step(s)\n")
        for step in build_steps(algod, today, cfg):
            if only is not None and step.name not in only:
                continue
            t0 = now()
            log.flush()
            offset = log_path.stat().st_size
            attempts = [runner.run(step.argv, log, timeout_s=step.timeout_s)]
            if attempts[0] != 0 and attempts[0] not in NO_RETRY:
                log.write(f"== {step.name} exited {attempts[0]}; retrying in {cfg.retry_wait_s}s\n")
                log.flush()
                sleep(cfg.retry_wait_s)
                attempts.append(runner.run(step.argv, log, timeout_s=step.timeout_s))
            entry: dict[str, Any] = {"name": step.name, "rc": attempts[-1], "attempts": attempts,
                                     "seconds": round((now() - t0).total_seconds(), 1)}
            log.flush()
            with log_path.open(errors="replace") as fh:
                fh.seek(offset)
                summary = summary_from_output(fh.read())
            if summary is not None:
                entry["summary"] = summary
            status["steps"].append(entry)
            _write_status(path, status)
        failed = [s["name"] for s in status["steps"] if s["rc"] != 0]
        log.write(f"== nightly finished; failed steps: {', '.join(failed) or 'none'}\n")
    status.update(state="failed" if failed else "ok", exit_code=1 if failed else 0, ended_at=now().isoformat())
    _write_status(path, status)
    return status
