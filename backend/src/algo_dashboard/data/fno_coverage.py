"""M25.4 — what the option cache can price: per session x offset x type, and per PROBE (one grid point's legs).

Dhan serves option series relative to spot (ATM±N, N = 10 for near-expiry index options), so a fixed strike chosen at
entry is only priceable while it stays within N strikes of the moving ATM. A probe says when a position is entered and
left and which legs it holds; an entry is COVERED when, on every session from entry to exit, each leg's strike stays in
the window and has bars on at least 95 % of the ATM series' minutes (`covered`, the gate's figure). `priceable` drops the
window rule: bars at entry and exit and <= 5 % of minutes missing (a leg that leaves the window briefly still counts). Probes are data (a JSON file kept with the
strategies, `DEFAULT_PROBES`), so this module names no strategy.

Leg kinds: `{"type": "CE", "offset": 2}` (ATM at entry + 2 strikes) or `{"type": "PE", "delta": 0.2, "wing": 3}` (the
strike whose Black-Scholes |delta| at entry, from the bar's IV and spot, is nearest 0.2; then 3 strikes further OTM).
When the nearest strike is at the window's edge and its |delta| is still above target + 0.025, the target lies beyond
the window and the entry is uncovered. Rate 0 in the delta (selection only; the strategies compute their own).

Entries: every session, or with `sessions_before_expiry: k` the k-th session before the near expiry; exit the same
session, or the k-th session before expiry. `skip_expiry_day: ["WEEK"|"MONTH"]` skips entries on expiry day for that
expiry kind. Written by `algod fno-coverage` to `data/reports/fno-coverage-<UL>-<date>.json` for the gate (M27.7).
"""

from __future__ import annotations

import json
import re
from collections import Counter, OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from ..backtest.options_model import bs_greeks, strike_step_for
from .fno_data import MissingLedger, cache_key, label
from .fno_reference import FnoReference

DEFAULT_PROBES = Path(__file__).resolve().parents[1] / "strategies" / "_shared" / "coverage_probes.json"
THRESHOLD_PCT = 95.0
MAX_MISSING_SHARE = 0.05
DELTA_TOLERANCE = 0.025
MAX_LISTED = 200
END_SLACK = pd.Timedelta(minutes=5)
_TIME = re.compile(r"^\d{2}:\d{2}$")


@dataclass(frozen=True)
class Leg:
    type: str
    offset: int | None = None
    delta: float | None = None
    wing: int = 0

    @property
    def name(self) -> str:
        if self.offset is not None:
            return f"{self.type}@{self.offset:+d}" if self.offset else f"{self.type}@0"
        return f"{self.type}d{self.delta:g}" + (f"+{self.wing}" if self.wing else "")


@dataclass(frozen=True)
class Probe:
    id: str
    entry_time: time
    exit_time: time
    legs: tuple[Leg, ...]
    entry_before_expiry: int | None = None
    exit_before_expiry: int | None = None
    skip_expiry_day: tuple[str, ...] = ()
    grid_points: tuple[str, ...] = ()
    strategy: str | None = None  # plugin id whose gate this probe guards (M27.7); set with the prereg (M28)

    @classmethod
    def parse(cls, raw: dict[str, Any]) -> Probe:
        pid = str(raw.get("id") or "").strip()
        if not pid:
            raise ValueError("probe needs an id")

        def tm(part: str) -> time:
            v = str((raw.get(part) or {}).get("time", ""))
            if not _TIME.match(v):
                raise ValueError(f"{pid}: {part}.time must be HH:MM")
            return time.fromisoformat(v)

        def k(part: str) -> int | None:
            v = (raw.get(part) or {}).get("sessions_before_expiry")
            if v is not None and (not isinstance(v, int) or v < 0):
                raise ValueError(f"{pid}: {part}.sessions_before_expiry must be a whole number >= 0")
            return v

        entry_t, exit_t = tm("entry"), tm("exit")
        legs = []
        for leg in raw.get("legs") or []:
            typ = str(leg.get("type", "")).upper()
            if typ not in ("CE", "PE"):
                raise ValueError(f"{pid}: leg type must be CE or PE")
            if ("offset" in leg) == ("delta" in leg):
                raise ValueError(f"{pid}: a leg has either offset or delta")
            if "delta" in leg and not 0 < float(leg["delta"]) < 1:
                raise ValueError(f"{pid}: delta must be between 0 and 1")
            legs.append(Leg(typ, int(leg["offset"]) if "offset" in leg else None,
                            float(leg["delta"]) if "delta" in leg else None, int(leg.get("wing", 0))))
        if not legs:
            raise ValueError(f"{pid}: legs must not be empty")
        skip = tuple(str(x).upper() for x in raw.get("skip_expiry_day") or [])
        if not set(skip) <= {"WEEK", "MONTH"}:
            raise ValueError(f"{pid}: skip_expiry_day takes WEEK and/or MONTH")
        return cls(pid, entry_t, exit_t, tuple(legs), k("entry"), k("exit"), skip, tuple(raw.get("grid_points") or ()),
                   str(raw["strategy"]).strip() if raw.get("strategy") else None)


