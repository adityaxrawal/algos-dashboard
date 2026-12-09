"""M21 sleeve & account drawdown breakers (QS-RISK-03/07): account 15%, equity 15%, F&O 20%.

Live deployments only (owner decision 2026-12-08): the "account" is the real Dhan account, so paper equity never
trips a breaker and a paper deployment is never blocked or paused by one."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from ..clock import RealClock
from ..db.money import from_db, to_db
from ..errors import AppError

LIMITS: dict[str, float] = {"account": 15.0, "equity": 15.0, "fno": 20.0}
_ZERO = Decimal(0)
_HUNDRED = Decimal(100)
LABELS: dict[str, str] = {"account": "ACCOUNT", "equity": "EQUITY SLEEVE", "fno": "F&O SLEEVE"}


def _now() -> str:
    return RealClock().now_utc().strftime("%Y-%m-%dT%H:%M:%SZ")


def _dec(v: float | Decimal) -> str:
    return f"{Decimal(str(v)):.2f}"


def sleeve_for_config(cfg: dict[str, Any]) -> str:
    fno = cfg.get("fno") or {}
    if fno.get("enabled"):
        return "fno"
    for iid in cfg.get("instrument_ids") or []:
        if str(iid).startswith(("NSE_FNO:", "MCX_FO:", "BSE_FNO:")):
            return "fno"
    return "equity"


def _compute_scope_equity(conn, scopes_by_dep: dict[str, str], target_scope: str) -> tuple[Decimal, str | None, Decimal]:
    """Return (peak_equity, peak_date, current_equity) across deployments in `target_scope`."""
    deps = [d for d, s in scopes_by_dep.items() if target_scope == "account" or s == target_scope]
    if not deps:
        return _ZERO, None, _ZERO
    marks = ",".join("?" for _ in deps)
    rows = conn.execute(
        f"SELECT deployment_id, ts, equity FROM deployment_pnl WHERE deployment_id IN ({marks}) ORDER BY ts",  # nosec B608 - placeholders / constant identifiers only
        deps,
    ).fetchall()
    if not rows:
        return _ZERO, None, _ZERO
    latest_by_dep: dict[str, Decimal] = {}
    peak_eq = _ZERO
    peak_date: str | None = None
    for r in rows:
        eq = from_db(r["equity"]) or _ZERO
        latest_by_dep[r["deployment_id"]] = eq
        total_at_ts = sum(latest_by_dep.values(), _ZERO)
        if total_at_ts > peak_eq:
            peak_eq = total_at_ts
            peak_date = str(r["ts"])[:10]
    current_eq = sum(latest_by_dep.values(), _ZERO)
    return peak_eq, peak_date, current_eq


def evaluate(db) -> list[dict[str, Any]]:
    """Evaluate all three drawdown breakers against `deployment_pnl`, persisting trips."""
    return evaluate_trips(db)[0]


def evaluate_trips(db) -> tuple[list[dict[str, Any]], list[str]]:
    """`evaluate`, plus the scopes that tripped on this evaluation (so the caller alerts once per trip)."""
    now = _now()
    out: list[dict[str, Any]] = []
    newly: list[str] = []
    with db.transaction() as conn:
        dep_rows = conn.execute("SELECT deployment_id, config_json FROM deployments WHERE mode = 'live'").fetchall()
        scopes_by_dep = {r["deployment_id"]: sleeve_for_config(json.loads(r["config_json"] or "{}")) for r in dep_rows}

        for scope, limit_f in LIMITS.items():
            limit_pct = Decimal(str(limit_f))
            existing = conn.execute("SELECT * FROM drawdown_breakers WHERE scope = ?", (scope,)).fetchone()
            peak_eq, peak_date, cur_eq = _compute_scope_equity(conn, scopes_by_dep, scope)
            prev_peak = from_db(existing["peak_equity"]) or _ZERO if existing else _ZERO
            if existing and existing["released_at"] and not existing["tripped"] and prev_peak > 0 and cur_eq > 0:
                peak_eq = max(cur_eq, prev_peak)
                peak_date = existing["peak_date"] or peak_date

            dd_pct = max(_ZERO, (peak_eq - cur_eq) / peak_eq * _HUNDRED) if peak_eq > 0 else _ZERO
            stop_equity = peak_eq * (1 - limit_pct / _HUNDRED)
            inr_to_stop = max(_ZERO, cur_eq - stop_equity) if peak_eq > 0 else _ZERO
            was_tripped = bool(existing and existing["tripped"])
            tripped = was_tripped or (peak_eq > 0 and dd_pct >= limit_pct)
            tripped_at = (existing["tripped_at"] if existing and existing["tripped_at"] else now) if tripped else None

            if existing is None:
                conn.execute(
                    "INSERT INTO drawdown_breakers (scope, peak_equity, peak_date, current_equity, drawdown_pct, limit_pct, tripped, tripped_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (scope, to_db(peak_eq), peak_date, to_db(cur_eq), to_db(dd_pct), to_db(limit_pct), 1 if tripped else 0, tripped_at, now),
                )
            else:
                if was_tripped:
                    peak_eq = max(peak_eq, prev_peak)
                    peak_date = existing["peak_date"] or peak_date
                    dd_pct = max(from_db(existing["drawdown_pct"]) or _ZERO, dd_pct)
                conn.execute(
                    "UPDATE drawdown_breakers SET peak_equity=?, peak_date=?, current_equity=?, drawdown_pct=?, limit_pct=?, tripped=?, tripped_at=?, updated_at=? WHERE scope=?",
                    (to_db(peak_eq), peak_date, to_db(cur_eq), to_db(dd_pct), to_db(limit_pct), 1 if tripped else 0, tripped_at, now, scope),
                )
            if tripped and not was_tripped:
                newly.append(scope)
                conn.execute(
                    "INSERT INTO drawdown_breaker_events (scope, action, drawdown_pct, reason, actor, ts_utc) VALUES (?, 'trip', ?, ?, 'system', ?)",
                    (scope, to_db(dd_pct), f"drawdown {dd_pct:.2f}% >= {limit_pct:.1f}% limit", now),
                )

            out.append({
                "scope": scope,
                "label": LABELS[scope],
                "limit_pct": limit_f,
                "peak_equity": _dec(peak_eq),
                "peak_date": peak_date,
                "current_equity": _dec(cur_eq),
                "drawdown_pct": float(round(dd_pct, 2)),
                "inr_to_stop": _dec(inr_to_stop),
                "tripped": tripped,
                "tripped_at": tripped_at,
                "release_phrase": f"RELEASE-{scope.upper()}",
            })
    return out, newly


def blocked_scope(items: list[dict[str, Any]], sleeve: str) -> dict[str, Any] | None:
    """The tripped breaker (account first, then the sleeve) that blocks new entries in `sleeve`, if any."""
    by_scope = {b["scope"]: b for b in items}
    for sc in ("account", sleeve):
        b = by_scope.get(sc)
        if b and b["tripped"]:
            return b
    return None


def check_allowed(db, sleeve: str) -> None:
    """Block deployment start if either `account` or `sleeve` drawdown breaker is tripped."""
    b = blocked_scope(evaluate(db), sleeve)
    if b is not None:
        sc = b["scope"]
        raise AppError(
            f"blocked by {sc} drawdown breaker ({b['drawdown_pct']:.2f}% >= {b['limit_pct']:.1f}%); release on F5 RISK",
            error_code="PRECONDITION_FAILED",
            http_status=412,
            details={"scope": sc, "drawdown_pct": b["drawdown_pct"], "limit_pct": b["limit_pct"]},
        )


def release(db, scope: str, *, typed: str, reason: str, actor: str = "api") -> dict[str, Any]:
    """Clear a tripped drawdown breaker; requires typed `RELEASE-<SCOPE>` and reason >= 10 chars."""
    sc = scope.strip().lower()
    if sc not in LIMITS:
        raise AppError(f"Unknown breaker scope {scope!r}", error_code="NOT_FOUND", http_status=404)
    expected = f"RELEASE-{sc.upper()}"
    if str(typed or "").strip().upper() != expected:
        raise AppError(f"Must type {expected} to release breaker", error_code="INVALID_PARAMS", http_status=400)
    clean_reason = str(reason or "").strip()
    if len(clean_reason) < 10:
        raise AppError("Release reason must be at least 10 characters", error_code="INVALID_PARAMS", http_status=400)

    now = _now()
    with db.transaction() as conn:
        row = conn.execute("SELECT * FROM drawdown_breakers WHERE scope = ?", (sc,)).fetchone()
        if row is None or not row["tripped"]:
            raise AppError(f"{sc} drawdown breaker is not tripped", error_code="CONFLICT", http_status=409)
        cur_eq = from_db(row["current_equity"]) or _ZERO
        dd_pct = from_db(row["drawdown_pct"]) or _ZERO
        conn.execute(
            "UPDATE drawdown_breakers SET tripped = 0, peak_equity = ?, drawdown_pct = '0', released_at = ?, release_reason = ?, updated_at = ? WHERE scope = ?",
            (to_db(cur_eq), now, clean_reason, now, sc),
        )
        conn.execute(
            "INSERT INTO drawdown_breaker_events (scope, action, drawdown_pct, reason, actor, ts_utc) VALUES (?, 'release', ?, ?, ?, ?)",
            (sc, to_db(dd_pct), clean_reason, actor, now),
        )
        conn.execute(
            "INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES (?, 'breaker.release', ?, ?, ?)",
            (actor, sc, json.dumps({"reason": clean_reason, "prev_drawdown_pct": float(dd_pct)}), now),
        )
    return next(b for b in evaluate(db) if b["scope"] == sc)
