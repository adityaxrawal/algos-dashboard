"""Live-trading gates (M6): pre-flight checks and the one-time confirmation token.

Every check is *blocking* for live. Nothing here places orders; it only decides whether a live
deployment may start (or resume) and records who confirmed what.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from ..config import Settings
from ..errors import AppError, sanitize_text
from . import promotion, reconciliation

TOKEN_TTL_S = 60
PHASE1_MAX_LOTS = 1
PHASE1_MAX_NOTIONAL = 50_000.0


def confirmation_phrase(strategy_id: str) -> str:
    return f"{strategy_id} LIVE"


def _check(cid: str, passed: bool, detail: str) -> dict[str, Any]:
    return {"id": cid, "passed": bool(passed), "blocking": True, "detail": detail}


def _market_open() -> tuple[bool, str]:
    import pandas as pd

    from ..data.calendar import NSECalendar

    now = pd.Timestamp.now(tz="Asia/Kolkata")
    open_now = NSECalendar().is_trading_day(now.date()) and (9, 15) <= (now.hour, now.minute) < (15, 30)
    return open_now, "market open" if open_now else "market closed (live orders only 09:15-15:30 IST on trading days)"


def live_checks(db, dep: dict[str, Any], *, kill_state: dict[str, Any], global_limits: dict[str, Any]) -> list[dict[str, Any]]:
    """The DEP-07 checklist for a live deployment (token, IP, funds, limits, market, kill switch, reconciliation, promotion)."""
    from ..ops.preflight import default_public_ip_resolver, parse_dhan_token_validity
    from . import broker as broker_svc

    s = Settings.load()
    checks = [
        _check("live_enabled", s.live_trading_enabled, "LIVE_TRADING_ENABLED=true" if s.live_trading_enabled else "LIVE_TRADING_ENABLED is not set in .env"),
        _check("credentials", s.has_dhan_credentials, "Dhan credentials present" if s.has_dhan_credentials else "Dhan credentials missing"),
    ]
    client = broker_svc.live_client() if s.has_dhan_credentials else None
    if client is not None:
        # token validity
        try:
            prof = client.profile()
            exp = parse_dhan_token_validity(prof.tokenValidity)
            if exp is None:
                checks.append(_check("token", True, "token validity not reported by Dhan"))
            else:
                hours = (exp - datetime.now(exp.tzinfo)).total_seconds() / 3600.0
                checks.append(_check("token", hours >= 2.0, f"token valid for {hours:.1f}h" + ("" if hours >= 2.0 else " (< 2h: renew first)")))
        except Exception as exc:  # noqa: BLE001
            checks.append(_check("token", False, f"profile probe failed: {sanitize_text(str(exc))}"))
        # static IP whitelist
        try:
            ips = [i for it in client.get_ip() for i in (it.primaryIP, it.secondaryIP) if i]
            mine = default_public_ip_resolver()
            checks.append(_check("static_ip", bool(mine and mine in ips), f"public IP {mine or 'unknown'} {'is' if mine in ips else 'is NOT'} whitelisted {ips}"))
        except Exception as exc:  # noqa: BLE001
            checks.append(_check("static_ip", False, f"IP check failed: {sanitize_text(str(exc))}"))
        # Dhan account kill switch
        try:
            active = str(client.kill_switch_status().killSwitchStatus or "").upper() == "ACTIVE"
            checks.append(_check("dhan_kill_switch", not active, "Dhan account kill switch ACTIVE" if active else "Dhan account kill switch inactive"))
        except Exception as exc:  # noqa: BLE001
            checks.append(_check("dhan_kill_switch", False, f"kill switch probe failed: {sanitize_text(str(exc))}"))
        # funds
        try:
            funds = client.fund_limits()
            avail = float(funds.get("availabelBalance", funds.get("availableBalance", 0)) or 0)
            need = float(dep["capital"])
            checks.append(_check("funds", avail >= need, f"available ₹{avail:,.2f} vs deployment capital ₹{need:,.2f}"))
        except Exception as exc:  # noqa: BLE001
            checks.append(_check("funds", False, f"funds probe failed: {sanitize_text(str(exc))}"))
        # fresh reconciliation against the broker
        try:
            reconciliation.reconcile(db, client.positions(), client.order_list())
        except Exception as exc:  # noqa: BLE001
            checks.append(_check("reconciled", False, f"reconciliation failed: {sanitize_text(str(exc))}"))
        else:
            ok, why = reconciliation.is_clear(db)
            checks.append(_check("reconciled", ok, why))
    # local state
    lim = global_limits["limits"]
    set_ok = lim.get("max_daily_loss") is not None and lim.get("max_open_positions") is not None
    checks.append(_check("risk_limits", set_ok, "global max daily loss and max open positions are set" if set_ok else "set global max daily loss and max open positions first (F5)"))
    mo, mo_detail = _market_open()
    checks.append(_check("market_open", mo, mo_detail))
    checks.append(_check("kill_switch", not kill_state["engaged"], "platform kill switch released" if not kill_state["engaged"] else f"engaged: {kill_state['reason']}"))
    gate = promotion.gate_status(db, dep["strategy_id"])
    checks.append(_check(
        "promotion", gate["passed"],
        f"{gate['sessions']}/{gate['required_sessions']} paper sessions; review " + (gate["review"]["decision"] if gate["review"] else "none"),
    ))
    cap = lim.get("max_position_value")
    checks.append(_check("size_cap", True, f"live minimum size: {PHASE1_MAX_LOTS} lot (derivatives) / notional cap ₹{float(cap) if cap else PHASE1_MAX_NOTIONAL:,.0f}"))
    return checks


# ---- one-time confirmation token (DEP confirmations) ------------------------------------------


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(db, dep: dict[str, Any], typed: Any, actor: str) -> dict[str, Any]:
    want = confirmation_phrase(dep["strategy_id"])
    if str(typed or "") != want:
        raise AppError(f"type exactly {want!r} to confirm", error_code="INVALID_PARAMS", http_status=400)
    token = secrets.token_urlsafe(24)
    now = datetime.now(timezone.utc)
    exp = now + timedelta(seconds=TOKEN_TTL_S)
    fmt = "%Y-%m-%dT%H:%M:%S.%fZ"
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO live_confirmations (token_hash, deployment_id, created_at, expires_at, actor) VALUES (?, ?, ?, ?, ?)",
            (_hash(token), dep["deployment_id"], now.strftime(fmt), exp.strftime(fmt), actor),
        )
        conn.execute(
            "INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES (?, 'live.confirmation', ?, ?, ?)",
            (actor, dep["deployment_id"], json.dumps({"typed": want, "capital": dep["capital"], "params": dep["params"],
                                                     "risk": dep["risk"], "expires_at": exp.strftime(fmt)}), now.strftime(fmt)),
        )
    return {"confirm_token": token, "expires_in_s": TOKEN_TTL_S, "expires_at": exp.strftime(fmt)}


def consume_token(db, deployment_id: str, token: Any) -> None:
    """Atomically burn the token; stale, wrong-deployment, reused or unknown tokens are 412."""
    if not token or not isinstance(token, str):
        raise AppError("confirm_token is required to start a live deployment", error_code="PRECONDITION_FAILED", http_status=412)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    with db.transaction() as conn:
        cur = conn.execute(
            "UPDATE live_confirmations SET used_at = ? WHERE token_hash = ? AND deployment_id = ? "
            "AND used_at IS NULL AND expires_at > ?",
            (now, _hash(token), deployment_id, now),
        )
        if cur.rowcount != 1:
            raise AppError("confirm_token is stale, already used, or not for this deployment", error_code="PRECONDITION_FAILED", http_status=412)