def load_probes(path: str | Path) -> list[Probe]:
    body = json.loads(Path(path).read_text())
    probes = [Probe.parse(p) for p in body.get("probes", [])]
    ids = [p.id for p in probes]
    if len(ids) != len(set(ids)):
        raise ValueError("probe ids must be unique")
    return probes


# ---- one session from the cache ---------------------------------------------------------------------------------


@dataclass
class _Session:
    day: date
    flag: str
    expiry: date | None
    step: float
    atm: pd.Series  # timestamp -> ATM strike (offset-0 series)
    contracts: dict[tuple[str, float], pd.DataFrame]
    status: dict[str, list[str]]  # "empty" / "not_fetched" -> series labels


class _Sessions:
    def __init__(self, cache: Path, ref: FnoReference, und: str, offsets: int, interval: int) -> None:
        self.cache, self.ref, self.und, self.offsets, self.interval = cache, ref, und, offsets, interval
        self.ledger = MissingLedger(cache)
        self._lru: OrderedDict[date, _Session] = OrderedDict()

    def get(self, day: date) -> _Session:
        if day in self._lru:
            self._lru.move_to_end(day)
            return self._lru[day]
        s = self._load(day)
        self._lru[day] = s
        if len(self._lru) > 8:
            self._lru.popitem(last=False)
        return s

    def _load(self, day: date) -> _Session:
        flag = self.ref.near_expiry_flag(self.und, day)
        expiry = self.ref.expiry_for(self.und, "weekly" if flag == "WEEK" else "monthly", day)
        window = self.ref.cal.session_window(day)
        status: dict[str, list[str]] = {"empty": [], "not_fetched": []}
        parts: dict[tuple[str, float], list[pd.DataFrame]] = {}
        atm: dict[str, pd.Series] = {}
        step_votes: Counter[float] = Counter()
        frames: dict[tuple[int, str], pd.DataFrame] = {}
        for off in range(-self.offsets, self.offsets + 1):
            for typ in ("CE", "PE"):
                key = cache_key(self.und, flag, 1, off, typ, day, self.interval)
                path = self.cache / key
                if not path.exists():
                    status["empty" if self.ledger.has(key) else "not_fetched"].append(label(off, typ))
                    continue
                df = pd.read_parquet(path, columns=["close", "iv", "spot", "strike"])
                if window is not None and not df.empty:
                    t = df.index.time
                    df = df[(t >= window[0]) & (t < window[1])]
                frames[(off, typ)] = df
                if off == 0 and not df.empty:
                    atm[typ] = df["strike"]
                for strike, grp in df.groupby("strike"):
                    parts.setdefault((typ, float(strike)), []).append(grp[["close", "iv", "spot"]])
        for typ in ("CE", "PE"):
            a, b = frames.get((0, typ)), frames.get((1, typ))
            if a is not None and b is not None:
                diff = (b["strike"] - a["strike"].reindex(b.index)).dropna()
                step_votes.update(float(x) for x in diff if x > 0)
        step = step_votes.most_common(1)[0][0] if step_votes else float(strike_step_for(self.und))
        contracts = {}
        for k, chunks in parts.items():
            f = pd.concat(chunks).sort_index()
            contracts[k] = f[~f.index.duplicated(keep="last")]
        atm_s = atm.get("CE", atm.get("PE", pd.Series(dtype=float)))
        return _Session(day, flag, expiry, step, atm_s.sort_index(), contracts, status)


