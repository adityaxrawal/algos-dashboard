"""Broker connection service (API_SPEC BRK-01..04).

- Status: profile-derived token validity + data plan + API reachability,
  cached (TTL 60 s) so the UI can poll without hammering Dhan.
- Credentials: **write-only** — persisted to `.env` (never echoed, never
  logged); Dhan issues access tokens manually from web.dhan.co (there is no
  renewal API — verified against docs/reference/dhan-api-docs.md), so "renew" means
  re-validating the stored token and reporting the truth.
- IP status: current egress IP vs the static IPs registered at Dhan
  (`GET /v2/ip/getIP`).
- TokenExpiryWatcher: pushes system alerts at T-60 min / T-15 min through
  the telemetry bus → RT-01, with fake-clock-friendly seams for tests.
"""

from __future__ import annotations

import logging
import os
import tempfile
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..clock import Clock, RealClock, parse_utc, utc_iso, utc_now
from ..config import Settings, _mask
from ..data.dhan_client import DhanClient
from ..errors import AppError
from ..ops.preflight import default_public_ip_resolver

logger = logging.getLogger(__name__)

CACHE_TTL_S = 60.0
_status_cache: dict[str, Any] = {"at": 0.0, "payload": None}
_cache_lock = threading.Lock()


def _utc_iso(dt: datetime) -> str:
    return utc_iso(dt)


def invalidate_cache() -> None:
    with _cache_lock:
        _status_cache["at"] = 0.0
        _status_cache["payload"] = None


def _client(settings: Settings) -> DhanClient:
    return DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)


def get_status(*, refresh: bool = False, now: float | None = None) -> dict[str, Any]:
    """BRK-01 payload. `refresh=True` forces a profile round-trip."""
    import time as _time

    settings = Settings.load()
    checked_at = utc_iso()
    if not settings.has_dhan_credentials:
        return {
            "credentials_configured": False,
            "client_id_masked": "",
            "token": {"configured": False, "valid": False},
            "data_plan": {"configured": False, "active": False},
            "api_health": {"reachable": False, "checked_at": checked_at},
            "checked_at": checked_at,
        }

    ts = _time.time() if now is None else now
    with _cache_lock:
        cached = _status_cache["payload"]
        fresh = cached is not None and (ts - float(_status_cache["at"])) < CACHE_TTL_S
    if cached is not None and fresh and not refresh:
        return cached

    payload: dict[str, Any] = {
        "credentials_configured": True,
        "client_id_masked": _mask(settings.dhan_client_id),
        "token": {"configured": True, "valid": False},
        "data_plan": {"configured": True, "active": False},
        "api_health": {"reachable": False, "checked_at": checked_at},
        "checked_at": checked_at,
    }
    try:
        prof = _client(settings).profile()
        validity_raw = getattr(prof, "tokenValidity", None)
        from ..ops.preflight import parse_dhan_token_validity

        exp = parse_dhan_token_validity(validity_raw)
        token: dict[str, Any] = {"configured": True, "valid": exp is not None, "validity": validity_raw}
        if exp is not None:
            hours_left = (exp - utc_now()).total_seconds() / 3600.0
            token["expires_at"] = _utc_iso(exp)
            token["hours_until_expiry"] = round(hours_left, 2)
            token["valid"] = hours_left > 0
        payload["token"] = token
        plan = str(getattr(prof, "dataPlan", "") or "")
        payload["data_plan"] = {
            "configured": True,
            "active": plan.strip().lower() == "active",
            "plan": plan,
            "validity": getattr(prof, "dataValidity", None),
        }
        payload["api_health"] = {"reachable": True, "checked_at": checked_at, "latency_source": "profile"}
    except Exception as exc:  # noqa: BLE001 — status must never raise
        logger.debug("broker status profile fetch failed: %s", exc)
        payload["api_health"] = {
            "reachable": False,
            "checked_at": checked_at,
            "error": type(exc).__name__,
        }

    with _cache_lock:
        _status_cache["at"] = ts
        _status_cache["payload"] = payload
    return payload


# ---- credentials (write-only) --------------------------------------------


