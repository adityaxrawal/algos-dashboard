"""LiveWorker: the paper worker's isolation model with a real DhanBroker (orders go through the shared
rate-limited DhanClient) and the broker's quote feed. Same TradingLoop, same RiskManager gate."""

from __future__ import annotations

from typing import Any

from ..types import Instrument
from .dhan_live import DhanBroker
from .feed import DhanQuoteFeed
from .paper_worker import PaperWorker


class LiveWorker(PaperWorker):
    def __init__(self, deployment: dict[str, Any], *, client: Any, **kw: Any) -> None:
        kw.setdefault("feed", lambda instruments: DhanQuoteFeed(client, instruments))
        kw.setdefault("feed_label", "Dhan market feed")
        super().__init__(deployment, mode="live", **kw)
        self.client = client

    def _make_broker(self, capital: float, instruments: dict[str, Instrument], feed=None):
        return DhanBroker.from_dhan_client(self.client, instruments=instruments)

    def _thread_name(self) -> str:
        return f"live-{self.d['deployment_id']}"
