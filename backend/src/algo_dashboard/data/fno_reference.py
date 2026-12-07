"""F&O reference data for backtests: lot-size history, expiry rules, expiry generation, contract symbols.

Lot sizes are keyed by CONTRACT EXPIRY: `effective_from` is the first expiry date on that lot, because NSE revises lots
per contract (existing near contracts keep the old lot until they expire; e.g. Nov 2024 NIFTY: Dec weeklies 25, Jan 2025
weeklies 75, the 30 Jan 2025 monthly 25). Long-dated contracts switched lot mid-life on a stated date; a backtest
trading such a far contract before its switch gets the later lot.

Both tables are EDITABLE and every row carries `verified`. The seeds are deliberately thin and flagged unverified:
lot sizes are the current values applied to all dates, and expiry rules are best-recall weekday rules (Thursday until
2025-08-31, Tuesday from 2025-09-01). A backtest that touches an unverified lot size says so in its warnings — enter
the real history in F8 (or import a CSV) and mark it verified.

Limits: holiday shifting uses `NSECalendar`, which only knows 2024–2026 holidays; earlier expiries that fell on a
holiday are not shifted. Rule weekday: 0=Mon … 6=Sun. `*` is the wildcard underlying (used for stock F&O).
"""

from __future__ import annotations

import calendar as _cal
import re
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any

from ..db import Database
from ..errors import AppError
from .calendar import NSECalendar

KINDS = ("weekly", "monthly")
DERIVATIVE_TYPES = ("FUTIDX", "OPTIDX", "FUTSTK", "OPTSTK")
MIN_EXPIRY_EVIDENCE = 3  # distinct expiry dates needed before a weekday rule is inferred
MASTER_SOURCE = "dhan-master"
MAX_LOT = 1_000_000
NO_EXPIRY = -1  # rule weekday meaning "no expiries of this kind from effective_from" (e.g. BANKNIFTY weeklies ended Nov 2024)


def _bad(msg: str) -> AppError:
    return AppError(msg, error_code="INVALID_PARAMS", http_status=400)


def _iso(d: str) -> str:
    try:
        return date.fromisoformat(str(d).strip()).isoformat()
    except ValueError as exc:
        raise _bad("dates must be YYYY-MM-DD") from exc


# ---- expiry generation -------------------------------------------------------------------------------------


def _rule_at(rules: list[dict[str, Any]], d: date) -> dict[str, Any] | None:
    best = None
    for r in sorted(rules, key=lambda r: r["effective_from"]):
        if r["effective_from"] <= d.isoformat():
            best = r
    return best


def _shift_back(d: date, cal: NSECalendar) -> date:
    """Back to the previous REGULAR session: holidays and special sessions (Muhurat's one evening hour) are not expiry days."""
    while not cal.is_trading_day(d) or cal.session_info(d).is_special:
        d -= timedelta(days=1)
    return d


def generate_expiries(rules: list[dict[str, Any]], kind: str, start: date, end: date, cal: NSECalendar) -> list[date]:
    """Expiry dates in [start, end] (weekday rule, shifted back over holidays). No applicable rule -> none."""
    out: set[date] = set()
    if kind == "weekly":
        d = start
        while d <= end + timedelta(days=7):
            r = _rule_at(rules, d)
            if r is not None and r["weekday"] != NO_EXPIRY and d.weekday() == r["weekday"]:
                out.add(_shift_back(d, cal))
            d += timedelta(days=1)
    else:
        y, m = start.year, start.month
        while (y, m) <= (end.year, end.month):
            first = date(y, m, 1)
            r = _rule_at(rules, first)
            if r is not None and r["weekday"] != NO_EXPIRY:
                last = date(y, m, _cal.monthrange(y, m)[1])
                while last.weekday() != r["weekday"]:
                    last -= timedelta(days=1)
                out.add(_shift_back(last, cal))
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return sorted(x for x in out if start <= x <= end)


# ---- contract symbols ----------------------------------------------------------------------------------------

_OPT = re.compile(r"^([A-Z0-9&]+)-(\d{2}[A-Z]{3}\d{4})-(\d+(?:\.\d+)?)-(CE|PE)$")
_FUT = re.compile(r"^([A-Z0-9&]+)-FUT-(\d{2}[A-Z]{3}\d{4})$")


def _fmt_date(d: date) -> str:
    return d.strftime("%d%b%Y").upper()


def _parse_date(s: str) -> date | None:
    try:
        return datetime.strptime(s.title(), "%d%b%Y").date()
    except ValueError:
        return None


