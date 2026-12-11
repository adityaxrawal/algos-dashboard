"""MIS-1/PAR-8/MIS-5 — is yesterday's data in? Per-dataset freshness, the nightly job's last run and alert queueing.

Read-only over: the parquet bar store (Dhan daily / 5-min), the NSE ingest log (`nse_ingests`), the nightly status file
(`data/logs/nightly-status.json`, written by `algod nightly`) and the latest `data/reports/data-check-*.txt`.

Status: green = current, amber = one trading day behind, red = two or more behind or an error in the ingest log,
missing = nothing stored. Only *monitored* datasets (the ones the nightly job refreshes) turn the summary red.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pyarrow.compute as pc
import pyarrow.parquet as pq

from ..data import nse_archives as na
from ..data.calendar import NSECalendar
from ..data.layout import DataLayout
from ..db import Database

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
NIGHTLY_LABEL = "com.algod.nightly"
NIGHTLY_AT = time(22, 0)
STATUS_FILE = "nightly-status.json"
RED_LAG_DAYS = 2
LOG_TAIL_LINES = 20
DHAN_GRACE = timedelta(minutes=30)  # bars for a session are expected this long after its close
_REPORT = re.compile(r"^data-check-\d{4}-\d{2}-\d{2}\.txt$")
_PRS = re.compile(r"ind_prs(\d{2})(\d{2})(\d{4})\.txt$")


@dataclass(frozen=True)
class _Spec:
    id: str
    label: str
    group: str
    monitored: bool


NSE_SPECS = (
    _Spec("bhavcopy", "Bhavcopy + delivery (equities)", "NSE", True),
    _Spec("delivery_mto", "Delivery (MTO)", "NSE", True),
    _Spec("index_close", "Index closes", "NSE", True),
    _Spec("participant_oi", "Participant OI", "NSE", True),
    _Spec("fo_ban", "F&O ban list", "NSE", True),
    _Spec("fo_bhavcopy", "F&O bhavcopy", "NSE", False),
)
DHAN_SPECS = (
    ("daily", _Spec("dhan_daily", "Dhan daily bars", "Dhan", True)),
    ("5m", _Spec("dhan_5m", "Dhan 5-minute bars", "Dhan", True)),
)

# (path, mtime_ns, size) -> (first, last, rows); only changed files are read again.
_FILE_CACHE: dict[str, tuple[int, int, date | None, date | None, int]] = {}


def _ist_date(ts: Any) -> date:
    import pandas as pd

    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    return t.tz_convert(IST).date()


def _file_span(path: Path) -> tuple[date | None, date | None, int]:
    st = path.stat()
    hit = _FILE_CACHE.get(str(path))
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2], hit[3], hit[4]
    pf = pq.ParquetFile(path)
    rows = int(pf.metadata.num_rows)
    first = last = None
    if rows:
        # The bar store keeps its UTC time index as the `timestamp` column; read only that column.
        col = pq.read_table(path, columns=["timestamp"]).column("timestamp")
        first, last = _ist_date(pc.min(col).as_py()), _ist_date(pc.max(col).as_py())
    _FILE_CACHE[str(path)] = (st.st_mtime_ns, st.st_size, first, last, rows)
    return first, last, rows


def _lag(cal: NSECalendar, last: date, expected: date) -> int:
    return cal.trading_days_count(last + timedelta(days=1), expected) if last < expected else 0


def _status(lag: int, errors: int) -> str:
    if errors or lag >= RED_LAG_DAYS:
        return "red"
    return "amber" if lag == 1 else "green"


def _expected_nse(cal: NSECalendar, dataset: str, now: datetime) -> date:
    today = now.astimezone(IST).date()
    d = today
    for _ in range(14):
        if cal.is_trading_day(d) and na.available_at(dataset, d) <= now:
            return d
        d -= timedelta(days=1)
    return d


def _expected_dhan(cal: NSECalendar, now: datetime) -> date:
    local = now.astimezone(IST)
    d = local.date()
    for _ in range(14):
        win = cal.session_window(d)
        if win and datetime.combine(d, win[1], tzinfo=IST) + DHAN_GRACE <= local:
            return d
        d -= timedelta(days=1)
    return d


def _dhan_dataset(root: Path, tf: str, spec: _Spec, cal: NSECalendar, now: datetime) -> dict[str, Any]:
    folder = root / tf
    expected = _expected_dhan(cal, now)
    spans = []
    rows = 0
    if folder.exists():
        for p in folder.glob("*.parquet"):
            try:
                first, last, n = _file_span(p)
            except Exception:
                logger.warning("data health: cannot read %s", p, exc_info=True)
                continue
            rows += n
            if last is not None:
                spans.append((first, last))
    out = _base(spec, expected)
    out.update(symbols=len(spans), rows=rows, newest_date=None, behind=0, first_date=None)
    if not spans:
        out["status"] = "missing"
        return out
    lasts = sorted((s[1] for s in spans), reverse=True)
    median_last = lasts[(len(lasts) + 1) // 2 - 1]  # the date at least half of the symbols have reached
    lag = _lag(cal, median_last, expected)
    out.update(
        last_date=median_last.isoformat(), newest_date=lasts[0].isoformat(), first_date=min(s[0] for s in spans).isoformat(),
        behind=sum(1 for d in lasts if d < expected), lag_days=lag, status=_status(lag, 0),
    )
    return out


def _base(spec: _Spec, expected: date | None) -> dict[str, Any]:
    return {
        "id": spec.id, "label": spec.label, "group": spec.group, "monitored": spec.monitored,
        "last_date": None, "expected_date": expected.isoformat() if expected else None, "lag_days": None,
        "errors": 0, "error_sample": "", "rows": None, "status": "missing",
    }


def _nse_dataset(db: Database, spec: _Spec, cal: NSECalendar, now: datetime) -> dict[str, Any]:
    expected = _expected_nse(cal, spec.id, now)
    since = (now.astimezone(IST).date() - timedelta(days=30)).isoformat()
    with db.connection() as conn:
        last = conn.execute("SELECT MAX(trade_date) AS d, COUNT(*) AS n FROM nse_ingests WHERE dataset = ? AND status = 'ok'", (spec.id,)).fetchone()
        errs = conn.execute(
            "SELECT trade_date, error FROM nse_ingests WHERE dataset = ? AND status = 'error' AND trade_date >= ? ORDER BY trade_date DESC",
            (spec.id, since),
        ).fetchall()
    out = _base(spec, expected)
    out["errors"] = len(errs)
    out["error_sample"] = f"{errs[0]['trade_date']}: {errs[0]['error']}" if errs else ""
    if not last["d"]:
        if errs:
            out["status"] = "red"
        return out
    lag = _lag(cal, date.fromisoformat(last["d"]), expected)
    out.update(last_date=last["d"], lag_days=lag, rows=int(last["n"]), status=_status(lag, len(errs)))
    return out


def _press_releases(root: Path) -> dict[str, Any]:
    spec = _Spec("press_releases", "NSE press releases (constituents)", "NSE", False)
    out = _base(spec, None)
    folder = root / "nse" / "constituents" / "press_releases"
    days = []
    if folder.exists():
        for p in folder.glob("ind_prs*.txt"):
            m = _PRS.search(p.name)
            if m:
                days.append(date(int(m.group(3)), int(m.group(2)), int(m.group(1))))
    if days:
        out.update(last_date=max(days).isoformat(), rows=len(days), status="info")
    return out


def _fno_cache(root: Path) -> dict[str, Any]:
    spec = _Spec("fno_options", "F&O option minute bars", "Dhan", False)
    out = _base(spec, None)
    folder = DataLayout(root).fno()
    days = []
    if folder.exists():
        for p in folder.glob("*_1m.parquet"):
            m = re.search(r"_(\d{4}-\d{2}-\d{2})_1m\.parquet$", p.name)
            if m:
                days.append(m.group(1))
    if days:
        out.update(last_date=max(days), rows=len(days), status="info")
    return out


MARGINS_SPEC = _Spec("margins", "Dhan margin sheet (leverage + ASM/GSM/ESM/SMS)", "Dhan", True)


def _expected_nightly(cal: NSECalendar, now: datetime) -> date:
    """The last trading day whose nightly run (22:00 IST) has started."""
    local = now.astimezone(IST)
    d = local.date()
    for _ in range(14):
        if cal.is_trading_day(d) and datetime.combine(d, NIGHTLY_AT, tzinfo=IST) <= local:
            return d
        d -= timedelta(days=1)
    return d


BACKUP_SPEC = _Spec("data_backup", "Backup of data/ (newest snapshot)", "Local", True)
BACKUP_AMBER_DAYS = 3


def _data_backup(home: Path, now: datetime) -> dict[str, Any]:
    """Fix plan P8-2: age of the newest `algod backup --data` snapshot (the default location). None yet: shown, not monitored."""
    from ..ops.backup import default_backup_root, newest_data_backup

    out = _base(BACKUP_SPEC, None)
    snap = newest_data_backup((home / "Backups" / "algo-dashboard" if home else default_backup_root()) / "data")
    if snap is None:
        out["monitored"] = False
        return out
    try:
        taken = datetime.strptime(snap.name.removeprefix("data-"), "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        out["errors"], out["error_sample"] = 1, f"unreadable snapshot name {snap.name}"
        return out
    age = max(0, (now - taken).days)
    out.update(last_date=taken.astimezone(IST).date().isoformat(), lag_days=age,
               status="green" if age <= BACKUP_AMBER_DAYS else "amber")
    return out


RECONCILE_SPEC = _Spec("reconciliation", "Dhan closes vs NSE official closes", "Dhan", True)


def _reconciliation(root: Path, cal: NSECalendar, now: datetime) -> dict[str, Any]:
    """Fix plan P6-3: the newest `data-reconcile` report. Red on an index-close mismatch (options settle on it), amber on an
    equity mismatch or a stale report. Never run: shown, not monitored, so a fresh install does not alert."""
    expected = _expected_nightly(cal, now)
    out = _base(RECONCILE_SPEC, expected)
    reports = DataLayout(root).reports()
    files = sorted(reports.glob("reconcile-????-??-??.json")) if reports.exists() else []
    if not files:
        out["monitored"] = False
        return out
    try:
        body = json.loads(files[-1].read_text())
        last = date.fromisoformat(body["as_of"])
        idx, eq = int(body["index_mismatches"]), int(body["equity_mismatches"])
    except (OSError, ValueError, KeyError):
        logger.warning("data health: unreadable %s", files[-1], exc_info=True)
        out["errors"], out["error_sample"] = 1, f"unreadable {files[-1].name}"
        return out
    lag = _lag(cal, last, expected)
    status = _status(lag, 0)
    if eq and status == "green":
        status = "amber"
    if idx:
        status = "red"
    out.update(last_date=last.isoformat(), lag_days=lag, rows=body.get("compared"), status=status,
               errors=idx, error_sample=f"{idx} index close mismatch(es), {eq} equity mismatch(es)" if idx or eq else "")
    return out


def _margins(root: Path, cal: NSECalendar, now: datetime) -> dict[str, Any]:
    """M26.6: age of the newest margin-sheet snapshot (`algod margins-import`, nightly) and the size of its diff."""
    expected = _expected_nightly(cal, now)
    out = _base(MARGINS_SPEC, expected)
    out["last_diff"] = None
    folder = root / "reference" / "margins"
    days = []
    if folder.exists():
        for p in folder.iterdir():
            try:
                d = date.fromisoformat(p.name)
            except ValueError:
                continue
            if (p / "leverage.parquet").exists() and (p / "surveillance.parquet").exists():
                days.append(d)
    if not days:
        return out
    last = max(days)
    lag = _lag(cal, last, expected)
    out.update(last_date=last.isoformat(), lag_days=lag, status=_status(lag, 0))
    rep = DataLayout(root).reports() / f"margins-import-{last.isoformat()}.json"
    if rep.exists():
        try:
            body = json.loads(rep.read_text())
            out["rows"] = body.get("leverage_rows")
            diff = body.get("diff") or {}
            if diff:
                out["last_diff"] = {k: sum(len(diff.get(k, {}).get(x, [])) for x in ("added", "removed", "changed"))
                                    for k in ("leverage", "surveillance")}
        except (OSError, ValueError):
            logger.warning("data health: unreadable %s", rep, exc_info=True)
    return out


CALENDAR_SPEC = _Spec("calendar", "NSE holiday calendar (official circulars)", "Reference", True)
CALENDAR_WARN_DAYS = 30


def _calendar(cal: NSECalendar, now: datetime) -> dict[str, Any]:
    """M32.10: days left in the official holiday list; amber within 30 days, red once past (weekday-only after it)."""
    out = _base(CALENDAR_SPEC, None)
    left = (cal.official_through - now.astimezone(IST).date()).days
    out.update(last_date=cal.official_through.isoformat(), days_left=left,
               rows=sum(1 for d in cal.holidays if d.year == cal.official_through.year),
               status="red" if left < 0 else "amber" if left <= CALENDAR_WARN_DAYS else "green")
    return out


def _universes(root: Path, cal: NSECalendar, now: datetime) -> list[dict[str, Any]]:
    """One row per point-in-time universe (`data/universes/*-pit.csv`). A universe ends on its build date, so one that
    ends before the last nightly run has no members for today (the nightly rebuilds it: step `universe-<index>`)."""
    import csv

    folder = root / "universes"
    if not folder.is_dir():
        return []
    expected = _expected_nightly(cal, now)
    rows = []
    for path in sorted(folder.glob("*-pit.csv")):
        out = _base(_Spec(f"universe_{path.stem}", f"Universe {path.stem} (point in time)", "Reference", True), expected)
        try:
            with path.open(newline="") as fh:
                ends = [r.get("valid_to") or "" for r in csv.DictReader(fh)]
            last = max(date.fromisoformat(e) for e in ends if e) if any(ends) else expected
        except (OSError, ValueError):
            logger.warning("data health: unreadable %s", path, exc_info=True)
            out.update(status="red", errors=1, error_sample=f"unreadable {path.name}")
            rows.append(out)
            continue
        lag = _lag(cal, last, expected)
        members = sum(1 for e in ends if not e or e >= last.isoformat())
        out.update(last_date=last.isoformat(), lag_days=lag, rows=members, status=_status(lag, 0))
        rows.append(out)
    return rows


FNO_MARGIN_SAMPLE_SPEC = _Spec("fno_margin_sample", "F&O margin sample (algod margin-sample)", "Dhan", False)


def _fno_margin_sample(root: Path) -> dict[str, Any]:
    """M25.9: the newest `algod margin-sample` snapshot (re-run after an NSE/SEBI margin change; none = Settings rates)."""
    out = _base(FNO_MARGIN_SAMPLE_SPEC, None)
    folder = root / "reference" / "margins" / "fno"
    days = []
    if folder.exists():
        for p in folder.glob("*.json"):
            try:
                days.append(date.fromisoformat(p.stem))
            except ValueError:
                continue
    if not days:
        return out
    last = max(days)
    out.update(last_date=last.isoformat(), status="info")
    try:
        body = json.loads((folder / f"{last.isoformat()}.json").read_text())
        out.update(rows=len(body.get("underlyings") or {}), in_session=body.get("in_session"))
    except (OSError, ValueError):
        logger.warning("data health: unreadable margin sample %s", last, exc_info=True)
        out.update(status="red", error_sample=f"{last.isoformat()}.json unreadable")
    return out


EVENTS_SPEC = _Spec("events", "Event calendar (config/events.csv)", "Reference", False)
EVENTS_WARN_DAYS = 30


def _events_calendar(root: Path, now: datetime) -> dict[str, Any]:
    """M25.9: how far ahead `config/events.csv` lists events; amber within 30 days of the last one, red once none is ahead."""
    from ..data.events import load_event_calendar

    out = _base(EVENTS_SPEC, None)
    cfg = root.parent / "config"
    path = (cfg if cfg.exists() else Path("config")) / "events.csv"
    if not path.exists():
        return out
    try:
        events = load_event_calendar(path)
    except (OSError, ValueError) as exc:
        out.update(status="red", errors=1, error_sample=str(exc))
        return out
    if not events:
        return out
    last = events[-1].day
    left = (last - now.astimezone(IST).date()).days
    out.update(last_date=last.isoformat(), days_left=left, rows=len(events),
               status="red" if left < 0 else "amber" if left <= EVENTS_WARN_DAYS else "green")
    return out


MISSED_GRACE = timedelta(hours=2)  # P2-6: a run due less than this ago may still be starting or running


def _last_due_run(now: datetime) -> datetime | None:
    """The latest scheduled nightly (weekday 22:00 IST) due at least MISSED_GRACE before `now`."""
    d = (now.astimezone(IST) - MISSED_GRACE)
    cand = datetime.combine(d.date(), NIGHTLY_AT, tzinfo=IST)
    for _ in range(8):
        if cand <= d and cand.weekday() < 5:
            return cand
        cand -= timedelta(days=1)
    return None


def _missed(out: dict[str, Any], started_at: str | None, now: datetime) -> None:
    """P2-6: mark the nightly `missed` when the last scheduled run never started (only once it is installed)."""
    due = _last_due_run(now)
    if not out["installed"] or due is None:
        return
    try:
        started = datetime.fromisoformat(started_at) if started_at else None
    except ValueError:
        started = None
    if started is None or started < due - timedelta(minutes=15):
        out.update(state="missed", missed_run=due.isoformat())


def _next_run(now: datetime) -> str:
    d = now.astimezone(IST)
    cand = datetime.combine(d.date(), NIGHTLY_AT, tzinfo=IST)
    while cand <= d or cand.weekday() >= 5:
        cand = datetime.combine(cand.date() + timedelta(days=1), NIGHTLY_AT, tzinfo=IST)
    return cand.isoformat()


def _nightly(root: Path, now: datetime, home: Path) -> dict[str, Any]:
    logs = DataLayout(root).logs()
    out: dict[str, Any] = {
        "installed": (home / "Library" / "LaunchAgents" / f"{NIGHTLY_LABEL}.plist").exists(),
        "state": "never", "started_at": None, "ended_at": None, "exit_code": None, "steps": [], "log": None,
        "log_tail": [], "next_run": _next_run(now),
    }
    f = logs / STATUS_FILE
    if not f.exists():
        plist = home / "Library" / "LaunchAgents" / f"{NIGHTLY_LABEL}.plist"
        due = _last_due_run(now)
        if out["installed"] and due and datetime.fromtimestamp(plist.stat().st_mtime, tz=IST) < due:
            _missed(out, None, now)  # installed before a run that never happened (a fresh install is not "missed")
        return out
    try:
        raw = json.loads(f.read_text())
    except (OSError, ValueError):
        out["state"] = "unreadable"
        return out
    for k in ("state", "started_at", "ended_at", "exit_code", "steps", "log"):
        if k in raw:
            out[k] = raw[k]
    from ..ops.nightly import nightly_running

    if out["state"] == "running" and not nightly_running(logs):  # P2-2: the process died mid-run
        out["state"] = "interrupted"
    if out["state"] in ("ok", "failed"):
        _missed(out, out["started_at"], now)
    log = logs / str(raw.get("log") or "")
    if raw.get("log") and log.is_file() and log.resolve().parent == logs.resolve():
        out["log_tail"] = log.read_text(errors="replace").splitlines()[-LOG_TAIL_LINES:]
    return out


def _latest_report(root: Path) -> dict[str, Any] | None:
    reports = DataLayout(root).reports()
    files = sorted(p for p in reports.glob("data-check-*.txt") if _REPORT.match(p.name)) if reports.exists() else []
    if not files:
        return None
    p = files[-1]
    return {"name": p.name, "modified": datetime.fromtimestamp(p.stat().st_mtime, tz=IST).isoformat()}


def compute(
    data_dir: Path, db: Database, cal: NSECalendar, now: datetime, *, home: Path | None = None, token: dict[str, Any] | None = None
) -> dict[str, Any]:
    root = Path(data_dir)
    datasets = [_dhan_dataset(root, tf, spec, cal, now) for tf, spec in DHAN_SPECS]
    datasets += [_nse_dataset(db, spec, cal, now) for spec in NSE_SPECS]
    datasets += [_press_releases(root), _fno_cache(root), _margins(root, cal, now), _reconciliation(root, cal, now),
                 _data_backup(home or Path.home(), now), _calendar(cal, now),
                 _fno_margin_sample(root), _events_calendar(root, now), *_universes(root, cal, now)]
    nightly = _nightly(root, now, home or Path.home())
    tok = token or {}
    return {
        "as_of": now.astimezone(IST).isoformat(),
        "datasets": datasets,
        "nightly": nightly,
        "token": tok,
        "report": _latest_report(root),
        "summary": _summary(datasets, nightly, tok),
    }


def _token_needs_attention(tok: dict[str, Any]) -> bool:
    """A configured token that Dhan rejected or that expires within 6 hours."""
    if not tok.get("configured"):
        return False
    return tok.get("valid") is False or (tok.get("hours_left") is not None and tok["hours_left"] < 6)


def _summary(datasets: list[dict[str, Any]], nightly: dict[str, Any], tok: dict[str, Any]) -> dict[str, Any]:
    """Monitored datasets by colour (in dataset order), then the nightly run (red when failed), then the token (amber)."""
    red = [d["id"] for d in datasets if d["monitored"] and d["status"] == "red"]
    amber = [d["id"] for d in datasets if d["monitored"] and d["status"] == "amber"]
    if nightly["state"] in ("failed", "interrupted", "missed"):  # died mid-way (P2-2) / never ran (P2-6)
        red.append("nightly")
    if tok.get("configured") and tok.get("valid") is False:  # P2-7: expired or rejected: every Dhan step will fail
        red.append("token")
    elif _token_needs_attention(tok):
        amber.append("token")
    return {"status": "red" if red else "amber" if amber else "green", "red": red, "amber": amber}


def dataset_detail(data_dir: Path, db: Database, cal: NSECalendar, now: datetime, dataset: str, *, days: int = 60) -> dict[str, Any]:
    """MIS-5 — coverage calendar + quality flags for one NSE archive dataset."""
    if dataset not in na.DATASETS:
        raise KeyError(dataset)
    today = now.astimezone(IST).date()
    start = today - timedelta(days=max(1, days) - 1)
    archive = na.NSEArchive(Path(data_dir), db, delay_s=0)
    log = {r["trade_date"]: r for r in archive.log(dataset, start, today)}
    coverage = []
    for i in range((today - start).days + 1):
        d = start + timedelta(days=i)
        row = log.get(d.isoformat())
        if row:
            status = row["status"]
        else:
            status = "missing" if cal.is_trading_day(d) else "closed"
        coverage.append({"date": d.isoformat(), "status": status, "rows": row["rows"] if row else None})
    q = archive.quality_report(dataset, start, today)
    return {
        "dataset": dataset, "start": start.isoformat(), "end": today.isoformat(), "coverage": coverage, "counts": q["counts"],
        "errors": q["errors"], "duplicates": q["duplicates"], "violations": q["violations"], "rows": q["rows"],
        "last_fetch": max((r["fetched_at"] for r in log.values()), default=None),
    }


def queue_alerts(db: Database, outbox: Any, health: dict[str, Any], now: datetime) -> int:
    """One email per red monitored dataset (or failed nightly run) per IST day, however many times this runs."""
    day = now.astimezone(IST).date().isoformat()
    by_id = {d["id"]: d for d in health["datasets"]}
    queued = 0
    for ds_id in health["summary"]["red"]:
        key = f"data-health:{ds_id}:{day}"
        with db.connection() as conn:
            if conn.execute("SELECT 1 FROM alerts_outbox WHERE dedupe_key = ?", (key,)).fetchone():
                continue
        if ds_id == "token":
            tok = health.get("token") or {}
            subject = "Dhan access token expired"
            body = (f"The Dhan access token expired at {tok.get('expires_at') or 'an unknown time'}. Every Dhan step "
                    "(data sync, backfills, trading) fails until it is renewed: web.dhan.co, then Settings > Broker.")
        elif ds_id == "nightly":
            n = health["nightly"]
            if n["state"] == "missed":
                subject = "Nightly data job did not run"
                body = (f"The nightly fetch due {n['missed_run']} never started (Mac asleep or off, or launchd not "
                        f"loaded). The last run started {n['started_at'] or 'never'}. Run `algod nightly` by hand.")
            elif n["state"] == "interrupted":
                subject = "Nightly data job was interrupted"
                body = f"The nightly fetch started {n['started_at']} stopped mid-run (killed, crash or power off). " \
                       "Last log lines:\n" + "\n".join(n["log_tail"])
            else:
                subject = "Nightly data job failed"
                body = f"The nightly fetch ended {n['ended_at']} with exit code {n['exit_code']}. Last log lines:\n" + "\n".join(n["log_tail"])
        else:
            d = by_id[ds_id]
            subject = f"Data stale: {d['label']}"
            body = (f"{d['label']}: last date {d['last_date']}, expected {d['expected_date']} "
                    f"({d['lag_days']} trading days behind). {d['error_sample']}").strip()
        if outbox.enqueue(severity="warning", subject=subject, body=body, dedupe_key=key, now=now, event="data_health"):
            queued += 1
    return queued

