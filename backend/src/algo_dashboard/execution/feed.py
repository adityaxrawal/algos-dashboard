"""Market data feeds for the trading loop.

QuoteFeed is the seam: the runner polls it every few seconds and never talks to
Dhan directly, so tests drive the loop with a fake feed.

Volume semantics: `Quote.volume` is the *traded volume delta since the previous
poll* (not Dhan's cumulative day volume). The feed converts cumulative counters
to deltas so LiveBarBuilder can accumulate true per-bar volume.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Protocol

import pandas as pd

from ..data.dhan_client import DhanAuthError, DhanClient
from ..types import Instrument

logger = logging.getLogger(__name__)


@dataclass
class Quote:
    symbol: str
    ltp: float
    volume: float | None = None  # delta since previous poll (not cumulative)
    ts: pd.Timestamp | None = None


class QuoteFeed(Protocol):
    def fetch(self, symbols: list[str]) -> dict[str, Quote]:
        ...

    def history(self, symbol: str, interval_min: int, from_date: str, to_date: str) -> pd.DataFrame:
        """Minute candles for warmup (best effort)."""
        ...

    def daily_history(self, symbol: str, from_date: str, to_date: str) -> pd.DataFrame:
        """Daily candles for warmup (best effort)."""
        ...


class DhanQuoteFeed:
    """Polls Dhan marketfeed snapshots and serves intraday candles for warmup."""

    def __init__(self, client: DhanClient, instruments: dict[str, Instrument]) -> None:
        self.client = client
        self.instruments = instruments
        self._prev_cum_vol: dict[str, float] = {}
        self._chain_specs: list[tuple[str, str, str]] = []  # (underlying_scrip, segment, expiry)
        self._chains: dict[str, dict] = {}
        self._chain_lock = threading.Lock()
        self._chain_thread: threading.Thread | None = None
        self._chain_stop = threading.Event()

    def register_instruments(self, items: dict[str, Instrument]) -> None:
        """Contracts discovered after start (option chains): quote them from the next poll."""
        self.instruments.update(items)

    # ---- option chains: polled HERE (the process that owns the rate limiter), read by the loop from a cache -----------------
    def watch_option_chains(self, specs: list[tuple[str, str, str]], interval_s: float = 20.0) -> None:
        """Keep these (underlying_scrip, segment, expiry) chains fresh in a background thread; replaces the watch list."""
        with self._chain_lock:
            self._chain_specs = [tuple(x) for x in specs]  # type: ignore[misc]
            if self._chain_thread is None or not self._chain_thread.is_alive():
                self._chain_stop.clear()
                self._chain_thread = threading.Thread(target=self._chain_loop, args=(float(interval_s),), daemon=True, name="option-chains")
                self._chain_thread.start()

    def stop_option_chains(self) -> None:
        self._chain_stop.set()

    def option_chain_snapshot(self) -> dict[str, dict]:
        """Latest parsed chains keyed `"<scrip>|<expiry>"` (each with `spot`, `strikes`, `fetched_at`); {} until the first poll lands."""
        with self._chain_lock:
            return {k: dict(v) for k, v in self._chains.items()}

    def _chain_loop(self, interval_s: float) -> None:
        last: dict[str, float] = {}
        while not self._chain_stop.is_set():
            with self._chain_lock:
                specs = list(self._chain_specs)
            did = False
            for scrip, seg, expiry in specs:
                key = f"{scrip}|{expiry}"
                if time.monotonic() - last.get(key, -1e9) < interval_s:
                    continue
                last[key] = time.monotonic()
                did = True
                try:
                    chain = self.client.option_chain(scrip, seg, expiry)  # rate-limited to 1 request / 3 s by the shared limiter
                except DhanAuthError:
                    logger.error("option chain: Dhan rejected the credentials")
                    continue
                except Exception:
                    logger.warning("option chain fetch failed for %s", key, exc_info=True)
                    continue
                chain["fetched_at"] = time.time()
                with self._chain_lock:
                    self._chains[key] = chain
                if self._chain_stop.is_set():
                    return
            if not did:
                self._chain_stop.wait(0.5)

    def fetch(self, symbols: list[str]) -> dict[str, Quote]:
        request: dict[str, list[str]] = {}
        for sym in symbols:
            inst = self.instruments.get(sym)
            if inst is None:
                continue
            seg = self._segment(inst)
            request.setdefault(seg, []).append(str(inst.security_id))

        out: dict[str, Quote] = {}
        # quote carries volume; fall back to ltp when quote is unavailable
        for endpoint in ("quote", "ltp"):
            if not request:
                break
            try:
                body = getattr(self.client, endpoint)(request)
            except DhanAuthError:
                raise
            except Exception:
                logger.warning("Dhan %s fetch failed", endpoint, exc_info=True)
                continue
            data = body.get("data", {}) if isinstance(body, dict) else {}
            for seg, entries in data.items():
                if not isinstance(entries, dict):
                    continue
                for sec_id, payload in entries.items():
                    sym = self._symbol_for(sec_id, seg)
                    if sym is None or not isinstance(payload, dict):
                        continue
                    ltp = None
                    for key in ("last_price", "ltp", "LTP"):
                        if key in payload and payload[key] is not None:
                            ltp = payload[key]
                            break
                    if ltp is None:
                        continue
                    quote = out.get(sym) or Quote(symbol=sym, ltp=float(ltp))
                    quote.ltp = float(ltp)
                    delta = self._volume_delta(sym, payload)
                    if delta is not None:
                        quote.volume = delta
                    out[sym] = quote
            if out:
                break
        return out

    def history(self, symbol: str, interval_min: int, from_date: str, to_date: str) -> pd.DataFrame:
        inst = self.instruments.get(symbol)
        try:
            return self.client.intraday_minute(
                security_id=str(inst.security_id) if inst else symbol,
                exchange_segment=self._segment(inst) if inst else "NSE_EQ",
                instrument=inst.instrument_type if inst else "EQUITY",
                from_date=from_date,
                to_date=to_date,
                interval=interval_min,
            )
        except DhanAuthError:
            raise
        except Exception:
            logger.warning("Dhan history fetch failed for %s", symbol, exc_info=True)
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    def daily_history(self, symbol: str, from_date: str, to_date: str) -> pd.DataFrame:
        inst = self.instruments.get(symbol)
        if inst is None:
            from ..data.instruments import INDEX_SEEDS

            inst = INDEX_SEEDS.get(symbol.upper())
        try:
            return self.client.historical_daily(
                security_id=str(inst.security_id) if inst else symbol,
                exchange_segment=self._segment(inst) if inst else "NSE_EQ",
                instrument=inst.instrument_type if inst else "EQUITY",
                from_date=from_date,
                to_date=to_date,
            )
        except DhanAuthError:
            raise
        except Exception:
            logger.warning("Dhan daily history fetch failed for %s", symbol, exc_info=True)
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    # ---- internals --------------------------------------------------------

    @staticmethod
    def _segment(inst: Instrument) -> str:
        return inst.segment.value

    def _volume_delta(self, sym: str, payload: dict) -> float | None:
        """Convert Dhan's cumulative day volume into a per-poll delta."""
        cum = payload.get("volume")
        if cum is None:
            return None
        try:
            cum = float(cum)
        except (TypeError, ValueError):
            return None
        prev = self._prev_cum_vol.get(sym)
        self._prev_cum_vol[sym] = cum
        if prev is None:
            return 0.0  # first poll: baseline only, delta unknown
        return max(0.0, cum - prev)

    def _symbol_for(self, security_id: str, segment: str) -> str | None:
        for sym, inst in self.instruments.items():
            want_seg = self._segment(inst)
            if str(inst.security_id) == str(security_id) and want_seg == segment:
                return sym
        return None


