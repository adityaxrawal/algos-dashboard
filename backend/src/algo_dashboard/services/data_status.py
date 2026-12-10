"""Fix plan P4-3: `algod data-status`, one schema for `data-health`, `data-report`, `nse-report` and `fno-coverage`.

Sections: bars (Dhan daily / 5-minute freshness + the bar quality report), nse (archive freshness + each dataset's
quality report over its stored span), fno (option-cache freshness + coverage for the index underlyings), press, margins,
reference (trading and events calendars, D-27) and nightly (the last run, the Dhan token). Every requested section is
computed in full, never read from an older report (D-26); a section that is not requested is not computed. The summary
counts the requested sections' monitored datasets; the nightly run and the token count with the nightly section, so
with every section it is exactly `data-health`'s summary. The old commands stay (D-18)."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

from ..clock import IST
from ..data.calendar import NSECalendar
from ..db import Database
from . import data_health

SECTIONS = ("bars", "nse", "fno", "press", "margins", "reference", "nightly")
SECTION_ROWS: dict[str, tuple[str, ...]] = {
    "bars": tuple(spec.id for _, spec in data_health.DHAN_SPECS),
    "nse": (*(spec.id for spec in data_health.NSE_SPECS), "reconciliation"),
    "fno": ("fno_options",),
    "press": ("press_releases",),
    "margins": ("margins", "fno_margin_sample"),
    "reference": ("calendar", "events", "data_backup"),
}
_QUALITY_SUMS = ("duplicate_timestamps", "zero_or_negative_prices", "ohlc_inconsistencies", "outside_session_bars",
                 "holiday_bars", "missing_trading_days")
_ORDER = {"red": 3, "amber": 2, "green": 1}


def _worst(rows: list[dict[str, Any]]) -> str:
    monitored = [r["status"] for r in rows if r["monitored"] and r["status"] in _ORDER]
    return max(monitored, key=_ORDER.__getitem__) if monitored else "info"


def bars_quality(data_dir: str | Path, today: date) -> dict[str, dict[str, Any]]:
    """`data-report` summed per timeframe the health screen watches."""
    from ..data.store import BarStore

    store = BarStore(data_dir)
    out: dict[str, dict[str, Any]] = {}
    for tf, _ in data_health.DHAN_SPECS:
        reps = store.quality_report(timeframe=tf, as_of_date=today)
        failed = [r.symbol for r in reps if not r.passed]
        out[tf] = {"series": len(reps), "failed": len(failed), "failed_symbols": failed[:20],
                   **{k: int(sum(getattr(r, k) for r in reps)) for k in _QUALITY_SUMS}}
    return out


def nse_quality(archive, today: date) -> dict[str, dict[str, Any]]:
    """`nse-report` per dataset with stored files, over [first stored day, today]."""
    from ..data.nse_archives import DATASETS

    out: dict[str, dict[str, Any]] = {}
    for name in DATASETS:
        first, _ = archive._ok_span(name)
        if first is None:
            continue
        q = archive.quality_report(name, date.fromisoformat(first), today)
        out[name] = {"from": first, "to": today.isoformat(), "counts": q["counts"], "rows": q["rows"],
                     "not_attempted": len(q["not_attempted"]), "errors": len(q["errors"]),
                     "duplicates": q["duplicates"], "violations": len(q["violations"])}
    return out


def fno_coverage_summary(db: Database, data_dir: str | Path, today: date, calendar: NSECalendar) -> dict[str, Any]:
    """`fno-coverage` (with its default probes) per index underlying, without the per-session listing."""
    from ..data import fno_coverage
    from ..data.fno_reference import FnoReference
    from ..data.layout import DataLayout
    from .data_audit import FNO_FROM, FNO_UNDERLYINGS

    ref = FnoReference(db, calendar)
    end = ref.cal.prev_trading_day(today)
    probes = fno_coverage.load_probes(fno_coverage.DEFAULT_PROBES)
    out: dict[str, Any] = {}
    for u in FNO_UNDERLYINGS:
        rep = fno_coverage.coverage_report(DataLayout(data_dir).fno(), ref, u, FNO_FROM, end, probes=probes)
        sessions = {k: v for k, v in rep["sessions"].items() if k != "incomplete_sessions"}
        out[u] = {"from": rep["from"], "to": rep["to"], **sessions, "below_threshold": rep["below_threshold"]}
    return out


def compose(data_dir: str | Path, db: Database, now: datetime, *, token: dict[str, Any] | None = None,
            sections: tuple[str, ...] = SECTIONS, calendar: NSECalendar | None = None, archive=None) -> dict[str, Any]:
    from ..data.nse_archives import NSEArchive

    calendar = calendar or NSECalendar()
    today = now.astimezone(IST).date()
    tok = token or {}
    health = data_health.compute(Path(data_dir), db, calendar, now, token=tok)
    rows = {d["id"]: d for d in health["datasets"]}
    out: dict[str, dict[str, Any]] = {}
    picked: list[dict[str, Any]] = []
    for name in SECTIONS:
        if name not in sections:
            continue
        if name == "nightly":
            out[name] = {**health["nightly"], "token": tok}
            continue
        mine = [rows[i] for i in SECTION_ROWS[name] if i in rows]
        picked += mine
        sec: dict[str, Any] = {"status": _worst(mine), "datasets": mine}
        if name == "bars":
            sec["quality"] = bars_quality(data_dir, today)
        elif name == "nse":
            sec["quality"] = nse_quality(archive if archive is not None else NSEArchive(data_dir, db), today)
        elif name == "fno":
            sec["coverage"] = fno_coverage_summary(db, data_dir, today, calendar)
        out[name] = sec
    ids = {d["id"] for d in picked}
    picked = [d for d in health["datasets"] if d["id"] in ids]  # data-health's order
    if "nightly" in sections:
        summary = data_health._summary(picked, health["nightly"], tok)
    else:
        summary = data_health._summary(picked, {"state": "n/a"}, {})
    return {"as_of": health["as_of"], "summary": summary, "sections": out}
