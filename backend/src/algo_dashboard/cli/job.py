"""Fix plan P5-2 / P5-3: what every data command shares. `run_recorded` wraps a handler so each run lands in the
`data_runs` ledger with one uniform summary (`requests`, `written`, `skipped`, `failed`, `holes`) taken from the JSON
summary the command already prints, whatever its shape. Output and exit codes of the command are never touched."""

from __future__ import annotations

import json
import logging
import os
import sys
from collections.abc import Callable
from typing import Any

from ..logging_setup import log_context

logger = logging.getLogger("algod")

#: The commands that fetch, write or audit data (the ones the ledger tracks).
DATA_COMMANDS = frozenset({
    "fetch-history", "instruments", "dhan-ids", "bars-backfill", "fno-backfill", "margins-import", "margin-sample",
    "dhan-probe", "data-freeze-legacy", "data-sync", "data-catalog", "option-spreads", "fut-continuous", "nse-fetch",
    "nse-prices", "nse-layout", "constituents-snapshot", "constituents-scan", "data-audit", "nightly"})

_ZERO = {"requests": 0, "written": 0, "skipped": 0, "failed": 0, "holes": 0}


def _num(v: Any) -> int:
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return int(v)
    if isinstance(v, (list, tuple, dict, set)):
        return len(v)
    return 0


def uniform_summary(raw: Any) -> dict[str, int]:
    """Map a command's own summary (any of the shapes in use) onto the five shared counters."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return dict(_ZERO)
    if not isinstance(raw, dict):
        return dict(_ZERO)
    counts = raw.get("counts") if isinstance(raw.get("counts"), dict) else {}
    pick = lambda *keys: next((raw[k] for k in keys if k in raw), None)
    out = dict(_ZERO)
    out["requests"] = _num(pick("requests", "requests_used", "requests_sent", "request_count"))
    written = pick("written", "rows_written")
    out["written"] = _num(written) if written is not None else _num(counts.get("ok"))
    skipped = pick("skipped")
    out["skipped"] = _num(skipped) if skipped is not None else _num(counts.get("no_session")) + _num(counts.get("not_published"))
    failed = pick("failed", "errors")
    out["failed"] = _num(failed) if failed is not None else _num(counts.get("error"))
    out["holes"] = _num(pick("holes"))
    return out


class _Tee:
    """Passes writes through and remembers the last line that looks like a JSON object (the command's summary)."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self._buf = ""
        self.last_json: str | None = None

    def write(self, text: str) -> int:
        self._buf += text
        *done, self._buf = self._buf.split("\n")
        for line in done:
            if line.lstrip().startswith("{") and line.rstrip().endswith("}"):
                self.last_json = line
        return self._inner.write(text)

    def flush(self) -> None:
        self._inner.flush()

    def finish(self) -> None:
        if self._buf.lstrip().startswith("{") and self._buf.rstrip().endswith("}"):
            self.last_json = self._buf

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


def run_recorded(command: str, argv: list[str], settings, handler: Callable[[], None]) -> None:
    """Run `handler`, recording the run. A ledger error is logged and ignored; the handler's exception, `SystemExit`
    included, always propagates unchanged."""
    from ..db import Database
    from ..services import data_runs

    db = run_id = None
    try:
        db = Database(settings.data_dir / "algo.db")
        data_runs.close_orphans(db)
        run_id = data_runs.start(db, command, argv)
    except Exception:
        logger.exception("data_runs: could not record the start of %s", command)
        db = None
    tee = _Tee(sys.stdout)
    code, error = 0, None
    sys.stdout = tee
    # P7-2: log lines of this command carry the ledger id and the command (JSON logs: run_id, worker)
    ctx = log_context(run_id=f"data-{run_id}" if run_id is not None else None, worker=command)
    ctx.__enter__()
    if run_id is not None:
        os.environ["ALGOD_RUN_ID"] = str(run_id)  # P6-2: raw manifest lines name the run that wrote them
    try:
        handler()
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        error = None if code == 0 else (str(exc.code) if isinstance(exc.code, str) else f"exit {code}")
        raise
    except BaseException as exc:
        code, error = 1, f"{type(exc).__name__}: {exc}"[:300]
        raise
    finally:
        ctx.__exit__(None, None, None)
        sys.stdout = tee._inner
        os.environ.pop("ALGOD_RUN_ID", None)
        tee.finish()
        if db is not None and run_id is not None:
            try:
                data_runs.finish(db, run_id, code, uniform_summary(tee.last_json or ""), error=error)
            except Exception:
                logger.exception("data_runs: could not record the end of %s", command)