# ---- probes -----------------------------------------------------------------------------------------------------


def _sessions_before(ref: FnoReference, day: date, expiry: date) -> int:
    """Trading sessions after `day` up to and including `expiry` (0 on expiry day)."""
    return len(ref.cal.trading_days_between(day, expiry)) - 1


def _session_k_before(ref: FnoReference, expiry: date, k: int) -> date | None:
    days = ref.cal.trading_days_between(expiry - timedelta(days=7 * (k + 2)), expiry)
    return days[-1 - k] if len(days) > k else None


def _resolve(leg: Leg, s: _Session, ts: pd.Timestamp, offsets: int) -> tuple[float | None, str | None]:
    atm = float(s.atm.loc[ts])
    if leg.offset is not None:
        return atm + leg.offset * s.step, None
    best: tuple[float, float, float] | None = None  # (distance to target, |delta|, strike)
    exp_t = datetime.combine(s.expiry, time(15, 30), tzinfo=ts.tzinfo) if s.expiry else None
    for (typ, strike), df in s.contracts.items():
        if typ != leg.type or ts not in df.index or exp_t is None:
            continue
        row = df.loc[ts]
        iv, spot = float(row["iv"]), float(row["spot"])
        if not iv > 0 or not spot > 0:
            continue
        sigma = iv / 100.0 if iv > 3 else iv
        t_years = max((exp_t - ts.to_pydatetime()).total_seconds(), 60.0) / (365.0 * 86400)
        d = abs(bs_greeks(spot, strike, t_years, 0.0, sigma, typ)["delta"])
        cand = (abs(d - leg.delta), d, strike)
        if best is None or cand < best:
            best = cand
    if best is None:
        return None, f"{leg.name}: no priced strike at entry"
    _, d, strike = best
    otm_steps = ((strike - atm) if leg.type == "CE" else (atm - strike)) / s.step
    if otm_steps >= offsets - 1e-9 and d > leg.delta + DELTA_TOLERANCE:
        return None, f"{leg.type} delta {leg.delta:g} is beyond the window (edge strike |delta| {d:.2f})"
    sign = 1 if leg.type == "CE" else -1
    return strike + sign * leg.wing * s.step, None


def _check(leg: Leg, strike: float, s: _Session, lo: pd.Timestamp | None, hi: pd.Timestamp | None, offsets: int,
           strict: bool = True) -> str | None:
    """Strict: the strike never leaves ATM±offsets. Both: a bar within END_SLACK of entry and exit, <= 5 % minutes missing."""
    atm = s.atm
    if lo is not None:
        atm = atm[atm.index >= lo]
    if hi is not None:
        atm = atm[atm.index <= hi]
    if atm.empty:
        return f"no ATM series on {s.day}"
    if strict and ((strike - atm).abs() > offsets * s.step + 1e-9).any():
        return f"{leg.name} left the ATM±{offsets} window"
    df = s.contracts.get((leg.type, strike))
    have = 0 if df is None else int(atm.index.isin(df.index).sum())
    if have == 0:
        return f"{leg.name} has no bars on {s.day}"
    idx = df.index
    if lo is not None and not ((idx >= lo) & (idx <= lo + END_SLACK)).any():
        return f"{leg.name} has no price at entry"
    if hi is not None and not ((idx <= hi) & (idx >= hi - END_SLACK)).any():
        return f"{leg.name} has no price at exit"
    missing = 1 - have / len(atm)
    if missing > MAX_MISSING_SHARE:
        return f"{leg.name} misses {100 * missing:.0f}% of minutes on {s.day}"
    return None


def _first_at_or_after(idx: pd.Index, t: time) -> pd.Timestamp | None:
    hits = [x for x in idx if x.time() >= t]
    return hits[0] if hits else None


def _last_at_or_before(idx: pd.Index, t: time) -> pd.Timestamp | None:
    hits = [x for x in idx if x.time() <= t]
    return hits[-1] if hits else None


