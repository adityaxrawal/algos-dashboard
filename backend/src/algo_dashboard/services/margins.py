"""Equity margin and surveillance lookups over the margin-sheet tables (M26.2), for backtests and live sizing.

Intraday (MIS) margin of a symbol = 1 / min(Dhan's intraday leverage, Settings cap). A symbol that is not on the sheet,
or whose intraday leverage is '-', trades at 1x (full cash). Where the sheet lists one symbol for two companies, the
lower leverage is used. The sheet has no history: backtests apply the latest snapshot on or before the run date to the
whole period, and say so in the run's warnings."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal


@dataclass
class IntradayMargins:
    rates: dict[str, float]
    snapshot_date: date | None
    cap: float
    missing: list[str] = field(default_factory=list)

    def warning(self) -> str:
        if self.snapshot_date is None:
            return ("Intraday leverage: no margin-sheet snapshot on file (run `algod margins-import`) - every intraday "
                    "entry was sized at 1x (full cash)")
        msg = (f"Intraday leverage from Dhan's margin sheet of {self.snapshot_date.isoformat()} (cap {self.cap:g}x) applied "
               "to the whole period - the sheet has no history")
        if self.missing:
            msg += f"; {len(self.missing)} symbol(s) not on the sheet traded at 1x, e.g. {', '.join(self.missing[:5])}"
        return msg

    def as_config(self) -> dict:
        return {"snapshot_date": self.snapshot_date.isoformat() if self.snapshot_date else None, "cap": self.cap,
                "rates": dict(self.rates)}


def latest_snapshot_date(conn, table: str, on_or_before: date | None = None) -> date | None:
    if on_or_before is None:
        row = conn.execute(f"SELECT MAX(snapshot_date) FROM {table}").fetchone()
    else:
        row = conn.execute(f"SELECT MAX(snapshot_date) FROM {table} WHERE snapshot_date <= ?", (on_or_before.isoformat(),)).fetchone()
    return date.fromisoformat(row[0]) if row and row[0] else None


def intraday_margin_rates(db, symbols: list[str], cap: float, on_or_before: date | None = None) -> IntradayMargins:
    cap_d = Decimal(str(cap))
    if cap_d < 1:
        raise ValueError("leverage cap must be >= 1")
    wanted = list(dict.fromkeys(symbols))
    with db.connection() as conn:
        day = latest_snapshot_date(conn, "equity_leverage", on_or_before)
        lev: dict[str, Decimal] = {}
        if day is not None and wanted:
            for i in range(0, len(wanted), 500):
                chunk = wanted[i:i + 500]
                rows = conn.execute(
                    f"SELECT symbol, intraday FROM equity_leverage WHERE snapshot_date = ? AND symbol IN ({','.join('?' * len(chunk))})",
                    (day.isoformat(), *chunk)).fetchall()
                for sym, raw in rows:
                    x = Decimal(raw) if raw else Decimal(1)
                    lev[sym] = min(lev.get(sym, x), x)
    rates, missing = {}, []
    for s in wanted:
        if s not in lev:
            missing.append(s)
        x = min(max(lev.get(s, Decimal(1)), Decimal(1)), cap_d)
        rates[s] = float(Decimal(1) / x)
    return IntradayMargins(rates=rates, snapshot_date=day, cap=float(cap_d), missing=missing)