def _master_date(value: Any) -> date | None:
    """Expiry as the master spells it: 2026-12-29, optionally with a time ('2026-12-29 14:30:00')."""
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def format_option_symbol(underlying: str, expiry: date, strike: float, option_type: str) -> str:
    k = f"{strike:.2f}".rstrip("0").rstrip(".") if float(strike) != int(strike) else str(int(strike))
    return f"{underlying.upper()}-{_fmt_date(expiry)}-{k}-{option_type.upper()}"


def format_future_symbol(underlying: str, expiry: date) -> str:
    return f"{underlying.upper()}-FUT-{_fmt_date(expiry)}"


def parse_contract_symbol(symbol: str) -> dict[str, Any] | None:
    if m := _OPT.match(symbol):
        exp = _parse_date(m.group(2))
        return None if exp is None else {"underlying": m.group(1), "kind": "OPT", "expiry": exp, "strike": float(m.group(3)), "option_type": m.group(4)}
    if m := _FUT.match(symbol):
        exp = _parse_date(m.group(2))
        return None if exp is None else {"underlying": m.group(1), "kind": "FUT", "expiry": exp, "strike": None, "option_type": None}
    return None


def near_expiry_flag(ref: FnoReference, underlying: str, day: date) -> str:
    """Module-level form of `FnoReference.near_expiry_flag` (M25.1), for callers that hold a reference store."""
    return ref.near_expiry_flag(underlying, day)


# ---- store ---------------------------------------------------------------------------------------------------------


