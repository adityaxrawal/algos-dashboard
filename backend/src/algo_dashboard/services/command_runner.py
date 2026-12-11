"""M33.2 / M33.3: run an allow-listed `algod` command (or a `make` recipe) from the dashboard.

`build_argv` turns validated form fields into argv (no shell, ever). `CommandRunner.start` pre-checks what would make the
command refuse anyway (another run of it, the nightly, the bulk-fetch lock holder, market hours, the Dhan token), then
starts `ops.command_driver` as its own process group with output to `data/logs/ui/<cmd>-<utc>.log`, and tracks it as a
`JobRunner` job of kind `command` (pid, argv and log path live in the job's params: no migration). A monitor thread tails
the log into the job (secrets redacted) and records the exit code and its meaning. Cancel = SIGTERM to the group,
SIGKILL after 20 s. The process does not depend on the server: on the next start `reattach` finds `command` jobs still
marked running and keeps tailing (alive) or reads the result from the driver's exit file (gone; no file = interrupted)."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .. import exit_codes, paths
from ..clock import IST, utc_now
from ..errors import AppError, sanitize_text
from .command_catalog import CommandSpec, Recipe, catalog

logger = logging.getLogger(__name__)

KIND = "command"
TAIL_BYTES = 64 * 1024
KILL_AFTER_S = 20.0
POLL_S = 0.5
MAX_STR = 200
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_INT = re.compile(r"^-?\d{1,12}$")
# No shell ever sees these values; refusing shell metacharacters, quotes and control characters anyway means a value
# can only ever be what it looks like.
_BAD_CHARS = re.compile(r"[\x00-\x1f\x7f;|$`<>\\\"'*?!{}]")
_STEP = re.compile(r"^== step (\d+)/(\d+):")


def _bad(message: str, field: str | None = None, **details: Any) -> AppError:
    return AppError(message, error_code="INVALID_PARAMS", http_status=400,
                    details={**({"field": field} if field else {}), **details})


# ---- M33.2: fields -> argv -----------------------------------------------------------------------------------------

def _one(spec: CommandSpec, f, raw: Any) -> str:
    name = f.name
    if f.kind == "int":
        if isinstance(raw, bool) or not (isinstance(raw, int) or (isinstance(raw, str) and _INT.match(raw.strip()))):
            raise _bad(f"{name} must be a whole number", name)
        v = int(raw)
        if not (f.min <= v <= f.max):
            raise _bad(f"{name} must be between {int(f.min)} and {int(f.max)}", name)
        return str(v)
    if f.kind == "float":
        try:
            v = float(raw) if not isinstance(raw, bool) else math.nan
        except (TypeError, ValueError):
            v = math.nan
        if not math.isfinite(v):
            raise _bad(f"{name} must be a number", name)
        if not (f.min <= v <= f.max):
            raise _bad(f"{name} must be between {f.min:g} and {f.max:g}", name)
        return str(int(v)) if isinstance(raw, int) else repr(v)
    if not isinstance(raw, (str, int)) or isinstance(raw, bool):
        raise _bad(f"{name} must be text", name)
    s = str(raw).strip()
    if f.choices is not None:
        if s not in f.choices:
            raise _bad(f"{name} must be one of {', '.join(f.choices)}", name)
        return s
    if f.kind == "date":
        try:
            ok = bool(_DATE.match(s)) and date.fromisoformat(s) is not None
        except ValueError:
            ok = False
        if not ok:
            raise _bad(f"{name} must be a date YYYY-MM-DD", name)
        return s
    if len(s) > MAX_STR:
        raise _bad(f"{name} is too long (at most {MAX_STR} characters)", name)
    if s.startswith("-"):
        raise _bad(f"{name} must not start with '-'", name)
    if _BAD_CHARS.search(s):
        raise _bad(f"{name} has a character that is not allowed", name)
    if ".." in s:
        raise _bad(f"{name} must not contain '..'", name)
    return s


def _absent(v: Any) -> bool:
    return v is None or v is False or v == "" or v == []


def build_argv(spec: CommandSpec, fields: dict[str, Any] | None) -> list[str]:
    """`[command, *positionals, *options]`, each value one element. Unknown fields, wrong types, out-of-range numbers,
    bad dates, values outside `choices`, and values that start with '-' or hold shell or control characters are
    refused (400 INVALID_PARAMS) before anything runs."""
    fields = dict(fields or {})
    known = {f.name: f for f in spec.args}
    unknown = sorted(set(fields) - set(known))
    if unknown:
        raise _bad(f"unknown field(s) for {spec.name}: {', '.join(unknown)}", unknown[0])
    pos: list[str] = []
    opts: list[str] = []
    for f in spec.args:
        raw = fields.get(f.name)
        if _absent(raw):
            if f.required:
                raise _bad(f"{f.name} is required", f.name)
            continue
        if f.kind == "bool":
            if raw is not True:
                raise _bad(f"{f.name} must be true or false", f.name)
            opts.append(f.flag or "")
            continue
        if f.multiple:
            values = [_one(spec, f, v) for v in (raw if isinstance(raw, list) else [raw]) if not _absent(v)]
            if not values:
                if f.required:
                    raise _bad(f"{f.name} is required", f.name)
                continue
        else:
            if isinstance(raw, list):
                raise _bad(f"{f.name} takes one value", f.name)
            values = [_one(spec, f, raw)]
        if f.flag is None:
            pos += values
        else:
            opts += [f.flag, *values]
    return [spec.name, *pos, *opts]


def preview(argv: list[str]) -> str:
    return shlex.join(["algod", *argv])


def recipe_steps(recipe: Recipe, today: date, data_dir: Path) -> list[list[str]]:
    """The recipe's argv per step, `{today}` / `{tomorrow}` filled in, `when_file` steps dropped when the file is
    missing. Every step goes through `build_argv`."""
    sub = {"{today}": today.isoformat(), "{tomorrow}": (today + timedelta(days=1)).isoformat()}

    def fill(v: Any) -> Any:
        if isinstance(v, list):
            return [fill(x) for x in v]
        return sub.get(v, v) if isinstance(v, str) else v

    cat = catalog()
    out = []
    for step in recipe.steps:
        if step.when_file and not (data_dir / step.when_file).exists():
            continue
        out.append(build_argv(cat[step.command], {k: fill(v) for k, v in step.fields.items()}))
    return out


# ---- M33.3: the runner --------------------------------------------------------------------------------------------

def default_algod() -> list[str]:
    """`ALGOD_COMMAND` (shlex-split; the e2e stack points it at the fake) or the venv's `algod` beside this Python."""
    env = os.environ.get("ALGOD_COMMAND")
    if env:
        return shlex.split(env)
    sibling = Path(sys.executable).parent / "algod"
    return [str(sibling if sibling.exists() else "algod")]


