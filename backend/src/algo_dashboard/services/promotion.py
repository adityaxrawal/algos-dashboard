"""Promotion gate (ROADMAP M7): a strategy may only go live after N qualifying paper sessions
and an approved review. A *qualifying session* is an IST trading day on which a paper deployment of the
strategy ran for at least `min_minutes` without ending in `errored`."""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ..errors import AppError
from ..paths import REPO_ROOT

IST = ZoneInfo("Asia/Kolkata")


def min_sessions() -> int:
    return int(os.environ.get("PROMOTION_MIN_SESSIONS", "20"))


def min_minutes() -> int:
    return int(os.environ.get("PROMOTION_MIN_SESSION_MINUTES", "120"))


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def record_heartbeat(db, *, strategy_id: str, deployment_id: str, errored: bool = False, now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    day = now.astimezone(IST).date().isoformat()
    ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO paper_sessions (strategy_id, session_date, deployment_id, first_seen, last_seen, errored) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(strategy_id, session_date, deployment_id) DO UPDATE SET "
            "last_seen = excluded.last_seen, errored = MAX(errored, excluded.errored)",
            (strategy_id, day, deployment_id, ts, ts, 1 if errored else 0),
        )


def _stamp(p: Path) -> tuple[int, int] | None:
    try:
        st = p.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


_HASH_CACHE: dict[tuple[str, str], tuple[tuple[Any, Any], tuple[bool, str | None]]] = {}


def passed_config_hash(strategy_id: str, repo_root: Path | None = None) -> tuple[bool, str | None]:
    """Return (has_prereg, passed_config_hash) from docs/research/prereg/registry.json + ledger.md.

    Called once per deployment row on every list/get, so the answer is memoised on both files' mtimes."""
    root = repo_root or REPO_ROOT
    reg_path = root / "docs" / "research" / "prereg" / "registry.json"
    ledger_path = root / "docs" / "research" / "ledger.md"
    key = (str(root), strategy_id)
    stamp = (_stamp(reg_path), _stamp(ledger_path))
    hit = _HASH_CACHE.get(key)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    out = _passed_config_hash(strategy_id, reg_path, ledger_path)
    _HASH_CACHE[key] = (stamp, out)
    return out


def _passed_config_hash(strategy_id: str, reg_path: Path, ledger_path: Path) -> tuple[bool, str | None]:
    import json

    if not reg_path.exists():
        return False, None
    try:
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, None
    entry = (reg.get("strategies") or {}).get(strategy_id)
    if not entry:
        return False, None
    prereg_id = entry.get("prereg")
    if not prereg_id or not ledger_path.exists():
        return True, None
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|") or line.startswith(("| date ", "|---")):
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) >= 8 and cols[1] == prereg_id and "6.2" in cols[2] and cols[7].lower() == "pass":
            return True, cols[3]
    return True, None


def session_counts(db, strategy_id: str, repo_root: Any = None) -> tuple[int, int]:
    """Return (qualifying_tested_sessions, untested_sessions)."""
    has_prereg, expected_hash = passed_config_hash(strategy_id, repo_root)
    with db.connection() as conn:
        rows = conn.execute(
            "SELECT ps.session_date, ps.first_seen, ps.last_seen, ps.errored, d.config_hash "
            "FROM paper_sessions ps LEFT JOIN deployments d ON d.deployment_id = ps.deployment_id "
            "WHERE ps.strategy_id = ?",
            (strategy_id,),
        ).fetchall()
    good: set[str] = set()
    untested: set[str] = set()
    for r in rows:
        if r["errored"]:
            continue
        a = datetime.strptime(r["first_seen"], "%Y-%m-%dT%H:%M:%SZ")
        b = datetime.strptime(r["last_seen"], "%Y-%m-%dT%H:%M:%SZ")
        if (b - a).total_seconds() / 60.0 < min_minutes():
            continue
        if has_prereg and (not expected_hash or r["config_hash"] != expected_hash):
            untested.add(r["session_date"])
        else:
            good.add(r["session_date"])
    return len(good), len(untested - good)


def qualifying_sessions(db, strategy_id: str, repo_root: Any = None) -> int:
    return session_counts(db, strategy_id, repo_root=repo_root)[0]


def latest_review(db, strategy_id: str) -> dict[str, Any] | None:
    with db.connection() as conn:
        r = conn.execute(
            "SELECT * FROM promotion_reviews WHERE strategy_id = ? ORDER BY rowid DESC LIMIT 1", (strategy_id,)
        ).fetchone()
    return dict(r) if r else None


def gate_status(db, strategy_id: str, repo_root: Any = None) -> dict[str, Any]:
    sessions, untested = session_counts(db, strategy_id, repo_root=repo_root)
    review = latest_review(db, strategy_id)
    approved = bool(review and review["decision"] == "approve")
    return {
        "strategy_id": strategy_id,
        "sessions": sessions,
        "untested_sessions": untested,
        "required_sessions": min_sessions(),
        "min_session_minutes": min_minutes(),
        "review": review,
        "passed": sessions >= min_sessions() and approved,
    }


def submit_review(db, strategy_id: str, decision: Any, reviewer: Any, notes: Any) -> dict[str, Any]:
    if decision not in ("approve", "reject"):
        raise AppError("decision must be 'approve' or 'reject'", error_code="INVALID_PARAMS", http_status=400)
    reviewer, notes = str(reviewer or "").strip(), str(notes or "").strip()
    if not reviewer or len(notes) < 10:
        raise AppError("reviewer and notes (>= 10 characters) are required", error_code="INVALID_PARAMS", http_status=400)
    sessions = qualifying_sessions(db, strategy_id)
    if decision == "approve" and sessions < min_sessions():
        raise AppError(
            f"cannot approve: {sessions} qualifying paper sessions < {min_sessions()} required",
            error_code="PRECONDITION_FAILED", http_status=412,
        )
    rid = f"rev-{uuid.uuid4().hex[:10]}"
    ts = _now_iso()
    import json

    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO promotion_reviews (review_id, strategy_id, decision, reviewer, notes, sessions_counted, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (rid, strategy_id, decision, reviewer, notes, sessions, ts),
        )
        conn.execute(
            "INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES (?, 'promotion.review', ?, ?, ?)",
            (reviewer, strategy_id, json.dumps({"decision": decision, "sessions": sessions, "notes": notes}), ts),
        )
    return gate_status(db, strategy_id)