def _validate_credentials(client_id: str, access_token: str) -> tuple[str, str]:
    cid = (client_id or "").strip()
    tok = (access_token or "").strip()
    if not cid or len(cid) > 64 or any(ch.isspace() for ch in cid):
        raise AppError("Invalid client id", error_code="INVALID_PARAMS", http_status=400, details={"client_id": "invalid"})
    if not tok or len(tok) < 8 or len(tok) > 4096 or any(ch.isspace() for ch in tok) or '"' in tok or "'" in tok:
        raise AppError(
            "Invalid access token (no whitespace/quotes, 8-4096 chars)",
            error_code="INVALID_PARAMS",
            http_status=400,
            details={"access_token": "invalid"},  # nosec B105 - validation-error label, not a secret
        )
    return cid, tok


_CREDENTIALS_GEN = {"n": 0}


def credentials_generation() -> int:
    """Bumped each time credentials are stored in this process (the sync worker resumes on a change, M32.17)."""
    return _CREDENTIALS_GEN["n"]


def _credentials_changed() -> None:
    _CREDENTIALS_GEN["n"] += 1
    try:
        from ..data.ws_feed import TELEMETRY_BUS

        TELEMETRY_BUS.emit("credentials_changed", {"generation": _CREDENTIALS_GEN["n"], "at": utc_iso()})
    except Exception:  # the bus is optional here; the generation is what the worker reads
        logger.debug("credentials_changed not emitted", exc_info=True)


