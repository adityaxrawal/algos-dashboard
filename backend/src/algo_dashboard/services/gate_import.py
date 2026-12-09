"""M30 (owner decision 2026-12-09): one-off import of §6.2 gate verdicts that were run with `algod strategy-test` before
CLI runs were recorded in `gate_runs`, so the library screen shows every gated strategy the same way.

Source: the gate's own markdown report (`docs/research/reports/<prereg>-strategy-<id>-[<UL>-]<n>.md`, written by
`GateReport.to_markdown`) for the numbers, and the ledger's §6.2 row for the check keys (its result lists them in the
report's row order) and the underlying. Not in a report and therefore absent for imported runs: the stitched OOS
equity, the selected parameters' trade list, data warnings, data hash and git commit. Nothing is re-run; the ledger is
not touched; re-running the import adds nothing for a run already in `gate_runs`.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

from ..research.binding import GATE_MARK, Registry
from ..research.ledger import ResearchLedger

_VERDICT = re.compile(r"^## Verdict \(requirements §6\.2\): (.+)$", re.MULTILINE)
_SELECTED = re.compile(r"^Selected parameters \([^)]*\): `(\{.*\})`; trials counted: (\d+)$", re.MULTILINE)
_HASH = re.compile(r"gate-spec \(hash `([0-9a-f]+)`\)")
_PASSED = {"pass": True, "**FAIL**": False, "not testable yet": None}  # nosec B105 - gate-verdict label ('pass'), not a password


class ReportParseError(ValueError):
    pass


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _table(text: str, header: str) -> list[list[str]]:
    lines = text.splitlines()
    try:
        start = next(i for i, ln in enumerate(lines) if ln.strip().startswith(header))
    except StopIteration:
        return []
    rows = []
    for ln in lines[start + 2:]:
        if not ln.strip().startswith("|"):
            break
        rows.append(_cells(ln))
    return rows


def _num(v: str) -> float | None:
    try:
        return float(v)
    except ValueError:
        return None


def _params(v: str) -> dict[str, Any]:
    return ast.literal_eval(v.strip("`"))


def parse_gate_report(text: str) -> dict[str, Any]:
    """Verdict, selected parameters, trials, checks (in row order: label, value, threshold, passed, note), folds, grid."""
    v, sel = _VERDICT.search(text), _SELECTED.search(text)
    if v is None or sel is None:
        raise ReportParseError("not a §6.2 gate report (no verdict or selected-parameters line)")
    checks = [{"label": r[1], "value": _num(r[2]) if r[2] not in ("—", "n/a") else None, "threshold": r[3],
               "passed": _PASSED.get(r[4]), "note": r[5] if len(r) > 5 else ""}
              for r in _table(text, "| # | check |")]
    folds = []
    for r in _table(text, "| fold | train |"):
        tr, te = (x.split(" → ") for x in (r[1], r[2]))
        folds.append({"index": int(r[0]) - 1, "train_start": tr[0], "train_end": tr[1], "test_start": te[0], "test_end": te[1],
                      "params": _params(r[3]), "is_sharpe": _num(r[4]), "oos_sharpe": _num(r[5])})
    grid = [{"params": _params(r[0]), "sharpe": _num(r[1]), "return_pct": _num(r[2]), "max_dd_pct": _num(r[3]),
             "trades": int(r[4]) if r[4].isdigit() else None} for r in _table(text, "| params | Sharpe |")]
    h = _HASH.search(text)
    return {"verdict": v.group(1).strip(), "selected": _params(sel.group(1)), "trials": int(sel.group(2)), "checks": checks,
            "folds": folds, "grid": grid, "prereg_hash": h.group(1) if h else None}


def _ledger_gates(ledger: ResearchLedger, prereg: str) -> list[dict[str, Any]]:
    out = []
    for r in ledger.rows(prereg):
        if not r["what_changed"].startswith(GATE_MARK):
            continue
        try:
            cfg = json.loads(r["config"].split(" ", 1)[1])
        except (IndexError, json.JSONDecodeError):
            cfg = {}
        keys = [part.rsplit(" ", 1)[0] for part in r["result"].split("; ") if not part.startswith("refused ")]
        out.append({"underlying": cfg.get("underlying") or "", "params": cfg.get("params") or {}, "keys": keys,
                    "decision": r["decision"], "date": r["date"]})
    return out


def _report_for(reports: Path, prereg: str, strategy: str, underlying: str, params: dict[str, Any]) -> tuple[Path, dict] | None:
    tail = f"{re.escape(underlying)}-" if underlying else ""
    pat = re.compile(rf"^{re.escape(prereg)}-strategy-{re.escape(strategy)}-{tail}(\d{{3}})\.md$")
    cands = sorted((int(m.group(1)), p) for p in reports.glob("*.md") if (m := pat.match(p.name)))
    for _, p in reversed(cands):
        try:
            parsed = parse_gate_report(p.read_text(encoding="utf-8"))
        except (OSError, ReportParseError, ValueError, SyntaxError):
            continue
        if parsed["selected"] == params:
            return p, parsed
    return None


def import_gate_reports(db, research_dir: Path, *, dry_run: bool = False) -> list[dict[str, Any]]:
    """Add a `gate_runs` row (in one "import" batch) for every ledger §6.2 verdict of a registered strategy that has no
    finished run in `gate_runs`. Returns what was (or, with `dry_run`, would be) imported, and what was skipped and why."""
    from .gate_batch import METRIC_KEYS, _now

    research = Path(research_dir)
    reg = Registry.load(research / "prereg" / "registry.json")
    ledger = ResearchLedger(research / "ledger.md")
    with db.connection() as conn:
        have = {(r["strategy_id"], r["underlying"]) for r in conn.execute("SELECT strategy_id, underlying FROM gate_runs WHERE status = 'done'")}
    plan: list[dict[str, Any]] = []
    for sid, b in sorted(reg.bindings.items()):
        for g in _ledger_gates(ledger, b.prereg):
            item = {"strategy_id": sid, "prereg": b.prereg, "underlying": g["underlying"]}
            if (sid, g["underlying"]) in have:
                plan.append({**item, "action": "skip", "why": "already in gate_runs"})
                continue
            found = _report_for(research / "reports", b.prereg, sid, g["underlying"], g["params"])
            if found is None:
                plan.append({**item, "action": "skip", "why": "no report whose selected parameters match the ledger row"})
                continue
            path, parsed = found
            if len(parsed["checks"]) != len(g["keys"]):
                plan.append({**item, "action": "skip", "why": f"{path.name}: {len(parsed['checks'])} checks, ledger lists {len(g['keys'])}"})
                continue
            checks = {k: c for k, c in zip(g["keys"], parsed["checks"], strict=True)}
            plan.append({**item, "action": "import", "report": str(path), "verdict": parsed["verdict"], "checks": checks,
                         "metrics": {**{k: None for k in METRIC_KEYS}, "selected": parsed["selected"], "trials": parsed["trials"],
                                     "folds": parsed["folds"], "grid": parsed["grid"], "oos_equity": [],
                                     "imported_from": path.name, "ledger_date": g["date"]},
                         "prereg_hash": parsed["prereg_hash"]})
    todo = [p for p in plan if p["action"] == "import"]
    if dry_run or not todo:
        return plan
    now = _now()
    with db.transaction() as conn:
        cur = conn.execute("INSERT INTO gate_batches (created_at, requested_by, strategy_ids, settings_json, settings_hash, status, "
                           "finished_at) VALUES (?, 'import', ?, ?, 'not-recorded', 'done', ?)",
                           (now, json.dumps(sorted({p["strategy_id"] for p in todo})),
                            json.dumps({"note": "imported from gate reports: the original run's Settings were not recorded"}), now))
        bid = cur.lastrowid
        for p in todo:
            conn.execute("INSERT INTO gate_runs (batch_id, strategy_id, prereg, underlying, status, verdict, checks, metrics, "
                         "prereg_hash, report_path, finished_at) VALUES (?, ?, ?, ?, 'done', ?, ?, ?, ?, ?, ?)",
                         (bid, p["strategy_id"], p["prereg"], p["underlying"], p["verdict"], json.dumps(p["checks"]),
                          json.dumps(p["metrics"], default=str), p["prereg_hash"], p["report"], now))
    return plan
