"""MIS-2 — the research pipeline, read from the files that already hold it (no second source of truth):

``prereg/<id>.md`` (hypothesis, approval) · ``ledger.md`` (every run, trial counts, §6.1/§6.2 verdicts) · ``signals.md``
(accepted-signal register) · ``reports/*.md`` (evidence) · ``prereg/registry.json`` (strategy → prereg, hold-out start).
Read-only: approvals stay commits made by the owner.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

from ..errors import AppError
from ..research.binding import GATE_MARK, Registry, gate_status
from ..research.ledger import ResearchLedger
from ..research.mdhtml import render
from ..research.register import SignalRegister

_APPROVED = re.compile(r"Approved by the owner\s+(\d{4}-\d{2}-\d{2})")
_TITLE = re.compile(r"^#\s+([^:\n]+):\s*(.+)$", re.MULTILINE)
_README_ROW = re.compile(r"^\|\s*\[([^\]]+)\]\([^)]*\)\s*\|([^|]*)\|([^|]*)\|(.*)\|\s*$")
_VERDICT = re.compile(r"^##\s+Verdict \(requirements §6\.[12]\):\s*(\w+)", re.MULTILINE)
_REPORT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.md$")
_PREREG_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
LEDGER_ROWS = 500


def _bad(msg: str, status: int = 400) -> AppError:
    return AppError(msg, error_code="NOT_FOUND" if status == 404 else "INVALID_PARAMS", http_status=status)


def _strip(s: str) -> str:
    return s.replace("**", "").strip()


def _readme(rd: Path) -> dict[str, dict[str, str]]:
    p = rd / "prereg" / "README.md"
    out: dict[str, dict[str, str]] = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            m = _README_ROW.match(line)
            if m:
                out[m.group(1)] = {"horizon": _strip(m.group(2)), "what": _strip(m.group(3)), "status": _strip(m.group(4))}
    return out


def _checks(report: str) -> list[dict[str, str]]:
    """The §6.2 verdict table of a strategy report: check, value, threshold, result (pass / fail / untestable)."""
    lines = report.splitlines()
    for i, line in enumerate(lines):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 5 and cells[0] == "#" and cells[1].lower() == "check":
            out = []
            for row in lines[i + 2 :]:
                if not row.lstrip().startswith("|"):
                    break
                c = [_strip(x) for x in row.strip().strip("|").split("|")]
                if len(c) < 5:
                    continue
                res = c[4].lower()
                out.append({"n": c[0], "check": c[1], "value": c[2], "threshold": c[3], "note": c[5] if len(c) > 5 else "",
                            "result": "pass" if res == "pass" else "fail" if res == "fail" else "untestable"})
            return out
    return []


def _reports_for(rd: Path, prereg: str) -> list[str]:
    folder = rd / "reports"
    return sorted(p.name for p in folder.glob("*.md") if p.name.startswith(prereg + "-")) if folder.exists() else []


def _step(key: str, label: str, state: str, detail: str = "") -> dict[str, str]:
    return {"key": key, "label": label, "state": state, "detail": detail}


def _card(rd: Path, path: Path, ledger: ResearchLedger, reg_rows: list[dict], registry: Registry, readme: dict) -> dict[str, Any]:
    pid = path.stem
    text = path.read_text(encoding="utf-8")
    t = _TITLE.search(text)
    approved_m = _APPROVED.search(text)
    approved = approved_m.group(1) if approved_m else None
    rows = ledger.rows(pid)
    strategy_ids = sorted(sid for sid, b in registry.bindings.items() if b.prereg == pid)
    is_strategy = bool(strategy_ids) or any(r["what_changed"].startswith(GATE_MARK) for r in rows)
    reports = _reports_for(rd, pid)
    gate = gate_status(ledger, pid) if is_strategy else None
    accepted_rows = [r for r in reg_rows if Path(r["evidence"]).name.startswith(pid + "-")]
    verdict_rows = [r for r in rows if r["run"] == "research" and r["decision"] in ("pass", "fail") and not r["what_changed"].startswith(GATE_MARK)]
    last = verdict_rows[-1] if verdict_rows else None
    signal = {"decision": last["decision"] if last else None, "result": last["result"] if last else "", "accepted": bool(accepted_rows),
              "horizon": accepted_rows[0]["horizon"] if accepted_rows else None, "signal_id": accepted_rows[0]["id"] if accepted_rows else None}

    checks: list[dict[str, str]] = []
    verdict = None
    for name in reversed(reports):
        body = (rd / "reports" / name).read_text(encoding="utf-8")
        m = _VERDICT.search(body)
        if m and verdict is None:
            verdict = m.group(1).upper()
        checks = _checks(body)
        if checks:
            break

    steps = [_step("approved", "Approved", "done" if approved else "pending", approved or "not yet approved")]
    if is_strategy:
        n = ledger.trials(pid)
        steps.append(_step("strategy", "Strategy gate (§6.2)", {"passed": "done", "spent": "done", "failed": "fail"}.get(gate or "", "pending"),
                           f"{n} trial{'s' if n != 1 else ''} counted"))
        hold = {"spent": ("done", "the one final run is recorded"), "passed": ("pending", "unlocked after the §6.2 pass; one final run"),
                "failed": ("fail", "closed for good: §6.2 failed"), "open": ("pending", "locked until §6.2 passes")}[gate or "open"]
        steps.append(_step("holdout", "Hold-out", *hold))
        outcome = "draft" if not approved else {"open": "open", "passed": "passed", "failed": "failed", "spent": "spent"}[gate or "open"]
    else:
        steps.append(_step("signal", "Signal test (§6.1)", {"pass": "done", "fail": "fail"}.get(signal["decision"] or "", "pending"), signal["result"]))  # nosec B105 - signal-decision label ('pass'), not a password
        steps.append(_step("accepted", "In the accepted register", "done" if signal["accepted"] else ("skipped" if signal["decision"] == "fail" else "pending"),
                           "accepted" if signal["accepted"] else ("not accepted" if signal["decision"] == "fail" else "")))
        outcome = ("draft" if not approved else "accepted" if signal["accepted"] else "failed" if signal["decision"] == "fail"
                   else "passed" if signal["decision"] == "pass" else "open")
    return {
        "id": pid, "title": t.group(2).strip() if t else pid, "kind": "strategy" if is_strategy else "signal", "approved": approved,
        "outcome": outcome, "steps": steps, "gate": gate, "trials": ledger.trials(pid), "signal": signal, "strategy_ids": strategy_ids,
        "reports": reports, "verdict": verdict, "checks": checks, "overview": readme.get(pid, {}),
    }


def _holdout(registry: Registry, ledger: ResearchLedger) -> dict[str, Any]:
    return {
        "default_start": registry.default_holdout_start.isoformat() if registry.default_holdout_start else None,
        "strategies": [
            {"strategy_id": b.strategy_id, "prereg": b.prereg, "holdout_start": b.holdout_start.isoformat(), "status": gate_status(ledger, b.prereg),
             "ui_reads": sum(1 for r in ledger.rows(b.prereg) if r["run"] == "ui-holdout-read")}
            for b in registry.bindings.values()
        ],
    }


def collect(research_dir: Path) -> dict[str, Any]:
    rd = Path(research_dir)
    ledger = ResearchLedger(rd / "ledger.md")
    register = SignalRegister(rd / "signals.md").accepted() if (rd / "signals.md").exists() else []
    registry = Registry.load(rd / "prereg" / "registry.json")
    readme = _readme(rd)
    files = sorted(p for p in (rd / "prereg").glob("*.md") if p.stem != "README") if (rd / "prereg").exists() else []
    return {
        "preregs": [_card(rd, p, ledger, register, registry, readme) for p in files],
        "register": register,
        "holdout": _holdout(registry, ledger),
    }


def ledger_view(research_dir: Path, prereg: str | None = None) -> dict[str, Any]:
    ledger = ResearchLedger(Path(research_dir) / "ledger.md")
    rows = ledger.rows(prereg)
    slim = [{"date": r["date"], "prereg": r["prereg"], "run": r["run"], "config_hash": r["config"].split(" ", 1)[0], "what_changed": r["what_changed"],
             "window": r["window"], "result": r["result"], "decision": r["decision"]} for r in rows[-LEDGER_ROWS:]]
    out: dict[str, Any] = {"rows": slim, "total": len(rows), "by_decision": dict(Counter(r["decision"] for r in rows))}
    if prereg:
        out["trials"] = ledger.trials(prereg)
    else:
        out["trials_by_prereg"] = {p: ledger.trials(p) for p in sorted({r["prereg"] for r in rows})}
    return out


def _doc(path: Path, fallback_title: str) -> dict[str, str]:
    md = path.read_text(encoding="utf-8")
    m = re.search(r"^#\s+(.+)$", md, re.MULTILINE)
    return {"title": m.group(1).strip() if m else fallback_title, "html": render(md)}


def report_html(research_dir: Path, name: str) -> dict[str, str]:
    if not _REPORT_NAME.match(name or ""):
        raise _bad("report name must be a plain .md file name")
    path = Path(research_dir) / "reports" / name
    if not path.is_file():
        raise _bad(f"no report {name!r}", 404)
    return {"name": name, **_doc(path, name)}


def prereg_html(research_dir: Path, prereg: str) -> dict[str, str]:
    if not _PREREG_ID.match(prereg or ""):
        raise _bad(f"no prereg {prereg!r}", 404)
    path = Path(research_dir) / "prereg" / f"{prereg}.md"
    if not path.is_file() or prereg == "readme":
        raise _bad(f"no prereg {prereg!r}", 404)
    return {"id": prereg, **_doc(path, prereg)}
