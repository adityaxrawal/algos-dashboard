"""Live trading preflight checklist & static IP verification (Phase 0 Q1/Q14)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import requests

from ..clock import ist_now
from ..config import Settings
from ..data.dhan_client import DhanAPIError, DhanClient

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")


def default_public_ip_resolver(timeout_s: float = 3.0) -> str | None:
    """Best-effort lookup of the home router's current public IPv4."""
    for url in ("https://api.ipify.org", "https://ifconfig.me/ip"):
        try:
            r = requests.get(url, timeout=timeout_s)
            if r.status_code == 200:
                ip = r.text.strip()
                if ip:
                    return ip
        except requests.RequestException:
            continue
    return None


def parse_dhan_token_validity(raw: str | None) -> datetime | None:
    """Parse Dhan profile `tokenValidity` (typically `DD/MM/YYYY HH:MM`) as IST."""
    if not raw:
        return None
    txt = raw.strip()
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(txt, fmt).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


@dataclass
class LivePreflightReport:
    passed: bool
    checks: dict[str, bool]
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    public_ip: str | None = None
    registered_ips: list[str] = field(default_factory=list)
    token_validity: str | None = None
    hours_until_token_expiry: float | None = None
    checked_at_ist: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def run_live_preflight(
    settings: Settings,
    *,
    dhan_client: DhanClient | None = None,
    public_ip_resolver: Callable[[], str | None] | None = None,
    require_static_ip: bool = True,
    require_smtp: bool = False,
    min_token_hours: float = 2.0,
    now: datetime | None = None,
) -> LivePreflightReport:
    """Verify all preconditions required before unlocking real-money live orders."""
    now_ist = (now.astimezone(IST) if now and now.tzinfo else (now.replace(tzinfo=IST) if now else ist_now()))
    checks: dict[str, bool] = {
        "dhan_credentials_present": settings.has_dhan_credentials,
        "live_flag_enabled": bool(settings.live_trading_enabled),
        "dhan_profile_active": False,
        "token_validity_ok": False,  # nosec B105 - check-name flag, not a secret
        "static_ip_whitelisted": not require_static_ip,
        "dhan_kill_switch_inactive": False,
        "broker_positions_flat": False,
        "smtp_configured": settings.has_smtp_credentials or (not require_smtp),
    }
    blockers: list[str] = []
    warnings: list[str] = []

    if not checks["dhan_credentials_present"]:
        blockers.append("DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN must be configured in .env")
    if not checks["live_flag_enabled"]:
        blockers.append("LIVE_TRADING_ENABLED=true is not enabled in .env")
    if not settings.has_smtp_credentials:
        msg = "Gmail SMTP alerts are not configured (SMTP_USER/SMTP_PASSWORD/SMTP_TO)"
        if require_smtp:
            blockers.append(msg)
        else:
            warnings.append(msg)

    public_ip: str | None = None
    registered_ips: list[str] = []
    token_validity_str: str | None = None
    hours_left: float | None = None

    if dhan_client is None and settings.has_dhan_credentials:
        dhan_client = DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)

    if dhan_client is not None:
        # 1) Profile + token validity
        try:
            prof = dhan_client.profile()
            token_validity_str = prof.tokenValidity
            data_plan_ok = str(prof.dataPlan or "").strip().lower() == "active"
            checks["dhan_profile_active"] = bool(data_plan_ok)
            if not data_plan_ok:
                warnings.append(f"Dhan dataPlan is {prof.dataPlan!r} (expected 'Active')")
            exp_dt = parse_dhan_token_validity(token_validity_str)
            if exp_dt is not None:
                hours_left = round((exp_dt - now_ist).total_seconds() / 3600.0, 2)
                checks["token_validity_ok"] = hours_left >= min_token_hours
                if hours_left < min_token_hours:
                    blockers.append(f"Dhan access token expires in {hours_left:.2f}h (< {min_token_hours:.1f}h); renew token first")
            else:
                checks["token_validity_ok"] = True
        except (DhanAPIError, Exception) as exc:  # noqa: BLE001
            blockers.append(f"Dhan profile probe failed: {exc}")

        # 2) Static IP check (`GET /v2/ip/getIP` vs current public egress IP)
        try:
            ip_items = dhan_client.get_ip()
            for item in ip_items:
                if item.primaryIP:
                    registered_ips.append(item.primaryIP)
                if item.secondaryIP:
                    registered_ips.append(item.secondaryIP)
            resolver = public_ip_resolver or default_public_ip_resolver
            public_ip = resolver()
            if public_ip and public_ip in registered_ips:
                checks["static_ip_whitelisted"] = True
            elif require_static_ip:
                checks["static_ip_whitelisted"] = False
                blockers.append(
                    f"Public IP {public_ip or 'UNKNOWN'} is not whitelisted in Dhan registered IPs {registered_ips}"
                )
            else:
                warnings.append(f"Public IP check skipped/mismatched ({public_ip} vs {registered_ips})")
        except (DhanAPIError, Exception) as exc:  # noqa: BLE001
            if require_static_ip:
                checks["static_ip_whitelisted"] = False
                blockers.append(f"Static IP check failed: {exc}")

        # 3) Kill switch & clean account state
        try:
            ks = dhan_client.kill_switch_status()
            active = str(ks.killSwitchStatus or "").strip().upper() == "ACTIVE"
            checks["dhan_kill_switch_inactive"] = not active
            if active:
                blockers.append("Dhan account kill switch is currently ACTIVE")
        except (DhanAPIError, Exception) as exc:  # noqa: BLE001
            blockers.append(f"Kill switch status check failed: {exc}")

        try:
            open_pos = [p for p in dhan_client.positions() if int(float(p.get("netQty", 0) or 0)) != 0]
            checks["broker_positions_flat"] = len(open_pos) == 0
            if open_pos:
                warnings.append(f"Broker currently has {len(open_pos)} pre-existing open position(s)")
        except (DhanAPIError, Exception) as exc:  # noqa: BLE001
            warnings.append(f"Could not inspect broker positions: {exc}")

    return LivePreflightReport(
        passed=len(blockers) == 0 and all(checks.values()),
        checks=checks,
        blockers=blockers,
        warnings=warnings,
        public_ip=public_ip,
        registered_ips=registered_ips,
        token_validity=token_validity_str,
        hours_until_token_expiry=hours_left,
        checked_at_ist=now_ist.isoformat(),
    )