DRIVER = "algo_dashboard.ops.command_driver"


def _command_line(pid: int) -> str | None:
    try:
        out = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=5,
                             check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def _alive(pid: int, plan: str | Path | None = None) -> bool:
    """The run's driver is still running. With `plan`, the process must also be the driver of that plan: after a reboot
    the old pid can belong to an unrelated process that leads its own group, and that one must never be taken for the
    run (nor signalled on cancel)."""
    try:
        os.kill(pid, 0)
        if os.getpgid(pid) != pid:  # we start every run as its own group leader
            return False
    except (ProcessLookupError, PermissionError):
        return False
    if plan is None:
        return True
    cmd = _command_line(pid)
    return cmd is not None and DRIVER in cmd and str(plan) in cmd


def _plan_of(params: dict[str, Any]) -> str:
    return params.get("plan") or str(Path(params["log"]).with_suffix(".plan.json"))


def _killpg(pid: int, sig: int) -> None:
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def read_tail(log: Path, offset: int | None = None, limit: int = TAIL_BYTES) -> dict[str, Any]:
    """At most `limit` bytes of the log: from `offset`, or the last `limit` bytes. Secrets are redacted."""
    try:
        size = log.stat().st_size
    except OSError:
        return {"offset": 0, "next_offset": 0, "size": 0, "truncated": False, "text": ""}
    start = max(0, size - limit) if offset is None else max(0, min(int(offset), size))
    with log.open("rb") as fh:
        fh.seek(start)
        raw = fh.read(limit)
    text = sanitize_text(raw.decode("utf-8", errors="replace"), max_len=len(raw) + 64)
    return {"offset": start, "next_offset": start + len(raw), "size": size, "truncated": offset is None and start > 0,
            "text": text}