def store_credentials(
    client_id: str,
    access_token: str,
    *,
    env_file: Path | None = None,
) -> dict[str, Any]:
    """BRK-02: persist credentials to `.env` (atomic) + apply to this process.

    Values are never returned or logged — only a masked summary.
    """
    cid, tok = _validate_credentials(client_id, access_token)
    path = env_file or Path(".env")

    lines: list[str] = []
    if path.exists():
        lines = path.read_text().splitlines()
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key in ("DHAN_CLIENT_ID", "DHAN_ACCESS_TOKEN"):
            out.append(f"{key}={cid if key == 'DHAN_CLIENT_ID' else tok}")
            seen.add(key)
        else:
            out.append(line)
    for key, val in (("DHAN_CLIENT_ID", cid), ("DHAN_ACCESS_TOKEN", tok)):
        if key not in seen:
            out.append(f"{key}={val}")

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent or "."), prefix=".env.")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write("\n".join(out) + "\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        os.chmod(path, 0o600)
    except OSError:  # pragma: no cover — non-POSIX
        pass

    # Apply immediately for this process (Settings.load hot-reload respects
    # explicit env vars, so set them directly).
    os.environ["DHAN_CLIENT_ID"] = cid
    os.environ["DHAN_ACCESS_TOKEN"] = tok
    invalidate_cache()
    from . import market_indices

    market_indices.invalidate_cache()
    _credentials_changed()
    return {
        "stored": True,
        "client_id_masked": _mask(cid),
        "applied_at": utc_iso(),
    }


def revalidate_token() -> dict[str, Any]:
    """BRK-03: force a fresh profile round-trip and report token truth."""
    settings = Settings.load()
    if not settings.has_dhan_credentials:
        raise AppError(
            "No credentials configured — PUT /api/v1/broker/credentials first",
            error_code="PRECONDITION_FAILED",
            http_status=412,
        )
    status = get_status(refresh=True)
    if not status["api_health"]["reachable"]:
        raise AppError(
            "Dhan API unreachable — cannot validate the token",
            error_code="UPSTREAM_ERROR",
            http_status=502,
            details=status.get("api_health", {}),
        )
    return status


def ip_status(resolver: Callable[[], str | None] | None = None) -> dict[str, Any]:
    """BRK-04: static-IP whitelist status.

    Live-verified against Dhan (2026-11-30): the endpoint returns
    `detectedIP`, `ipMatchStatus` (MATCH/MISMATCH) and `ordersAllowed` —
    Dhan's own verdict, which we prefer over a local IP comparison (our
    egress may be IPv6 where the local resolver sees IPv4).
    """
    settings = Settings.load()
    if not settings.has_dhan_credentials:
        raise AppError(
            "No credentials configured — PUT /api/v1/broker/credentials first",
            error_code="PRECONDITION_FAILED",
            http_status=412,
        )
    resolve = resolver or default_public_ip_resolver
    current_ip = resolve()
    try:
        dhan = _read_ip_items(_client(settings).get_ip())
    except Exception as exc:
        raise AppError(
            f"Could not fetch registered static IPs from Dhan: {type(exc).__name__}",
            error_code="UPSTREAM_ERROR",
            http_status=502,
        ) from exc
    return {
        "current_ip": current_ip,
        "dhan_detected_ip": dhan["detected"],
        "ip_match_status": dhan["match_status"],
        "orders_allowed": dhan["orders_allowed"],
        "registered_ips": dhan["registered"],
        "whitelisted": _whitelisted(dhan, current_ip),
        "checked_at": utc_iso(),
        "note": "Static IPs are managed on web.dhan.co → Profile → Trading & Data APIs",
    }


def _read_ip_items(items) -> dict[str, Any]:
    """Registered IPs of every item (blank / "NA" dropped); the Dhan verdict fields of the last item that has them."""
    out: dict[str, Any] = {"registered": [], "detected": None, "match_status": None, "orders_allowed": None}
    for item in items:
        for field in ("primaryIP", "secondaryIP"):
            val = getattr(item, field, None)
            if val and str(val).strip() and str(val).strip().upper() != "NA":
                out["registered"].append(str(val).strip())
        if getattr(item, "detectedIP", None):
            out["detected"] = str(item.detectedIP).strip()
        if getattr(item, "ipMatchStatus", None):
            out["match_status"] = str(item.ipMatchStatus).strip().upper()
        if getattr(item, "ordersAllowed", None) is not None:
            out["orders_allowed"] = bool(item.ordersAllowed)
    return out


def _whitelisted(dhan: dict[str, Any], current_ip: str | None) -> bool | None:
    """Prefer Dhan's own verdict (ordersAllowed, then ipMatchStatus); fall back to comparing our egress IP against the
    registered list; None when there is nothing to compare."""
    if dhan["orders_allowed"] is not None:
        return dhan["orders_allowed"]
    if dhan["match_status"] is not None:
        return dhan["match_status"] == "MATCH"
    if current_ip:
        return current_ip in dhan["registered"]
    return None


# ---- token expiry watcher -------------------------------------------------


class TokenExpiryWatcher:
    """Emits system alerts at thresholds before token expiry.

    All seams (clock, status provider, emitter) are injectable so tests drive
    it with a SimulatedClock — M2 AC: "token-expiry push appears on RT-01
    before expiry in a fake-clock test".
    """

    # (hours_before_expiry, code, level) — T-60min and T-15min per DASHBOARD_SPEC
    THRESHOLDS = ((1.0, "TOKEN_EXPIRING", "warning"), (0.25, "TOKEN_EXPIRING_CRITICAL", "critical"))

    def __init__(
        self,
        get_status_fn: Callable[..., dict[str, Any]],
        emit_fn: Callable[..., None],
        clock: Clock | None = None,
        *,
        interval_s: float = 60.0,
    ) -> None:
        self._get_status = get_status_fn
        self._emit = emit_fn
        self._clock = clock or RealClock()
        self._interval_s = interval_s
        self._emitted: set[tuple[float, str]] = set()

    def check_once(self) -> dict[str, Any] | None:
        try:
            status = self._get_status()
        except Exception:
            logger.debug("token watcher status failed", exc_info=True)
            return None
        token = (status or {}).get("token") or {}
        expires_at = token.get("expires_at")
        if not expires_at or not token.get("configured"):
            return None
        try:
            exp = parse_utc(expires_at)
        except ValueError:
            return None
        now = self._clock.now_utc()
        hours_left = (exp - now).total_seconds() / 3600.0
        if hours_left < 0:
            return None  # already-expired is surfaced by status/preflight itself

        emitted: dict[str, Any] | None = None
        for limit_h, code, level in self.THRESHOLDS:
            if hours_left > limit_h:
                continue
            key = (limit_h, expires_at)
            if key in self._emitted:
                continue
            self._emitted.add(key)
            payload = {
                "code": code,
                "message": f"Dhan access token expires in {hours_left:.1f}h (at {expires_at})",
                "hours_until_expiry": round(hours_left, 2),
                "expires_at": expires_at,
                "action": "Generate a new token on web.dhan.co and PUT /api/v1/broker/credentials",
            }
            self._emit("alert", payload, worker="system", level=level)
            emitted = payload  # most severe wins if several fire in one check
        return emitted

    def run_forever(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.check_once()
            stop.wait(self._interval_s)


def live_client() -> DhanClient:
    """Dhan client for live-path services (monkeypatchable `DhanClient` keeps tests on the fake server)."""
    return _client(Settings.load())