def _evaluate(p: Probe, sessions: _Sessions, ref: FnoReference, days: list[date], end: date, offsets: int) -> dict[str, Any]:
    entries = covered = priceable = 0
    uncovered: list[dict[str, str]] = []
    reasons: Counter[str] = Counter()
    for day in days:
        s = sessions.get(day)
        if s.expiry is None:
            continue
        if day == s.expiry and s.flag in p.skip_expiry_day:
            continue
        if p.entry_before_expiry is not None and _sessions_before(ref, day, s.expiry) != p.entry_before_expiry:
            continue
        exit_day = day if p.exit_before_expiry is None else _session_k_before(ref, s.expiry, p.exit_before_expiry)
        if exit_day is None or exit_day < day or exit_day > end:
            continue
        entries += 1
        reason = _entry_reason(p, sessions, ref, s, exit_day, offsets)
        if reason is None:
            covered += 1
            priceable += 1
            continue
        priceable += _entry_reason(p, sessions, ref, s, exit_day, offsets, strict=False) is None
        reasons[re.sub(r" on \d{4}-\d{2}-\d{2}", "", reason)] += 1
        if len(uncovered) < MAX_LISTED:
            uncovered.append({"day": day.isoformat(), "reason": reason})
    pct = round(100 * covered / entries, 2) if entries else None
    return {"id": p.id, "strategy": p.strategy, "grid_points": list(p.grid_points), "entries": entries, "covered": covered, "covered_pct": pct,
            "priceable": priceable, "priceable_pct": round(100 * priceable / entries, 2) if entries else None,
            "reasons": dict(reasons.most_common()), "uncovered": uncovered}


def _entry_reason(p: Probe, sessions: _Sessions, ref: FnoReference, s: _Session, exit_day: date, offsets: int,
                  strict: bool = True) -> str | None:
    ts = _first_at_or_after(s.atm.index, p.entry_time)
    if ts is None:
        return f"no ATM series at {p.entry_time:%H:%M} on {s.day}"
    strikes = []
    for leg in p.legs:
        k, why = _resolve(leg, s, ts, offsets)
        if why:
            return why
        strikes.append(k)
    path = ref.cal.trading_days_between(s.day, exit_day)
    for d in path:
        sd = sessions.get(d)
        lo = ts if d == s.day else None
        hi = _last_at_or_before(sd.atm.index, p.exit_time) if d == exit_day else None
        if d == exit_day and hi is None:
            return f"no ATM series at {p.exit_time:%H:%M} on {d}"
        for leg, k in zip(p.legs, strikes, strict=True):
            why = _check(leg, k, sd, lo, hi, offsets, strict)
            if why:
                return why
    return None


def coverage_report(cache: str | Path, ref: FnoReference, underlying: str, start: date, end: date, *, offsets: int = 10,
                    interval: int = 1, probes: list[Probe], threshold: float = THRESHOLD_PCT) -> dict[str, Any]:
    und = underlying.upper()
    sessions = _Sessions(Path(cache), ref, und, offsets, interval)
    days = ref.cal.trading_days_between(start, end)
    per_session = 2 * (2 * offsets + 1)
    written = empty = not_fetched = n_incomplete = 0
    incomplete: list[dict[str, Any]] = []
    for d in days:
        st = sessions.get(d).status
        e, n = len(st["empty"]), len(st["not_fetched"])
        empty, not_fetched, written = empty + e, not_fetched + n, written + per_session - e - n
        n_incomplete += bool(e or n)
        if (e or n) and len(incomplete) < MAX_LISTED:
            incomplete.append({"day": d.isoformat(), "empty": st["empty"], "not_fetched": st["not_fetched"]})
    expected = per_session * len(days)
    results = [_evaluate(p, sessions, ref, days, end, offsets) for p in probes]
    return {
        "underlying": und, "from": start.isoformat(), "to": end.isoformat(), "offsets": offsets, "interval": interval,
        "threshold_pct": threshold,
        "sessions": {"sessions": len(days), "expected": expected, "written": written, "empty": empty,
                     "not_fetched": not_fetched, "written_pct": round(100 * written / expected, 2) if expected else None,
                     "incomplete_count": n_incomplete,
                     "incomplete_sessions": incomplete},
        "probes": results,
        "below_threshold": [r["id"] for r in results if r["covered_pct"] is not None and r["covered_pct"] < threshold],
    }
