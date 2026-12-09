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
        row = conn.execute(f"SELECT MAX(snapshot_date) FROM {table}").fetchone()  # nosec B608 - placeholders / constant identifiers only
    else:
        row = conn.execute(f"SELECT MAX(snapshot_date) FROM {table} WHERE snapshot_date <= ?", (on_or_before.isoformat(),)).fetchone()  # nosec B608 - placeholders / constant identifiers only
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
                    f"SELECT symbol, intraday FROM equity_leverage WHERE snapshot_date = ? AND symbol IN ({','.join('?' * len(chunk))})",  # nosec B608 - placeholders / constant identifiers only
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


# ---- surveillance lists (M26.4) -----------------------------------------------------------------------------------------


def _listed(conn, day: str) -> dict[str, str]:
    """NSE symbol -> 'EXCH LIST stage' for one snapshot. NSE rows by symbol; BSE rows by ISIN through the leverage table's
    symbol<->ISIN map (BSE codes are not NSE symbols), else by symbol when the row has no ISIN (the SMS list)."""
    by_isin: dict[str, list[str]] = {}
    for sym, isin in conn.execute(
            "SELECT symbol, isin FROM equity_leverage WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM equity_leverage "
            "WHERE snapshot_date <= ?)", (day,)):
        by_isin.setdefault(isin, []).append(sym)
    out: dict[str, str] = {}
    for exch, lst, sym, isin, stage in conn.execute(
            "SELECT exchange, list, symbol, isin, stage FROM surveillance WHERE snapshot_date = ? ORDER BY exchange DESC, list",
            (day,)):
        what = f"{exch} {lst}" + (f" {stage}" if stage else "")
        targets = [sym] if exch == "NSE" else (by_isin.get(isin, []) if isin else [sym])
        for t in targets:
            out[t] = f"{out[t]}; {what}" if t in out else what
    return out


def surveillance_snapshots(db, until: date) -> list[tuple[date, dict[str, str]]]:
    """Every surveillance snapshot up to `until`, oldest first, as (date, {NSE symbol: description})."""
    with db.connection() as conn:
        days = [r[0] for r in conn.execute("SELECT DISTINCT snapshot_date FROM surveillance WHERE snapshot_date <= ? "
                                           "ORDER BY snapshot_date", (until.isoformat(),))]
        return [(date.fromisoformat(d), _listed(conn, d)) for d in days]


def surveillance_on(db, day: date) -> dict[str, str]:
    """{NSE symbol: description} of the latest snapshot on or before `day`; {} before the first import."""
    with db.connection() as conn:
        snap = latest_snapshot_date(conn, "surveillance", day)
        return _listed(conn, snap.isoformat()) if snap else {}


class SurveillanceUniverse:
    """Wraps a run's universe (or all its symbols) and drops listed stocks on dates on/after the snapshot that lists them.
    The lists have no history: before the first snapshot nothing is dropped."""

    def __init__(self, inner, symbols: list[str], snapshots: list[tuple[date, dict[str, str]]]) -> None:
        self.inner, self.symbols, self.snapshots = inner, sorted(symbols), snapshots
        self._days = [d for d, _ in snapshots]

    def excluded_at(self, when: date) -> dict[str, str]:
        import bisect

        i = bisect.bisect_right(self._days, when) - 1
        return self.snapshots[i][1] if i >= 0 else {}

    def members_at(self, when: date) -> list[str]:
        base = self.inner.members_at(when) if self.inner is not None else self.symbols
        out = self.excluded_at(when)
        return [s for s in base if s not in out]

    def __getattr__(self, name):  # diagnostics() etc. of the wrapped universe
        if self.inner is None:
            raise AttributeError(name)
        return getattr(self.inner, name)


def master_surveillance_flags(data_dir) -> dict[str, str]:
    """{NSE symbol: description} for NSE_EQ rows of Dhan's instrument master whose ASM_GSM_FLAG is not 'N' (Dhan does
    not document the codes Y/R/P; any of them is treated as listed). {} when the master is not cached."""
    from pathlib import Path

    import pandas as pd

    path = Path(data_dir) / "instruments" / "NSE_EQ.csv"
    if not path.exists():
        return {}
    frame = pd.read_csv(path, low_memory=False, dtype=str)
    frame.columns = [c.strip().lower().replace(" ", "_") for c in frame.columns]
    sym = next((c for c in ("underlying_symbol", "trading_symbol", "sem_trading_symbol") if c in frame.columns), None)
    if sym is None or "asm_gsm_flag" not in frame.columns:
        return {}
    flagged = frame[frame["asm_gsm_flag"].fillna("N").str.strip().str.upper() != "N"]
    return {str(r[sym]).strip().upper(): f"Dhan master ASM/GSM flag {str(r['asm_gsm_flag']).strip().upper()}"
            for _, r in flagged.iterrows()}