RUN_FILES_KEEP_DAYS = 90  # as the log archives (`ops.backup.rotate_old_logs`)


def prune_run_files(ui_dir: Path, *, max_age_days: int = RUN_FILES_KEEP_DAYS, now: float | None = None) -> dict:
    """Delete dashboard runs' files in `data/logs/ui` (`<cmd>-<utc>.log`, `.plan.json`, `.exit.json`) once every file of
    the run is older than `max_age_days`: a run still writing its log keeps its old plan. Not compressed, so the console
    can show any run it still lists. Daily maintenance calls it."""
    ui_dir = Path(ui_dir)
    if not ui_dir.is_dir():
        return {"deleted_runs": 0}
    cutoff = (time.time() if now is None else now) - max_age_days * 86400
    runs: dict[str, list[Path]] = {}
    for f in ui_dir.iterdir():
        if f.is_file() and not f.name.startswith("."):
            runs.setdefault(f.name.split(".", 1)[0], []).append(f)
    deleted = 0
    for files in runs.values():
        if all(f.stat().st_mtime < cutoff for f in files):
            for f in files:
                f.unlink(missing_ok=True)
            deleted += 1
    return {"deleted_runs": deleted}


def _summary(text: str) -> dict[str, int] | None:
    from ..cli.job import uniform_summary
    from ..ops.nightly import summary_from_output

    raw = summary_from_output(text)
    return uniform_summary(raw) if raw else None


