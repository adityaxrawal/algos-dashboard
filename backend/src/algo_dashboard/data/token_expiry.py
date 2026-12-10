"""The Dhan access token's expiry, read from the token itself (fix plan P2-7): no network call, no signature check.

Dhan access tokens are JWTs whose payload carries `exp` (Unix seconds). Only that claim is read; the token is never
logged, printed or returned (rule 5)."""

from __future__ import annotations

import base64
import binascii
import json
from datetime import UTC, datetime
from typing import Any

from ..clock import IST


def token_expiry(token: str) -> datetime | None:
    """`exp` of a JWT as an aware UTC datetime, or None when the token is empty or not a readable JWT."""
    parts = (token or "").split(".")
    if len(parts) != 3:
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
        return datetime.fromtimestamp(int(payload["exp"]), tz=UTC)
    except (binascii.Error, ValueError, KeyError, TypeError, OverflowError):
        return None


def token_facts(token: str, now: datetime) -> dict[str, Any]:
    """Token facts in the dashboard's shape (`api_v1/data_health._token`), from the token alone."""
    if not token:
        return {"configured": False, "valid": None, "expires_at": None, "hours_left": None}
    exp = token_expiry(token)
    if exp is None:
        return {"configured": True, "valid": None, "expires_at": None, "hours_left": None}
    hours = round((exp - now).total_seconds() / 3600.0, 2)
    return {"configured": True, "valid": hours > 0, "expires_at": exp.astimezone(IST).isoformat(), "hours_left": hours}
