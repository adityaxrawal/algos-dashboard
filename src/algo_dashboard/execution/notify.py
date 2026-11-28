"""Alerts: local logging, optional Telegram/webhook push, and durable SQLite email outbox."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

import requests

logger = logging.getLogger(__name__)


@dataclass
class Notifier:
    telegram_token: str = ""
    telegram_chat_id: str = ""
    webhook_url: str = ""
    outbox: Any = None  # optional AlertOutbox

    @classmethod
    def from_env(cls, outbox=None) -> Notifier:
        return cls(
            telegram_token=os.environ.get("TELEGRAM_BOT_TOKEN", ""),
            telegram_chat_id=os.environ.get("TELEGRAM_CHAT_ID", ""),
            webhook_url=os.environ.get("ALERT_WEBHOOK_URL", ""),
            outbox=outbox,
        )

    @property
    def enabled(self) -> bool:
        return bool((self.telegram_token and self.telegram_chat_id) or self.webhook_url or self.outbox is not None)

    def send(self, message: str, level: str = "info", dedupe_key: str | None = None) -> None:
        """Never raise: alerts must not take down the trading loop."""
        if level == "error":
            logger.error(message)
        else:
            logger.info(message)
        if self.outbox is not None:
            try:
                self.outbox.enqueue(
                    severity=level,
                    subject=message[:80],
                    body=message,
                    dedupe_key=dedupe_key,
                )
            except Exception:  # noqa: BLE001
                logger.warning("outbox enqueue failed for message: %s", message[:80])
        if not ((self.telegram_token and self.telegram_chat_id) or self.webhook_url):
            return
        try:
            if self.telegram_token and self.telegram_chat_id:
                requests.post(
                    f"https://api.telegram.org/bot{self.telegram_token}/sendMessage",
                    json={"chat_id": self.telegram_chat_id, "text": message},
                    timeout=5,
                )
            if self.webhook_url:
                requests.post(self.webhook_url, json={"text": message}, timeout=5)
        except Exception:  # noqa: BLE001 - alerting is best-effort
            logger.warning("alert delivery failed for message: %s", message[:80])

    def fill(self, strategy: str, side: str, symbol: str, qty: int, price: float) -> None:
        self.send(f"[{strategy}] FILL {side} {symbol} x{qty} @ {price:.2f}")

    def rejection(self, strategy: str, symbol: str, reason: str) -> None:
        self.send(f"[{strategy}] REJECTED {symbol}: {reason}", level="error")

    def kill_switch(self, strategy: str, reason: str) -> None:
        self.send(f"[{strategy}] KILL SWITCH: {reason}", level="error")
