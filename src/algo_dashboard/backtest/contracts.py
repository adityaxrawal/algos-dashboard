"""ContractBook — the option chain as a strategy sees it at `ctx.now` (backtest).

Contracts are fixed-strike symbols rebuilt from Dhan's relative-strike series (data/fno_data.py). A contract is part of
the chain only while it has a bar AT `now`: when spot moves, strikes enter and leave the fetched ATM window, and the
book never reports a price older than the current bar.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

import pandas as pd

from ..data.fno_reference import parse_contract_symbol
from ..types import Instrument


def _opt(row: pd.Series, col: str) -> float | None:
    return float(row[col]) if col in row.index and pd.notna(row[col]) else None


@dataclass(frozen=True)
class ContractQuote:
    symbol: str
    underlying: str
    expiry: date
    strike: float
    option_type: str
    price: float
    volume: float
    oi: float | None
    iv: float | None
    spot: float | None
    lot_size: int


class ContractBook:
    def __init__(self, instruments: dict[str, Instrument], history: dict[str, pd.DataFrame], now: pd.Timestamp, today: date | None = None) -> None:
        self.instruments, self.history, self.now = instruments, history, now
        self.today = today or now.date()

    def _live(self, underlying: str) -> list[ContractQuote]:
        out: list[ContractQuote] = []
        for sym, inst in self.instruments.items():
            if inst.underlying != underlying.upper() or inst.expiry is None or inst.expiry < self.today:
                continue
            info = parse_contract_symbol(sym)
            frame = self.history.get(sym)
            if info is None or info["kind"] != "OPT" or frame is None or frame.empty or frame.index[-1] != self.now:
                continue
            row = frame.iloc[-1]
            out.append(ContractQuote(sym, info["underlying"], info["expiry"], float(info["strike"]), info["option_type"],
                                     float(row["close"]), float(row.get("volume", 0.0) or 0.0), _opt(row, "oi"), _opt(row, "iv"), _opt(row, "spot"), inst.lot_size))
        return sorted(out, key=lambda c: (c.expiry, c.option_type, c.strike))

    def spot(self, underlying: str) -> float | None:
        best: tuple[pd.Timestamp, float] | None = None
        for sym, inst in self.instruments.items():
            frame = self.history.get(sym)
            if inst.underlying != underlying.upper() or frame is None or frame.empty or "spot" not in frame.columns:
                continue
            v = frame["spot"].iloc[-1]
            if pd.notna(v) and v > 0 and (best is None or frame.index[-1] > best[0]):
                best = (frame.index[-1], float(v))
        return None if best is None else best[1]

    def chain(self, underlying: str, expiry: date | None = None, option_type: str | None = None) -> list[ContractQuote]:
        return [c for c in self._live(underlying)
                if (expiry is None or c.expiry == expiry) and (option_type is None or c.option_type == option_type.upper())]

    def nearest_expiry(self, underlying: str) -> date | None:
        exps = sorted({c.expiry for c in self._live(underlying)})
        return exps[0] if exps else None

    def atm(self, underlying: str, option_type: str = "CE", expiry: date | None = None, offset: int = 0) -> str | None:
        """Symbol of the strike nearest spot (+`offset` strikes) for the given/nearest expiry; None if unavailable."""
        spot = self.spot(underlying)
        exp = expiry or self.nearest_expiry(underlying)
        if spot is None or exp is None:
            return None
        chain = self.chain(underlying, exp, option_type)
        if not chain:
            return None
        nearest = min(range(len(chain)), key=lambda i: (abs(chain[i].strike - spot), chain[i].strike))
        j = nearest + offset
        return chain[j].symbol if 0 <= j < len(chain) else None

    def as_dict(self) -> dict[str, Any]:  # for diagnostics
        return {"now": self.now.isoformat(), "n_instruments": len(self.instruments)}
