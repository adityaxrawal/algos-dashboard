"""CMD-* endpoints (M33.4): the data command console. List the allow-listed `algod` commands and `make` recipes with their
last run, start one (Idempotency-Key; risky ones need the typed name and are audited), follow and cancel a run, and read
the combined data status. The runner itself is `services/command_runner.py`."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Header, Query

from ..clock import RealClock
from ..errors import AppError
from ..services import command_catalog as cc
from ..services.command_runner import CommandRunner
from .common import data_dir, db, idempotent, runner

router = APIRouter(prefix="/api/v1")
_BODY = Body(default=None)
_SECTIONS = Query(default=None)
_RUNNER: CommandRunner | None = None
_STATES = ("queued", "running", "completed", "failed", "cancelled", "interrupted")


def command_runner() -> CommandRunner:
    global _RUNNER
    if _RUNNER is None:
        _RUNNER = CommandRunner(runner, data_dir)
    return _RUNNER


def _last_runs() -> dict[str, dict[str, Any]]:
    """Newest run per command: the `data_runs` ledger (terminal, nightly or dashboard) or a dashboard job, whichever is
    newer."""
    out: dict[str, dict[str, Any]] = {}
    with db().connection() as conn:
        for r in conn.execute("SELECT command, started_at, ended_at, exit_code, error FROM data_runs WHERE id IN "
                              "(SELECT MAX(id) FROM data_runs GROUP BY command)"):
            out[r["command"]] = {"started_at": r["started_at"], "ended_at": r["ended_at"], "exit_code": r["exit_code"],
                                 "state": "running" if r["ended_at"] is None else (
                                     "interrupted" if r["error"] == "interrupted" else
                                     "completed" if r["exit_code"] == 0 else "failed"),
                                 "source": "ledger", "job_id": None}
    for run in reversed(command_runner().history(limit=500)):
        name = run["command"]
        mine = {"started_at": run["created_at"], "ended_at": run["finished_at"], "exit_code": run["exit_code"],
                "state": run["status"], "source": "dashboard", "job_id": run["job_id"]}
        if name not in out or (mine["started_at"] or "") >= (out[name]["started_at"] or ""):
            out[name] = mine
    return out


@router.get("/data/commands")
def commands_list() -> dict[str, Any]:
    """CMD-01 — every runnable command (schema from the `algod` parser + catalog facts) with its last run and active
    dashboard run, the recipes, what is excluded and why, and the facts the pre-checks use."""
    r = command_runner()
    ctx = r.context()
    last = _last_runs()
    cmds = [{**spec.to_dict(), "last_run": last.get(name), "active_job": ctx["active"].get(name)}
            for name, spec in cc.catalog().items()]
    recipes = [{**rec.to_dict(), "last_run": last.get(name), "active_job": ctx["active"].get(name)}
               for name, rec in cc.RECIPES.items()]
    return {
        "groups": list(cc.GROUPS), "commands": cmds, "recipes": recipes,
        "excluded": [{"name": k, "reason": v} for k, v in {**cc.EXCLUDED, **cc.NOT_RUNNABLE}.items()],
        "context": ctx,
    }


def _body(body: dict[str, Any] | None) -> tuple[dict[str, Any], str | None]:
    body = body or {}
    unknown = set(body) - {"fields", "confirm"}
    if unknown:
        raise AppError(f"unknown body key(s): {', '.join(sorted(unknown))}", error_code="INVALID_PARAMS", http_status=400)
    fields = body.get("fields") or {}
    if not isinstance(fields, dict):
        raise AppError("fields must be an object", error_code="INVALID_PARAMS", http_status=400)
    confirm = body.get("confirm")
    return fields, (str(confirm) if confirm is not None else None)


@router.post("/data/commands/{name}/runs")
def command_run(name: str, body: dict[str, Any] | None = _BODY,
                idempotency_key: str | None = Header(default=None)) -> Any:
    """CMD-02 — start `algod <name>` with these fields, detached; returns the run (job of kind `command`)."""
    fields, confirm = _body(body)
    return idempotent(idempotency_key, f"POST /data/commands/{name}/runs", body or {},
                      lambda: command_runner().start(name, fields, confirm=confirm))


@router.get("/data/commands/runs")
def command_runs(command: str | None = Query(default=None), state: str | None = Query(default=None),
                 limit: int = Query(50, ge=1, le=500)) -> dict[str, Any]:
    """CMD-03 — dashboard runs, newest first, each with its steps' `data_runs` counters; with `command`, also that
    command's last 20 ledger rows from any origin (terminal, nightly)."""
    if state is not None and state not in _STATES:
        raise AppError(f"state must be one of {', '.join(_STATES)}", error_code="INVALID_PARAMS", http_status=400)
    from ..services import data_runs

    items = command_runner().history(command=command, status=state, limit=limit)
    return {"items": items, "ledger": data_runs.recent(db(), command, limit=20) if command else []}


@router.get("/data/commands/runs/{job_id}")
def command_run_get(job_id: str, offset: int | None = Query(default=None, ge=0)) -> dict[str, Any]:
    """CMD-04 — one run with at most 64 KiB of its log (the end, or from `offset`; `log.next_offset` pages on)."""
    out = command_runner().payload(job_id, offset=offset, with_log=True)
    if out is None:
        raise AppError("run not found", error_code="NOT_FOUND", http_status=404)
    return out


@router.post("/data/commands/runs/{job_id}/cancel")
def command_run_cancel(job_id: str) -> dict[str, Any]:
    """CMD-05 — SIGTERM to the run's process group, SIGKILL 20 s later if it is still there."""
    return command_runner().cancel(job_id)


@router.get("/data/status")
def data_status_get(section: list[str] | None = _SECTIONS) -> dict[str, Any]:
    """CMD-06 — `algod data-status --json`: every dataset's freshness and quality, by section."""
    from ..services import data_status
    from .data_health import _token

    sections = tuple(section) if section else data_status.SECTIONS
    bad = sorted(set(sections) - set(data_status.SECTIONS))
    if bad:
        raise AppError(f"unknown section(s): {', '.join(bad)}", error_code="INVALID_PARAMS", http_status=400)
    return data_status.compose(data_dir(), db(), RealClock().now_utc(), token=_token(), sections=sections)


@router.post("/data/recipes/{name}/runs")
def recipe_run(name: str, body: dict[str, Any] | None = _BODY,
               idempotency_key: str | None = Header(default=None)) -> Any:
    """CMD-07 — run a `make data-*` recipe: its steps in order as one job."""
    _, confirm = _body(body)
    recipe = cc.RECIPES.get(name)
    if recipe is None:
        raise AppError(f"unknown recipe {name!r}", error_code="NOT_FOUND", http_status=404)
    return idempotent(idempotency_key, f"POST /data/recipes/{name}/runs", body or {},
                      lambda: command_runner().start_recipe(recipe, confirm=confirm))