class CommandRunner:
    def __init__(self, jobs_fn: Callable[[], Any], data_dir_fn: Callable[[], Path], *,
                 algod_fn: Callable[[], list[str]] = default_algod, now_fn: Callable[[], datetime] = utc_now,
                 market_open_fn: Callable[[], bool] | None = None, token_fn: Callable[[], dict[str, Any]] | None = None,
                 db_fn: Callable[[], Any] | None = None, kill_after_s: float = KILL_AFTER_S, poll_s: float = POLL_S):
        self._jobs_fn, self._data_dir_fn, self._algod_fn, self._now = jobs_fn, data_dir_fn, algod_fn, now_fn
        self._market_open_fn = market_open_fn or self._market_open
        self._token_fn = token_fn or self._token
        self._db_fn = db_fn
        self.kill_after_s, self.poll_s = kill_after_s, poll_s
        self._lock = threading.Lock()
        self._threads: dict[str, threading.Thread] = {}

    # -- environment facts (overridable in tests) --

    def _market_open(self) -> bool:
        from .market_session import session_for

        now = self._now()
        return session_for(now.astimezone(IST).date(), now)["state"] == "OPEN"

    def _token(self) -> dict[str, Any]:
        from ..config import Settings
        from ..data.token_expiry import token_facts

        return token_facts(Settings.load().dhan_access_token, self._now())

    def _db(self):
        if self._db_fn is not None:
            return self._db_fn()
        from ..db import Database

        return Database(self._data_dir_fn() / "algo.db")

    def logs_dir(self) -> Path:
        from ..data.layout import DataLayout

        return DataLayout(self._data_dir_fn()).logs()

    # -- state --

    def active(self) -> dict[str, str]:
        """command / recipe name -> job id of its UI run that is still running."""
        out = {}
        with self._db().connection() as conn:
            rows = conn.execute("SELECT job_id, params_json FROM jobs WHERE job_type = ? AND status IN ('queued', "
                                "'running')", (KIND,)).fetchall()
        for r in rows:
            p = json.loads(r["params_json"] or "{}")
            out[p.get("command", "")] = r["job_id"]
        return out

    def dashboard_bulk_holder(self) -> str | None:
        """A dashboard run that will take the Dhan bulk-fetch lock (a bulk command, or a recipe with one, not a dry run),
        named as the holder. Its process may not have taken `bulk-fetch.lock` yet, so the file alone would say free."""
        cat = catalog()
        with self._db().connection() as conn:
            rows = conn.execute("SELECT job_id, params_json FROM jobs WHERE job_type = ? AND status IN ('queued', "
                                "'running') ORDER BY created_at", (KIND,)).fetchall()
        for r in rows:
            p = json.loads(r["params_json"] or "{}")
            for argv in p.get("argv") or []:
                spec = cat.get(argv[0]) if argv else None
                if spec is not None and spec.lock == "bulk" and "--dry-run" not in argv:
                    return f"{p.get('command')} (dashboard run {r['job_id']})"
        return None

    def _bulk_holder(self, logs: Path) -> str | None:
        from ..data.locks import bulk_lock_holder

        return bulk_lock_holder(logs) or self.dashboard_bulk_holder()

    def context(self) -> dict[str, Any]:
        """What the pre-checks look at, for the COMMANDS screen."""
        from ..ops.nightly import nightly_running

        logs = self.logs_dir()
        tok = self._token_fn()
        return {"market_open": self._market_open_fn(), "nightly_running": nightly_running(logs),
                "bulk_lock_holder": self._bulk_holder(logs), "token": tok, "active": self.active()}

    # -- pre-checks --

    def precheck(self, name: str, specs: list[tuple[CommandSpec, dict[str, Any]]]) -> None:
        from ..ops.nightly import nightly_running

        active = self.active()
        if name in active:
            raise AppError(f"{name} is already running from the dashboard (run {active[name]})", error_code="CONFLICT",
                           http_status=409, details={"reason": "already_running", "job_id": active[name]})
        logs = self.logs_dir()
        writes = [(s, f) for s, f in specs if not f.get("dry_run")]
        if any(not s.read_only for s, _ in writes) and nightly_running(logs):
            raise AppError("the nightly run is in progress; wait for it to finish (read-only checks may run now)",
                           error_code="CONFLICT", http_status=409, details={"reason": "nightly_running"})
        if any(s.lock == "bulk" for s, _ in writes) and (holder := self._bulk_holder(logs)):
            raise AppError(f"{holder} holds the Dhan bulk-fetch lock; wait for it to finish", error_code="CONFLICT",
                           http_status=409, details={"reason": "bulk_lock", "holder": holder})
        if any(s.needs_market(f) and not f.get("force") for s, f in specs) and not self._market_open_fn():
            raise AppError(f"{name} samples live prices: the market is closed (tick 'force' to run it anyway)",
                           error_code="PRECONDITION_FAILED", http_status=412, details={"reason": "market_closed"})
        if any(s.needs_token for s, _ in specs):
            tok = self._token_fn()
            if not tok.get("configured"):
                raise AppError("no Dhan token is configured (Settings → Broker)", error_code="PRECONDITION_FAILED",
                               http_status=412, details={"reason": "token_missing"})
            if tok.get("valid") is False:
                raise AppError("the Dhan token has expired: renew it, then run again", error_code="PRECONDITION_FAILED",
                               http_status=412, details={"reason": "token_expired"})

    @staticmethod
    def _confirm(name: str, risky: bool, confirm: str | None) -> None:
        if risky and (confirm or "").strip() != name:
            raise AppError(f"{name} changes stored data: type its name to confirm", error_code="INVALID_PARAMS",
                           http_status=400, details={"reason": "confirm_required", "field": "confirm"})

    # -- start --

    def start(self, name: str, fields: dict[str, Any] | None, *, confirm: str | None = None) -> dict[str, Any]:
        spec = catalog().get(name)
        if spec is None:
            raise AppError(f"unknown data command {name!r}", error_code="NOT_FOUND", http_status=404)
        fields = dict(fields or {})
        argv = build_argv(spec, fields)
        risky = spec.is_risky(fields)
        self._confirm(name, risky, confirm)
        with self._lock:
            self.precheck(name, [(spec, fields)])
            return self._launch(name, [argv], {"recipe": False, "fields": fields, "risky": risky})

    def start_recipe(self, recipe: Recipe, *, confirm: str | None = None) -> dict[str, Any]:
        steps = recipe_steps(recipe, self._now().astimezone(IST).date(), self._data_dir_fn())
        cat = catalog()
        specs = [(cat[a[0]], {}) for a in steps]
        risky = recipe.to_dict()["risky"]
        self._confirm(recipe.name, risky, confirm)
        report = None
        if recipe.report:
            from ..data.layout import DataLayout

            name = recipe.report.replace("{today}", self._now().astimezone(IST).date().isoformat())
            report = str(DataLayout(self._data_dir_fn()).reports() / name)
        with self._lock:
            self.precheck(recipe.name, specs)
            return self._launch(recipe.name, steps, {"recipe": True, "risky": risky}, report=report)

    def _launch(self, name: str, steps: list[list[str]], extra: dict[str, Any], *, report: str | None = None) -> dict:
        prefix = self._algod_fn()
        ui = self.logs_dir() / "ui"
        ui.mkdir(parents=True, exist_ok=True)
        stamp = self._now().strftime("%Y%m%dT%H%M%S%fZ")
        log = ui / f"{name}-{stamp}.log"
        plan_file, exit_file = log.with_suffix(".plan.json"), log.with_suffix(".exit.json")
        plan_file.write_text(json.dumps({"steps": [prefix + a for a in steps], "prefix_len": len(prefix),
                                         "log": str(log), "exit_file": str(exit_file), "report": report}))
        env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        with log.open("ab") as fh:
            proc = subprocess.Popen(
                [sys.executable, "-m", DRIVER, str(plan_file)], stdin=subprocess.DEVNULL,
                stdout=fh, stderr=subprocess.STDOUT, start_new_session=True, cwd=str(paths.REPO_ROOT), env=env)
        params = {"command": name, "argv": steps, "preview": [preview(a) for a in steps], "pid": proc.pid,
                  "log": str(log), "plan": str(plan_file), "exit_file": str(exit_file), "started_by": "dashboard",
                  **extra}
        jobs = self._jobs_fn()
        rec = jobs.track(KIND, params)
        jobs.append_log(rec, [f"started: {p}" for p in params["preview"]], progress=1)
        self._watch(rec, proc=proc, pid=proc.pid, log=log, exit_file=exit_file, pos=0, plan=str(plan_file))
        if extra.get("risky"):
            self._audit(name, rec.job_id, params)
        return self.payload(rec.job_id) or rec.to_dict()

    def _audit(self, name: str, job_id: str, params: dict[str, Any]) -> None:
        from ..db.repository import StateRepository

        try:
            StateRepository(self._db()).record_audit(actor="dashboard", action="data_command.run", target=name,
                                                     details={"job_id": job_id, "argv": params["argv"]})
        except Exception:
            logger.exception("could not audit data command %s", name)

    # -- monitor --

    def _watch(self, rec, *, proc, pid: int, log: Path, exit_file: Path, pos: int, plan: str | None = None) -> None:
        t = threading.Thread(target=self._monitor, args=(rec, proc, pid, log, exit_file, pos, plan), daemon=True,
                             name=f"algod-cmd-{rec.job_id}")
        self._threads[rec.job_id] = t
        t.start()

    def join(self, job_id: str, timeout: float | None = None) -> None:
        t = self._threads.get(job_id)
        if t is not None:
            t.join(timeout)

    def _pump(self, rec, log: Path, pos: int, buf: str) -> tuple[int, str]:
        jobs = self._jobs_fn()
        try:
            size = log.stat().st_size
        except OSError:
            return pos, buf
        if size <= pos:
            return pos, buf
        lines: list[str] = []
        if size - pos > TAIL_BYTES:
            lines.append(f"… {size - pos - TAIL_BYTES} bytes skipped (full log: {log.name})")
            pos, buf = size - TAIL_BYTES, ""
        with log.open("rb") as fh:
            fh.seek(pos)
            chunk = fh.read(size - pos)
        pos += len(chunk)
        *done, buf = (buf + chunk.decode("utf-8", errors="replace")).split("\n")
        progress = None
        for line in done:
            line = sanitize_text(line.rstrip("\r"), max_len=1000)
            if m := _STEP.match(line):
                i, n = int(m.group(1)), int(m.group(2))
                progress = max(1, min(99, int((i - 1) * 100 / n)))
            lines.append(line)
        jobs.append_log(rec, lines, progress=progress)
        return pos, buf

    def _monitor(self, rec, proc, pid: int, log: Path, exit_file: Path, pos: int, plan: str | None = None) -> None:
        buf = ""
        term_at: float | None = None
        jobs = self._jobs_fn()
        try:
            while True:
                alive = proc.poll() is None if proc is not None else _alive(pid, plan)
                pos, buf = self._pump(rec, log, pos, buf)
                if not alive:
                    break
                if rec.cancel_event.is_set():
                    if term_at is None:
                        _killpg(pid, signal.SIGTERM)
                        term_at = time.monotonic()
                        jobs.append_log(rec, ["cancel: SIGTERM sent to the run's process group"])
                    elif time.monotonic() - term_at > self.kill_after_s:
                        _killpg(pid, signal.SIGKILL)
                        jobs.append_log(rec, [f"cancel: still running after {self.kill_after_s:.0f} s, SIGKILL sent"])
                        term_at = math.inf
                time.sleep(self.poll_s)
            pos, buf = self._pump(rec, log, pos, buf + "\n" if buf else buf)
            self._settle(rec, proc, log, exit_file)
        except Exception:  # never leave a job running because the monitor broke
            logger.exception("command monitor for %s failed", rec.job_id)
            jobs.finish(rec, "failed", error="the dashboard lost track of this run; see its log")
        finally:
            self._threads.pop(rec.job_id, None)

    def _settle(self, rec, proc, log: Path, exit_file: Path) -> None:
        jobs = self._jobs_fn()
        info: dict[str, Any] = {}
        if exit_file.exists():
            try:
                info = json.loads(exit_file.read_text())
            except (OSError, ValueError):
                info = {}
        code = info.get("exit_code")
        if code is None and proc is not None and proc.returncode is not None and proc.returncode >= 0:
            code = proc.returncode
        tail = read_tail(log)["text"]
        result = {"exit_code": code, "meaning": exit_codes.meaning(code), "summary": _summary(tail),
                  "steps": info.get("steps")}
        if rec.cancel_event.is_set() and not info:
            status, error = "cancelled", "cancelled from the dashboard"
            result["meaning"] = "cancelled"
        elif code is None:
            status, error = "interrupted", ("the run ended without reporting (stopped outside the dashboard, or the " \
                                           "Mac restarted); run it again to resume")
        elif code == 0:
            status, error = "completed", None
        else:
            status, error = "failed", f"exit {code}: {exit_codes.meaning(code)}"
        jobs.append_log(rec, [f"exit {code if code is not None else '—'}: {result['meaning']}"])
        jobs.finish(rec, status, result=result, error=error)

    # -- cancel / re-attach --

    def cancel(self, job_id: str) -> dict[str, Any]:
        jobs = self._jobs_fn()
        rec = jobs.get_record(job_id)
        if rec is None or rec.kind != KIND:
            if self.payload(job_id) is None:
                raise AppError("run not found", error_code="NOT_FOUND", http_status=404)
            raise AppError("this run has finished", error_code="CONFLICT", http_status=409)
        if rec.status not in ("queued", "running"):
            raise AppError("this run has finished", error_code="CONFLICT", http_status=409)
        jobs.request_cancel(job_id)
        return self.payload(job_id) or rec.to_dict()

    def reattach(self) -> int:
        """Boot: every `command` job still marked running gets a monitor again (it reads the exit file once the
        process is gone; already gone = settled now). Returns how many were found."""
        jobs = self._jobs_fn()
        with self._db().connection() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT job_id, params_json, created_at FROM jobs WHERE job_type = ? AND status IN ('queued', "
                "'running')", (KIND,))]
        for r in rows:
            if jobs.get_record(r["job_id"]) is not None:
                continue
            params = json.loads(r["params_json"] or "{}")
            rec = jobs.track(KIND, params, job_id=r["job_id"], created_at=r["created_at"])
            log, exit_file, pid = Path(params["log"]), Path(params["exit_file"]), int(params["pid"])
            plan = _plan_of(params)
            alive = _alive(pid, plan)
            jobs.append_log(rec, [f"re-attached after a server restart (process {'running' if alive else 'gone'})"])
            try:
                start = max(0, log.stat().st_size - TAIL_BYTES)
            except OSError:
                start = 0
            self._watch(rec, proc=None, pid=pid, log=log, exit_file=exit_file, pos=start, plan=plan)
        return len(rows)

    # -- read --

    def payload(self, job_id: str, *, offset: int | None = None, with_log: bool = False) -> dict[str, Any] | None:
        with self._db().connection() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ? AND job_type = ?", (job_id, KIND)).fetchone()
        live = self._jobs_fn().get_record(job_id)
        if row is None and live is None:
            return None
        return self._row_payload(dict(row) if row else None, live, offset=offset, with_log=with_log)

    def _row_payload(self, row: dict | None, live, *, offset: int | None = None, with_log: bool = False) -> dict:
        params = live.params if live is not None else json.loads(row["params_json"] or "{}")
        result = live.result if live is not None else (json.loads(row["result_json"]) if row and row["result_json"]
                                                       else None)
        out = {
            "job_id": live.job_id if live is not None else row["job_id"],
            "command": params.get("command"), "recipe": bool(params.get("recipe")), "argv": params.get("argv"),
            "preview": params.get("preview"), "fields": params.get("fields"), "risky": bool(params.get("risky")),
            "status": live.status if live is not None else row["status"],
            "progress": live.progress if live is not None else int(row["progress_pct"] or 0),
            "created_at": live.created_at if live is not None else row["created_at"],
            "finished_at": live.finished_at if live is not None else (
                row["updated_at"] if row["status"] not in ("queued", "running") else None),
            "error": live.error if live is not None else row["error"],
            "cancel_requested": bool(live is not None and live.cancel_event.is_set()),
            "exit_code": (result or {}).get("exit_code"), "meaning": (result or {}).get("meaning"),
            "summary": (result or {}).get("summary"), "steps": (result or {}).get("steps"),
            "log_file": Path(params.get("log", "")).name or None, "pid": params.get("pid"),
        }
        if with_log and params.get("log"):
            out["log"] = read_tail(Path(params["log"]), offset)
        return out

    def history(self, *, command: str | None = None, status: str | None = None, limit: int = 50) -> list[dict]:
        sql = "SELECT * FROM jobs WHERE job_type = ?"
        args: list[Any] = [KIND]
        if status:
            sql += " AND status = ?"
            args.append(status)
        sql += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit if not command else 500)
        with self._db().connection() as conn:
            rows = [dict(r) for r in conn.execute(sql, args)]
        jobs = self._jobs_fn()
        out = []
        for r in rows:
            p = self._row_payload(r, jobs.get_record(r["job_id"]))
            if command and p["command"] != command:
                continue
            out.append(p)
        out = out[:limit]
        self._join_ledger(out)
        return out

    def _join_ledger(self, runs: list[dict]) -> None:
        """Each finished step's `data_runs` row (same pid, started after the job) -> its counters."""
        pids = {s["pid"] for r in runs for s in (r.get("steps") or []) if s.get("pid")}
        if not pids:
            for r in runs:
                r["ledger"] = []
            return
        marks = ",".join("?" * len(pids))
        with self._db().connection() as conn:
            rows = [dict(x) for x in conn.execute(
                f"SELECT id, command, pid, started_at, ended_at, exit_code, requests, written, skipped, failed, holes "  # nosec B608
                f"FROM data_runs WHERE pid IN ({marks})", list(pids))]
        for r in runs:
            mine = []
            for s in r.get("steps") or []:
                hit = [x for x in rows if x["pid"] == s.get("pid") and x["started_at"] >= (r["created_at"] or "")]
                if hit:
                    mine.append(hit[0])
            r["ledger"] = mine