class FakeQuoteFeed:
    """Deterministic feed for tests and the demo mode."""

    def __init__(self, prices: dict[str, float], history: dict[str, pd.DataFrame] | None = None) -> None:
        self.prices = dict(prices)
        self.history_frames = history or {}
        self.calls = 0

    def register_instruments(self, items: dict) -> None:
        self.registered = {**getattr(self, "registered", {}), **items}

    def watch_option_chains(self, specs: list, interval_s: float = 20.0) -> None:
        self.watched = list(specs)

    def option_chain_snapshot(self) -> dict[str, dict]:
        return dict(getattr(self, "chains", {}))

    def fetch(self, symbols: list[str]) -> dict[str, Quote]:
        self.calls += 1
        return {
            sym: Quote(symbol=sym, ltp=self.prices[sym], ts=pd.Timestamp.now(tz="Asia/Kolkata"))
            for sym in symbols
            if sym in self.prices
        }

    def history(self, symbol: str, interval_min: int, from_date: str, to_date: str) -> pd.DataFrame:
        return self.history_frames.get(symbol, pd.DataFrame(columns=["open", "high", "low", "close", "volume"]))

    def daily_history(self, symbol: str, from_date: str, to_date: str) -> pd.DataFrame:
        return self.history_frames.get(symbol, pd.DataFrame(columns=["open", "high", "low", "close", "volume"]))


class SimulatedQuoteFeed:
    """Seeded random-walk quotes for demos and end-to-end UI tests (opt-in: ``SIMULATED_FEED=true``).

    Never used implicitly: with no Dhan credentials and the flag off, paper pre-flight fails instead.
    """

    LABEL = "SIMULATED quote feed (not market data)"

    def __init__(self, instruments: dict[str, Instrument], base_price: float = 100.0, seed: int = 7) -> None:
        import random

        self._rng = random.Random(seed)  # nosec B311 - seeded simulated prices, not security
        self._px = {s: base_price for s in instruments}

    def fetch(self, symbols: list[str]) -> dict[str, Quote]:
        now = pd.Timestamp.now(tz="Asia/Kolkata")
        out: dict[str, Quote] = {}
        for s in symbols:
            if s not in self._px:
                continue
            self._px[s] = max(1.0, self._px[s] * (1 + self._rng.gauss(0, 0.002)))
            out[s] = Quote(symbol=s, ltp=round(self._px[s], 2), volume=100.0, ts=now)
        return out

    def history(self, symbol: str, interval_min: int, from_date: str, to_date: str) -> pd.DataFrame:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    def daily_history(self, symbol: str, from_date: str, to_date: str) -> pd.DataFrame:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
