"""Dhan account & connectivity service for the algo dashboard."""

from __future__ import annotations

import logging
from typing import Any

from ..config import Settings
from .dhan_client import DhanClient

logger = logging.getLogger(__name__)


class DhanMarketService:
    """Dhan credential status and account snapshot service over DhanClient."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings.load()
        self._client: DhanClient | None = None

    def _get_client(self) -> DhanClient | None:
        self.settings = Settings.load()
        if not self.settings.has_dhan_credentials:
            return None
        if self._client is None:
            self._client = DhanClient(
                self.settings.dhan_client_id,
                self.settings.dhan_access_token,
                self.settings.api_base,
            )
        return self._client

    def status(self) -> dict[str, Any]:
        """Return Dhan credential & connectivity status without leaking secrets."""
        self.settings = Settings.load()
        has_creds = self.settings.has_dhan_credentials
        connected = False
        error = None
        if has_creds:
            try:
                client = self._get_client()
                if client is not None:
                    client.fund_limits()
                    connected = True
            except Exception as exc:  # noqa: BLE001
                error = str(exc)
        inst_dir = self.settings.data_dir / "instruments"
        cached_segments = (
            sorted(p.stem for p in inst_dir.glob("*.csv")) if inst_dir.exists() else []
        )
        return {
            "has_credentials": has_creds,
            "connected": connected,
            "client_id_masked": (
                f"***{self.settings.dhan_client_id[-4:]}"
                if len(self.settings.dhan_client_id) >= 4
                else ("***" if has_creds else "")
            ),
            "live_trading_enabled": self.settings.live_trading_enabled,
            "cached_instruments": cached_segments,
            "error": error,
        }

    def account_snapshot(self) -> dict[str, Any]:
        """Fetch live Dhan funds, positions, holdings, and today's orders."""
        client = self._get_client()
        if client is None:
            return {
                "connected": False,
                "error": "Dhan credentials not configured in .env",
                "funds": {},
                "positions": [],
                "holdings": [],
                "orders": [],
            }
        try:
            funds_raw = client.fund_limits()
            funds = funds_raw.get("data", funds_raw) if isinstance(funds_raw, dict) else {}
            positions = client.positions()
            holdings = client.holdings()
            orders = client.order_list()
            return {
                "connected": True,
                "error": None,
                "funds": funds,
                "positions": positions,
                "holdings": holdings,
                "orders": orders,
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("Dhan account snapshot failed: %s", exc)
            return {
                "connected": False,
                "error": str(exc),
                "funds": {},
                "positions": [],
                "holdings": [],
                "orders": [],
            }
