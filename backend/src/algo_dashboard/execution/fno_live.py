"""F&O in paper and live: the option chain a strategy sees through `ctx.contracts`, built from Dhan's own data.

The backtest rebuilds contracts from expired-option history; here they come from the CURRENT Dhan NSE_FNO instrument master (sync it in F3):
the expiries and strikes that really exist, with Dhan's lot sizes, tick sizes and freeze quantities — nothing is derived from our editable
reference tables. Symbols use the SAME naming as the backtest (`NIFTY-29DEC2026-25800-CE`), so a strategy behaves identically in all modes.

The manager only decides WHICH contracts exist and decorates their bars with `spot`/`oi`/`iv`; prices come from the normal quote feed,
orders from the normal broker and every order still passes `execution/risk.py`. Option-chain data (OI, IV) is polled by the feed in the
process that owns the Dhan rate limiter and read here from a cache, so a slow chain call can never delay an order.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pandas as pd

from ..data.fno_margin_sample import FnoMarginRates, resolve_margin_rates
from ..data.fno_reference import (
    format_future_symbol,
    format_option_symbol,
    parse_contract_symbol,
)
from ..errors import AppError
from ..types import Instrument, Segment

logger = logging.getLogger(__name__)

MAX_CONTRACTS = 800  # stop adding strikes past this (Dhan's quote endpoint takes 1000 ids per call)
_DERIV = {"OPTIDX", "OPTSTK", "FUTIDX", "FUTSTK"}


@dataclass(frozen=True)
class Underlying:
    symbol: str
    security_id: str
    kind: str  # index | stock

    @property
    def segment(self) -> str:
        return "IDX_I" if self.kind == "index" else "NSE_EQ"


@dataclass
class LiveFnoConfig:
    underlyings: list[Underlying]
    options: bool = True
    futures: bool = False
    expiry_kind: str = "weekly"
    n_expiries: int = 1  # the nearest N expiries are loaded (the backtest's `expiry_code`)
    offsets: int = 3  # strikes either side of the at-the-money strike
    types: tuple[str, ...] = ("CE", "PE")
    allow_shorts: bool = True
    short_option_margin_pct: float = 0.15
    futures_margin_pct: float = 0.12
    expiry_exit_days: int = 1
    index_expiry_exit_days: int = 0
    # M26.5: per-underlying rates by product (deployment value > latest Dhan sample > Settings), as a backtest resolves them
    rates: FnoMarginRates = field(default_factory=FnoMarginRates)

    @classmethod
    def from_dict(cls, fno: dict[str, Any], defaults: dict[str, Any] | None = None, data_dir: Any = None) -> LiveFnoConfig:
        """From a normalised `fno` block (services.backtest.normalise_fno); unset margins/exit days fall back to the F8 defaults.
        With `data_dir`, margin rates per underlying come from the latest Dhan sample where the block sets none (M26.5)."""
        d = defaults or {}
        fno = resolve_margin_rates(fno, d, data_dir) if data_dir is not None else fno

        def pick(key: str, fallback: float) -> float:
            v = fno.get(key)
            return float(v if v is not None else d.get(key, fallback))

        return cls(
            underlyings=[Underlying(u["symbol"], str(u["security_id"]), u.get("kind", "index")) for u in fno["underlyings"]],
            options=bool(fno.get("options", True)), futures=bool(fno.get("futures", False)),
            expiry_kind=str(fno.get("expiry_kind", "weekly")), n_expiries=int(fno.get("expiry_code", 1)),
            offsets=int(fno.get("offsets", 3)), types=tuple(fno.get("types") or ("CE", "PE")),
            allow_shorts=bool(fno.get("allow_shorts", True)),
            short_option_margin_pct=pick("short_option_margin_pct", 0.15), futures_margin_pct=pick("futures_margin_pct", 0.12),
            expiry_exit_days=int(pick("expiry_exit_days", 1)), index_expiry_exit_days=int(pick("index_expiry_exit_days", 0)),
            rates=FnoMarginRates.from_fno({**fno, "short_option_margin_pct": pick("short_option_margin_pct", 0.15),
                                           "futures_margin_pct": pick("futures_margin_pct", 0.12)}),
        )


def _expiry_date(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        return None


def prepare_master(master: pd.DataFrame) -> pd.DataFrame:
    """Derivative rows of the Dhan master with parsed expiry; raises PRECONDITION_FAILED when it cannot be used."""
    need = {"underlying_symbol", "instrument", "security_id", "lot_size", "sm_expiry_date", "strike_price", "option_type"}
    if not need <= set(master.columns):
        raise AppError("The cached NSE_FNO instrument master lacks the expected columns; re-sync instruments in F3",
                       error_code="PRECONDITION_FAILED", http_status=412)
    frame = master[master["instrument"].astype(str).str.upper().isin(_DERIV)].copy()
    frame["underlying_symbol"] = frame["underlying_symbol"].astype(str).str.strip().str.upper()
    frame["instrument"] = frame["instrument"].astype(str).str.upper()
    frame["expiry"] = frame["sm_expiry_date"].map(_expiry_date)
    frame["option_type"] = frame["option_type"].astype(str).str.upper()
    return frame.dropna(subset=["expiry"])


def select_expiries(rows: pd.DataFrame, kind: str, n: int, today: date) -> list[date]:
    """The nearest `n` expiries on/after `today`. Monthly = the last expiry of each calendar month (what the master lists for them)."""
    dates = sorted({d for d in rows["expiry"] if d >= today})
    if kind == "monthly":
        last: dict[tuple[int, int], date] = {}
        for d in dates:
            last[(d.year, d.month)] = d
        dates = sorted(last.values())
    return dates[: max(n, 1)]


def _instrument(row: Any, symbol: str, margin_pct: float) -> Instrument:
    return Instrument(
        security_id=str(int(row.security_id)), symbol=symbol, segment=Segment.NSE_FNO, instrument_type=str(row.instrument),
        lot_size=max(int(row.lot_size), 1), margin_pct=margin_pct,
        tick_size=float(getattr(row, "tick_size", 0.05) or 0.05), underlying=str(row.underlying_symbol), expiry=row.expiry,
        freeze_qty=int(getattr(row, "sm_freeze_qty", 0) or 0),
    )


def build_option_contracts(rows: pd.DataFrame, underlying: str, expiries: list[date], spot: float, offsets: int, types: tuple[str, ...]) -> dict[str, Instrument]:
    """Contracts within `offsets` strikes either side of the strike nearest `spot`, per expiry."""
    out: dict[str, Instrument] = {}
    opts = rows[(rows["underlying_symbol"] == underlying) & rows["instrument"].str.startswith("OPT") & rows["option_type"].isin(types)]
    for exp in expiries:
        at = opts[opts["expiry"] == exp]
        strikes = sorted({float(s) for s in at["strike_price"] if float(s) > 0})
        if not strikes:
            continue
        mid = min(range(len(strikes)), key=lambda i: (abs(strikes[i] - spot), strikes[i]))
        keep = set(strikes[max(mid - offsets, 0): mid + offsets + 1])
        for r in at.itertuples():
            if float(r.strike_price) in keep:
                sym = format_option_symbol(underlying, exp, float(r.strike_price), r.option_type)
                out[sym] = _instrument(r, sym, 1.0)  # a long option costs its premium; short margin is handled on the underlying
    return out


def build_future_contracts(rows: pd.DataFrame, underlying: str, expiries: list[date], margin_pct: float) -> dict[str, Instrument]:
    out: dict[str, Instrument] = {}
    futs = rows[(rows["underlying_symbol"] == underlying) & rows["instrument"].str.startswith("FUT")]
    for r in futs.itertuples():
        if r.expiry in expiries:
            sym = format_future_symbol(underlying, r.expiry)
            out[sym] = _instrument(r, sym, margin_pct)
    return out


@dataclass
class _Meta:
    underlying: Underlying
    expiry: date
    strike: float
    option_type: str


@dataclass
class LiveChainManager:
    cfg: LiveFnoConfig
    master: pd.DataFrame
    feed: Any = None
    contracts: dict[str, Instrument] = field(default_factory=dict)
    _meta: dict[str, _Meta] = field(default_factory=dict)
    _watched: tuple = ()
    snapshot_ttl_s: float = 1.0
    _snap: dict = field(default_factory=dict)
    _snap_at: float = -1e9

    def __post_init__(self) -> None:
        self.master = prepare_master(self.master)

    # ---- queries ------------------------------------------------------------------------------------------------------------
    def underlying_symbols(self) -> list[str]:
        return [u.symbol for u in self.cfg.underlyings]

    def is_contract(self, symbol: str) -> bool:
        return symbol in self.contracts

    # ---- discovery ----------------------------------------------------------------------------------------------------------
    def refresh(self, prices: dict[str, float], today: date, keep: set[str] = frozenset()) -> tuple[dict[str, Instrument], list[str]]:
        """(new contracts, expired symbols to drop). `keep` = symbols with a position or open order: never reported expired."""
        new: dict[str, Instrument] = {}
        specs: list[tuple[str, str, str]] = []
        for u in self.cfg.underlyings:
            rows = self.master[self.master["underlying_symbol"] == u.symbol]
            if rows.empty:
                logger.warning("no F&O contracts for %s in the Dhan master", u.symbol)
                continue
            opt_rows = rows[rows["instrument"].str.startswith("OPT")]
            expiries = select_expiries(opt_rows if not opt_rows.empty else rows, self.cfg.expiry_kind, self.cfg.n_expiries, today)
            if self.cfg.options:
                specs += [(u.security_id, u.segment, e.isoformat()) for e in expiries]
                spot = prices.get(u.symbol)
                if spot and spot > 0:
                    found = build_option_contracts(rows, u.symbol, expiries, float(spot), self.cfg.offsets, self.cfg.types)
                    for sym, inst in found.items():
                        if sym not in self.contracts and len(self.contracts) + len(new) < MAX_CONTRACTS:
                            new[sym] = inst
                            info = parse_contract_symbol(sym)
                            if info is not None:
                                self._meta[sym] = _Meta(u, info["expiry"], float(info["strike"]), info["option_type"])
            if self.cfg.futures:
                fut_expiries = select_expiries(rows[rows["instrument"].str.startswith("FUT")], "monthly", self.cfg.n_expiries, today)
                for sym, inst in build_future_contracts(rows, u.symbol, fut_expiries, self.cfg.rates.future(u.symbol, "MARGIN")).items():
                    if sym not in self.contracts:
                        new[sym] = inst
        self.contracts.update(new)
        expired = [s for s, i in self.contracts.items() if i.expiry is not None and i.expiry < today and s not in keep]
        for s in expired:
            del self.contracts[s]
            self._meta.pop(s, None)
        self._watch(specs)
        return new, expired

    def _watch(self, specs: list[tuple[str, str, str]]) -> None:
        key = tuple(sorted(set(specs)))
        if key != self._watched and key and self.feed is not None and hasattr(self.feed, "watch_option_chains"):
            self.feed.watch_option_chains(list(key))
            self._watched = key

    # ---- bar decoration -----------------------------------------------------------------------------------------------------
    def enrich(self, symbol: str, prices: dict[str, float]) -> dict[str, float]:
        """`spot` (+ `oi`, `iv` once the chain cache has the strike) for a contract's bar; {} for anything else."""
        meta = self._meta.get(symbol)
        if meta is None:
            return {}
        out: dict[str, float] = {}
        snap = self._snapshot()
        chain = snap.get(f"{meta.underlying.security_id}|{meta.expiry.isoformat()}")
        spot = prices.get(meta.underlying.symbol) or (chain or {}).get("spot")
        if spot:
            out["spot"] = float(spot)
        leg = ((chain or {}).get("strikes", {}).get(meta.strike) or {}).get(meta.option_type)
        if leg:
            for src, dst in (("oi", "oi"), ("iv", "iv")):
                if leg.get(src) is not None:
                    out[dst] = float(leg[src])
        return out

    def _snapshot(self) -> dict[str, dict]:
        """The feed's cached chains, re-read at most once per `snapshot_ttl_s` (a call crosses a process boundary when isolated)."""
        if self.feed is None or not hasattr(self.feed, "option_chain_snapshot"):
            return {}
        if time.monotonic() - self._snap_at >= self.snapshot_ttl_s:
            try:
                self._snap = self.feed.option_chain_snapshot() or {}
            except Exception:
                logger.warning("option chain snapshot unavailable", exc_info=True)
                self._snap = {}
            self._snap_at = time.monotonic()
        return self._snap

    def enrich_bar(self, symbol: str, bar: pd.Series, prices: dict[str, float]) -> pd.Series:
        extra = self.enrich(symbol, prices)
        if not extra:
            return bar
        return pd.Series({**bar.to_dict(), **extra}, name=bar.name)