class FnoReference:
    def __init__(self, db: Database, calendar: NSECalendar | None = None) -> None:
        self.db, self.cal = db, calendar or NSECalendar()

    # lot sizes
    def lot_sizes(self, symbol: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM lot_sizes", ()
        if symbol:
            sql, args = sql + " WHERE symbol = ?", (symbol.strip().upper(),)
        with self.db.connection() as conn:
            return [{**dict(r), "verified": bool(r["verified"])} for r in conn.execute(sql + " ORDER BY symbol, effective_from", args)]

    def set_lot_size(self, symbol: str, effective_from: str, lot_size: int, verified: bool = False, note: str = "", source: str = "manual") -> dict[str, Any]:
        sym = str(symbol or "").strip().upper()
        if not sym:
            raise _bad("symbol is required")
        eff = _iso(effective_from)
        if not (isinstance(lot_size, int) and not isinstance(lot_size, bool) and 1 <= lot_size <= MAX_LOT):
            raise _bad(f"lot_size must be a whole number in [1, {MAX_LOT}]")
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO lot_sizes (symbol, effective_from, lot_size, verified, source, note) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(symbol, effective_from) DO UPDATE SET lot_size=excluded.lot_size, verified=excluded.verified, "
                "source=excluded.source, note=excluded.note",
                (sym, eff, lot_size, int(verified), source, note or ""),
            )
        return {"symbol": sym, "effective_from": eff, "lot_size": lot_size, "verified": bool(verified), "source": source, "note": note or ""}

    def delete_lot_size(self, symbol: str, effective_from: str) -> None:
        with self.db.transaction() as conn:
            n = conn.execute("DELETE FROM lot_sizes WHERE symbol = ? AND effective_from = ?", (symbol.strip().upper(), effective_from)).rowcount
        if n == 0:
            raise AppError("Unknown lot-size entry", error_code="NOT_FOUND", http_status=404)

    def lot_size_on(self, symbol: str, when: date) -> tuple[int, bool] | None:
        with self.db.connection() as conn:
            r = conn.execute(
                "SELECT lot_size, verified FROM lot_sizes WHERE symbol = ? AND effective_from <= ? ORDER BY effective_from DESC LIMIT 1",
                (symbol.strip().upper(), when.isoformat()),
            ).fetchone()
        return None if r is None else (int(r["lot_size"]), bool(r["verified"]))

    def unverified_lot_symbols(self, symbol: str, start: date, end: date) -> list[str]:
        """[symbol] when any lot-size entry in force during [start, end] is unverified, or none covers `start`."""
        sym = symbol.strip().upper()
        entries = self.lot_sizes(sym)
        in_force = [e for e in entries if e["effective_from"] <= start.isoformat()][-1:]
        within = [e for e in entries if start.isoformat() < e["effective_from"] <= end.isoformat()]
        covering = in_force + within
        if not in_force or any(not e["verified"] for e in covering):
            return [sym]
        return []

    # expiry rules
    def expiry_rules(self, underlying: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM expiry_rules", ()
        if underlying:
            sql, args = sql + " WHERE underlying = ?", (underlying.strip().upper() if underlying != "*" else "*",)
        with self.db.connection() as conn:
            return [{**dict(r), "verified": bool(r["verified"])} for r in conn.execute(sql + " ORDER BY underlying, kind, effective_from", args)]

    def set_expiry_rule(self, underlying: str, kind: str, effective_from: str, weekday: int, verified: bool = False, source: str = "manual") -> dict[str, Any]:
        und = str(underlying or "").strip().upper()
        if not und:
            raise _bad("underlying is required (use * for the stock default)")
        if kind not in KINDS:
            raise _bad(f"kind must be one of {', '.join(KINDS)}")
        eff = _iso(effective_from)
        if not (isinstance(weekday, int) and not isinstance(weekday, bool) and (0 <= weekday <= 6 or weekday == NO_EXPIRY)):
            raise _bad("weekday must be 0 (Mon) to 6 (Sun), or -1 for no expiries of this kind from that date")
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO expiry_rules (underlying, kind, effective_from, weekday, verified, source) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(underlying, kind, effective_from) DO UPDATE SET weekday=excluded.weekday, verified=excluded.verified, source=excluded.source",
                (und, kind, eff, weekday, int(verified), source),
            )
        return {"underlying": und, "kind": kind, "effective_from": eff, "weekday": weekday, "verified": bool(verified), "source": source}

    def delete_expiry_rule(self, underlying: str, kind: str, effective_from: str) -> None:
        with self.db.transaction() as conn:
            n = conn.execute("DELETE FROM expiry_rules WHERE underlying = ? AND kind = ? AND effective_from = ?",
                             (underlying.strip().upper() if underlying != "*" else "*", kind, effective_from)).rowcount
        if n == 0:
            raise AppError("Unknown expiry rule", error_code="NOT_FOUND", http_status=404)

    def _rules_for(self, underlying: str, kind: str) -> list[dict[str, Any]]:
        own = [r for r in self.expiry_rules(underlying) if r["kind"] == kind]
        return own or [r for r in self.expiry_rules("*") if r["kind"] == kind]

    def expiries(self, underlying: str, kind: str, start: date, end: date) -> list[date]:
        """Expiry dates in [start, end]. Weekly: while weeklies run, the monthly expiry IS that week's expiry: a weekly rule
        date in the same Mon-Sun week as a monthly expiry is replaced by it (BANKNIFTY 2023-24: Wednesday weeklies, Thursday
        monthlies, no Wednesday contract in the monthly week). Same-weekday rules (NIFTY) are unaffected."""
        dates = generate_expiries(self._rules_for(underlying, kind), kind, start, end, self.cal)
        if kind != "weekly" or not dates:
            return dates
        weekly_rules = self._rules_for(underlying, "weekly")
        monthly = generate_expiries(self._rules_for(underlying, "monthly"), "monthly", start - timedelta(days=7), end + timedelta(days=7), self.cal)

        def week(d: date) -> date:
            return d - timedelta(days=d.weekday())

        def weeklies_run(d: date) -> bool:
            r = _rule_at(weekly_rules, week(d))
            return r is not None and r["weekday"] != NO_EXPIRY

        monthly_weeks = {week(m): m for m in monthly if weeklies_run(m)}
        out = {monthly_weeks.get(week(d), d) for d in dates} | {m for m in monthly_weeks.values() if start <= m <= end}
        return sorted(x for x in out if start <= x <= end)

    def expiry_for(self, underlying: str, kind: str, on_date: date, code: int = 1) -> date | None:
        """The `code`-th expiry on/after `on_date` (code 1 = nearest, including today if it is an expiry day)."""
        span = (10 if kind == "weekly" else 40) * max(code, 1) + 10
        found = self.expiries(underlying, kind, on_date, on_date + timedelta(days=span))
        return found[code - 1] if 0 < code <= len(found) else None

    def near_expiry_flag(self, underlying: str, day: date) -> str:
        """Dhan's expiryFlag for the near contract on `day`: "WEEK" while a weekly expiry falls on or after it, else "MONTH"
        (BANKNIFTY after its last weekly, 13 Nov 2024). Read from the rules table, so an edited rule changes the answer."""
        return "WEEK" if self.expiry_for(underlying.strip().upper(), "weekly", day) is not None else "MONTH"

    # ---- verification against the Dhan instrument master -------------------------------------------------------------
    def sync_from_master(self, master: Any, as_of: date) -> dict[str, Any]:
        """Cross-check lot sizes and expiry weekdays with Dhan's NSE_FNO master and record what it proves.

        The master only describes CURRENT contracts, so it can verify values from `as_of` onward and nothing earlier:
        confirmations and changes are written as NEW rows effective `as_of` (verified, source 'dhan-master'); older rows are
        left as they are, still flagged unverified. Mixed lot sizes for one underlying and underlyings with fewer than
        MIN_EXPIRY_EVIDENCE distinct expiry dates are reported, never guessed. Safe to repeat.
        """
        cols = {"underlying_symbol", "instrument", "lot_size", "sm_expiry_date", "expiry_flag"}
        if not cols <= set(master.columns):
            raise AppError("The cached NSE_FNO instrument master lacks the expected columns; re-sync it in F3",
                           error_code="PRECONDITION_FAILED", http_status=412)
        frame = master[master["instrument"].astype(str).str.upper().isin(DERIVATIVE_TYPES)].copy()
        if frame.empty:
            raise AppError("The cached NSE_FNO instrument master has no index/stock F&O rows; re-sync it in F3",
                           error_code="PRECONDITION_FAILED", http_status=412)
        frame["underlying_symbol"] = frame["underlying_symbol"].astype(str).str.strip().str.upper()
        eff = as_of.isoformat()
        return {"as_of": eff, "lot_sizes": self._sync_lots(frame, as_of, eff), "expiry_rules": self._sync_rules(frame, as_of, eff)}

    def _sync_lots(self, frame: Any, as_of: date, eff: str) -> dict[str, Any]:
        out: dict[str, Any] = {"confirmed": [], "changed": [], "added": [], "unchanged": [], "conflicts": []}
        for sym, grp in frame.groupby("underlying_symbol"):
            lots = {int(x) for x in grp["lot_size"].dropna()}
            if len(lots) != 1:
                out["conflicts"].append(sym)
                continue
            lot = lots.pop()
            if not 1 <= lot <= MAX_LOT:
                out["conflicts"].append(sym)
                continue
            current = self.lot_size_on(sym, as_of)
            if current is None:
                out["added"].append(sym)
            elif current[0] != lot:
                out["changed"].append({"symbol": sym, "was": current[0], "now": lot})
            elif current[1]:
                out["unchanged"].append(sym)
                continue
            else:
                out["confirmed"].append(sym)
            note = "Confirmed from the Dhan instrument master" if current and current[0] == lot else "From the Dhan instrument master"
            self.set_lot_size(sym, eff, lot, verified=True, note=f"{note} on {eff}; says nothing about earlier dates", source=MASTER_SOURCE)
        return {k: sorted(v, key=lambda x: x if isinstance(x, str) else x["symbol"]) for k, v in out.items()}

    def _sync_rules(self, frame: Any, as_of: date, eff: str) -> dict[str, Any]:
        out: dict[str, Any] = {"confirmed": [], "changed": [], "unchanged": [], "insufficient": []}
        dates: dict[tuple[str, str], set[date]] = {}
        for r in frame.itertuples():
            kind = {"W": "weekly", "M": "monthly"}.get(str(r.expiry_flag).strip().upper())
            d = _master_date(r.sm_expiry_date)
            if kind is None or d is None:
                continue
            und = r.underlying_symbol if str(r.instrument).upper().endswith("IDX") else "*"
            dates.setdefault((und, kind), set()).add(d)
        for (und, kind), ds in sorted(dates.items()):
            counts = Counter(d.weekday() for d in ds).most_common()
            if len(ds) < MIN_EXPIRY_EVIDENCE or (len(counts) > 1 and counts[0][1] == counts[1][1]):
                out["insufficient"].append({"underlying": und, "kind": kind, "distinct_dates": len(ds)})
                continue
            weekday = counts[0][0]
            current = _rule_at(self._rules_for(und, kind), as_of)
            if current is not None and current["weekday"] == weekday and current["verified"]:
                out["unchanged"].append({"underlying": und, "kind": kind, "weekday": weekday})
                continue
            if current is not None and current["weekday"] != weekday:
                out["changed"].append({"underlying": und, "kind": kind, "was": current["weekday"], "now": weekday})
            else:
                out["confirmed"].append({"underlying": und, "kind": kind, "weekday": weekday})
            if und != "*" and not [x for x in self.expiry_rules(und) if x["kind"] == kind]:
                for w in (x for x in self.expiry_rules("*") if x["kind"] == kind):  # an own rule overrides the wildcard: keep its history
                    self.set_expiry_rule(und, kind, w["effective_from"], w["weekday"], verified=w["verified"], source="seed-copy")
            self.set_expiry_rule(und, kind, eff, weekday, verified=True, source=MASTER_SOURCE)
        return out
