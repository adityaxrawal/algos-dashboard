"""MIS-3 — the latest result of each F&O verification the CLI writes to `data/reports/`, read-only.

fo-reference-check  expiry rules and lot sizes vs NSE's F&O bhavcopies   (`fo-reference-check-<date>.json`)
fno-expiry-check    NSE settlement vs official close, Dhan expiry-day bars (`fno-expiry-check-<UNDERLYING>-<date>.json`)
option-spreads      sampled index-option bid-ask spread by strike distance (`option-spreads-<yyyymmdd>.jsonl`)

Status: pass / warn (thin data, nothing wrong) / fail / partial (the check ran without its full scope) / none (never run)
/ unreadable (the file does not parse).
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from ..data.option_spreads import summarise

SAMPLE = 5
_JSON_DATE = re.compile(r"-(\d{4})-(\d{2})-(\d{2})\.json$")
_JSONL_DATE = re.compile(r"-(\d{4})(\d{2})(\d{2})\.jsonl$")
_REF = re.compile(r"^fo-reference-check(?:-[A-Z0-9]+)?-\d{4}-\d{2}-\d{2}\.json$")
_EXP = re.compile(r"^fno-expiry-check-([A-Z0-9]+)-\d{4}-\d{2}-\d{2}\.json$")
_SPREAD = re.compile(r"^option-spreads-\d{8}\.jsonl$")
_RANK = {"fail": 3, "warn": 2, "partial": 1, "pass": 0}  # nosec B105 - check-status rank ('pass'), not a password


def name_date(name: str) -> date | None:
    m = _JSON_DATE.search(name) or _JSONL_DATE.search(name)
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def _item(x: Any) -> str:
    if isinstance(x, dict):
        for k in ("date", "contract", "trade_date"):
            if k in x:
                return str(x[k])
        return json.dumps(x, default=str)[:80]
    return str(x)


def _problem(scope: str, what: str, items: list[Any]) -> dict[str, Any] | None:
    return {"scope": scope, "what": what, "count": len(items), "sample": [_item(x) for x in items[:SAMPLE]]} if items else None


def _none(check_id: str, label: str, note: str) -> dict[str, Any]:
    return {"id": check_id, "label": label, "status": "none", "date": None, "file": None, "problems": [], "facts": [], "note": note}


def _load(path: Path) -> Any:
    return json.loads(path.read_text())


def _pick(files: list[Path]) -> Path | None:
    dated = [(name_date(p.name), p) for p in files]
    dated = [(d, p) for d, p in dated if d]
    if not dated:
        return None
    newest = max(d for d, _ in dated)
    same = [p for d, p in dated if d == newest]

    def breadth(p: Path) -> int:
        try:
            return len(_load(p).get("underlyings", {}))
        except (OSError, ValueError, AttributeError):
            return 0

    return max(same, key=breadth)


def _reference(files: list[Path]) -> dict[str, Any]:
    label = "Expiry rules and lot sizes vs NSE F&O bhavcopies"
    path = _pick(files)
    if path is None:
        return _none("fo_reference", label, "Never run: `make data-fno` (or `algod fo-reference-check --fetch --expiry-days`).")
    out = {"id": "fo_reference", "label": label, "date": name_date(path.name).isoformat(), "file": path.name, "problems": [], "facts": [], "note": ""}
    try:
        rep = _load(path)
        unders = rep["underlyings"]
    except (OSError, ValueError, KeyError, TypeError):
        return {**out, "status": "unreadable", "note": "The report file does not parse."}
    partial = []
    lots_missing = []
    for u, e in unders.items():
        s = e.get("settled")
        if s is None:
            partial.append(u)
            ls = e.get("listed", {})
            out["facts"].append(f"{u}: {ls.get('matched', 0)}/{ls.get('nse', 0)} listed expiries matched (settled expiries not checked)")
            continue
        out["facts"].append(f"{u}: {s.get('matched', 0)}/{s.get('nse', 0)} settled expiries matched our rules")
        for p in (
            _problem(u, "settled expiries NSE lists but our rules do not generate", s.get("nse_only", [])),
            _problem(u, "expiries our rules generate but NSE never settled", s.get("rules_only", [])),
        ):
            if p:
                out["problems"].append(p)
        lots = e.get("settled_lots")
        if lots is None:
            lots_missing.append(u)
        elif p := _problem(u, "lot size on expiry days differs from NSE's", lots.get("mismatches", [])):
            out["problems"].append(p)
    notes = []
    if partial:
        notes.append(f"{', '.join(partial)}: run with --expiry-days to check settled expiries and lot sizes.")
    if lots_missing:
        notes.append(f"{', '.join(lots_missing)}: lot sizes on expiry days were not checked.")
    out["note"] = " ".join(notes)
    out["status"] = "fail" if out["problems"] else "partial" if partial else "pass"
    return out


def _expiry(u: str, path: Path) -> dict[str, Any]:
    base = {"id": f"fno_expiry:{u}", "label": f"{u} expiries: NSE settlement and Dhan expiry-day bars", "date": name_date(path.name).isoformat(),
            "file": path.name, "problems": [], "facts": [], "note": ""}
    try:
        rep = _load(path)
        st = rep["settlement"]
    except (OSError, ValueError, KeyError, TypeError):
        return {**base, "status": "unreadable", "note": "The report file does not parse."}
    probs, warns = base["problems"], []
    base["facts"].append(f"{rep.get('settled_expiries', 0)} settled expiries {rep.get('from')} → {rep.get('to')}; settlement checked on {st.get('checked', 0)}")
    for p in (_problem(u, "NSE settlement price differs from the official close", st.get("mismatches", [])),
              _problem(u, "expiry days with no official close to compare", st.get("missing_official_close", []))):
        if p:
            probs.append(p)
    d = rep.get("dhan")
    if d is None:
        base["note"] = "Dhan expiry-day option bars were not checked (run with --dhan, ~30 min)."
    else:
        for p in (_problem(u, "expiries with a missing option series", d.get("with_missing_series", [])),
                  _problem(u, "expiries whose last bar is early", d.get("with_early_last_bar", [])),
                  _problem(u, "expiries holding contracts of another expiry", d.get("with_contracts_of_another_expiry", []))):
            if p:
                probs.append(p)
        for p in (_problem(u, "expiries with thin trading days", d.get("with_thin_days", [])),
                  _problem(u, "closes more than ₹5 from intrinsic value", (d.get("close_vs_intrinsic") or {}).get("over_5_rupees", []))):
            if p:
                warns.append(p)
        base["facts"].append(f"Dhan bars checked on {d.get('expiries', 0)} expiries")
    base["status"] = "fail" if probs else "warn" if warns else "pass"
    probs.extend(warns)
    return base


def _spreads(reports: Path, today: date) -> dict[str, Any]:
    files = [(name_date(p.name), p) for p in reports.glob("option-spreads-*.jsonl") if _SPREAD.match(p.name)]
    files = [(d, p) for d, p in files if d]
    if not files:
        return {"found": False, "note": "Never measured: run `algod option-spreads` during market hours."}
    d, p = max(files, key=lambda x: x[0])
    rows = []
    for line in p.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return {"found": True, "date": d.isoformat(), "age_days": (today - d).days, "file": p.name, "quotes": len(rows), "underlyings": summarise(rows)}


def collect(reports_dir: Path, today: date) -> dict[str, Any]:
    reports = Path(reports_dir)
    names = sorted(reports.iterdir()) if reports.exists() else []
    checks = [_reference([p for p in names if _REF.match(p.name)])]
    latest: dict[str, list[Path]] = {}
    for p in names:
        m = _EXP.match(p.name)
        if m:
            latest.setdefault(m.group(1), []).append(p)
    if latest:
        for u in sorted(latest):
            checks.append(_expiry(u, _pick(latest[u]) or latest[u][-1]))
    else:
        checks.append(_none("fno_expiry", "Expiries: NSE settlement and Dhan expiry-day bars", "Never run: `algod fno-expiry-check --underlying NIFTY`."))
    return {"checks": checks, "option_spreads": _spreads(reports, today)}
