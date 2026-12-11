"""M33.3: runs the steps of one dashboard command run in order, detached from the server.

`python -m algo_dashboard.ops.command_driver <plan.json>`. The server starts it as the leader of its own process group
with stdout and stderr going to the run's log file, so it outlives a server restart and a cancel (SIGTERM to the group)
stops it and its children together. The plan names the argv of every step (no shell); a step that fails does not stop
the later ones (as the `make data-*` recipes do). While it runs, `caffeinate -is -w <driver pid>` keeps the Mac awake
(the recipes run under `caffeinate -is` too); it lets go when the driver ends, however it ends. When all steps are done it writes the exit file: the run's exit code
(a single step's own code; for several, the first non-zero one) and each step's pid, code and times, which is how a
re-attached server learns the result. No exit file = the run was stopped or the Mac went down."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

CAFFEINATE = "/usr/bin/caffeinate"
CANNOT_START = 127  # the step's program could not be started


def _keep_awake() -> subprocess.Popen | None:
    """Hold off idle and system sleep until this process exits (`-w`); None where there is no caffeinate."""
    if not Path(CAFFEINATE).exists():
        return None
    try:
        return subprocess.Popen([CAFFEINATE, "-is", "-w", str(os.getpid())], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return None


def _now() -> str:
    from ..clock import utc_iso

    return utc_iso()


def _say(text: str) -> None:
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def run(plan: dict) -> int:
    awake = _keep_awake()
    try:
        return _run(plan)
    finally:
        if awake is not None:
            awake.terminate()
            awake.wait()


def _run(plan: dict) -> int:
    steps: list[list[str]] = plan["steps"]
    n = len(steps)
    done = []
    rc = 0
    for i, argv in enumerate(steps, 1):
        shown = " ".join(["algod", *argv[plan.get("prefix_len", 1):]])
        _say(f"== step {i}/{n}: {shown}")
        started = _now()
        try:
            p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=subprocess.STDOUT)
        except OSError as exc:  # e.g. algod missing: a failed step (127, as a shell says), not a crashed run
            p, code = None, CANNOT_START
            _say(f"== step {i}/{n} could not start: {exc}")
        else:
            code = p.wait()
        _say(f"== step {i}/{n} exit {code}")
        done.append({"argv": argv[plan.get("prefix_len", 1):], "pid": p.pid if p else None, "exit_code": code,
                     "started_at": started, "ended_at": _now()})
        if code and not rc:
            rc = code
    if plan.get("report"):
        sys.stdout.flush()
        try:
            Path(plan["report"]).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(plan["log"], plan["report"])
            _say(f"== report: {plan['report']}")
        except OSError as exc:
            _say(f"== report not written: {exc}")
    _say(f"== done, exit {rc}")
    exit_file = Path(plan["exit_file"])
    tmp = exit_file.with_name(f".{exit_file.name}.{os.getpid()}")
    tmp.write_text(json.dumps({"exit_code": rc, "ended_at": _now(), "steps": done}))
    tmp.replace(exit_file)
    return rc


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    plan = json.loads(Path(args[0]).read_text())
    return run(plan)


if __name__ == "__main__":
    sys.exit(main())
