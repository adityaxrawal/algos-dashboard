"""Index constituents -> point-in-time universe (QS-DATA-02, QS-DATA-06).

NSE publishes only the **current** list (``ind_<slug>list.csv``). History is rebuilt from two inputs kept under
``<root>/nse/constituents/<slug>/``:

- ``snapshots/<YYYY-MM-DD>.csv`` — the list as fetched on that date (``algod constituents-snapshot``, run after each
  semi-annual rebalance at least);
- ``changes.csv`` — ``effective_date,symbol,action,source`` with ``action`` = add | remove, typed in from NSE Indices
  press releases (a symbol rename = remove old + add new on the same date).

``build_universe`` starts from the earliest snapshot, undoes logged changes back to ``start``, then replays forward
and checks the replay against every later snapshot. A difference no logged change explains becomes an **inferred**
change dated on the later snapshot (the true date is somewhere in between — listed in ``inferred`` so it can be
looked up and logged). With an empty change log nothing is known before the first snapshot, so history starts there.
The output is the CSV that ``universe.PointInTimeUniverse`` reads.
"""

from __future__ import annotations

import csv
import io
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from ..config import ensure_within
from ..errors import atomic_write_bytes, atomic_write_text
from .nse_archives import BASE_URL, Fetcher, HttpFetcher, ParseError, _text
from .store import BarStore

_SLUG = re.compile(r"^[a-z0-9]{2,40}$")
CHANGE_COLUMNS = ["effective_date", "symbol", "action", "source"]


def parse_constituent_list(raw: bytes) -> pd.DataFrame:
    reader = csv.DictReader(io.StringIO(_text(raw)))
    if not reader.fieldnames or "Symbol" not in reader.fieldnames:
        raise ParseError("constituent list header not recognised")
    rows = [
        {
            "symbol": r["Symbol"].strip().upper(),
            "company": (r.get("Company Name") or "").strip(),
            "industry": (r.get("Industry") or "").strip(),
            "series": (r.get("Series") or "").strip(),
            "isin": (r.get("ISIN Code") or "").strip(),
        }
        for r in reader
        if (r.get("Symbol") or "").strip()
    ]
    if not rows:
        raise ParseError("constituent list is empty")
    return pd.DataFrame(rows, columns=["symbol", "company", "industry", "series", "isin"])


def snapshot_url(slug: str) -> str:
    return f"{BASE_URL}/content/indices/ind_{_check_slug(slug)}list.csv"


def _check_slug(slug: str) -> str:
    if not _SLUG.match(slug):
        raise ValueError(f"index slug must be lowercase letters/digits like 'nifty500', got {slug!r}")
    return slug


@dataclass
class UniverseBuild:
    frame: pd.DataFrame  # symbol, valid_from, valid_to (dates)
    coverage_from: date
    inferred: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def write_to(self, target) -> None:
        out = self.frame.copy()
        out["valid_from"] = [d.isoformat() for d in out["valid_from"]]
        out["valid_to"] = [d.isoformat() for d in out["valid_to"]]
        out[["symbol", "valid_from", "valid_to"]].to_csv(target, index=False)

    def write(self, path: str | Path) -> Path:
        path = Path(path)
        buf = io.StringIO()
        self.write_to(buf)
        atomic_write_text(path, buf.getvalue())
        return path


class ConstituentStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _dir(self, slug: str) -> Path:
        return ensure_within(self.root / "nse" / "constituents" / _check_slug(slug), self.root)

    def save_snapshot(self, slug: str, as_of: date, raw: bytes) -> pd.DataFrame:
        frame = parse_constituent_list(raw)  # validate before keeping anything
        path = self._dir(slug) / "snapshots" / f"{as_of.isoformat()}.csv"
        atomic_write_bytes(path, raw)
        return frame

    def fetch_snapshot(self, slug: str, as_of: date, fetcher: Fetcher | None = None) -> pd.DataFrame:
        status, raw = (fetcher or HttpFetcher()).get(snapshot_url(slug))
        if status != 200:
            raise ParseError(f"constituent list for {slug}: HTTP {status}")
        return self.save_snapshot(slug, as_of, raw)

    def snapshots(self, slug: str) -> dict[date, set[str]]:
        folder = self._dir(slug) / "snapshots"
        out: dict[date, set[str]] = {}
        for p in sorted(folder.glob("*.csv")) if folder.exists() else []:
            out[date.fromisoformat(p.stem)] = set(parse_constituent_list(p.read_bytes())["symbol"])
        return out

    def save_changes(self, slug: str, changes: pd.DataFrame) -> Path:
        frame = _normalise_changes(changes)
        path = self._dir(slug) / "changes.csv"
        out = frame.copy()
        out["effective_date"] = [d.isoformat() for d in out["effective_date"]]
        atomic_write_text(path, out.to_csv(index=False))
        return path

    def changes(self, slug: str) -> pd.DataFrame:
        path = self._dir(slug) / "changes.csv"
        if not path.exists():
            return pd.DataFrame(columns=CHANGE_COLUMNS)
        return _normalise_changes(pd.read_csv(path, dtype=str).fillna(""))

    def build_universe(
        self, slug: str, start: date, end: date, renames: list[tuple[date, str, str]] | None = None
    ) -> UniverseBuild:
        """``renames`` (from ``parse_symbol_changes``) move a member from its old symbol to its new one on the rename
        date, before that day's logged changes, as ``replay_check`` does."""
        snaps = self.snapshots(slug)
        renames = sorted(renames or [])
        if not snaps:
            raise ValueError(f"no snapshots for {slug}; run `algod constituents-snapshot {slug}` first")
        changes = self.changes(slug)
        warnings: list[str] = []
        inferred: list[dict] = []
        first_date = min(snaps)
        members = set(snaps[first_date])

        if changes.empty:
            replay_from = max(first_date, start)
        else:
            replay_from = start
            earliest = min(changes["effective_date"])
            if earliest > start:
                warnings.append(
                    f"membership from {start} to {earliest} assumes the change log is complete back to {start}"
                )
            # Undo logged changes and renames between start and the first snapshot, newest first; a day's changes
            # are undone before its renames.
            undo = changes[(changes["effective_date"] > start) & (changes["effective_date"] <= first_date)]
            back = [r for r in renames if start < r[0] <= first_date]
            for _, ch in undo.iloc[::-1].iterrows():
                while back and back[-1][0] > ch["effective_date"]:
                    _, old, new = back.pop()
                    if new in members:
                        members.discard(new)
                        members.add(old)
                sym = ch["symbol"]
                if ch["action"] == "add":
                    if sym not in members:
                        warnings.append(f"{ch['effective_date']} add {sym}: not in the {first_date} snapshot")
                    members.discard(sym)
                else:
                    if sym in members:
                        warnings.append(f"{ch['effective_date']} remove {sym}: still in the {first_date} snapshot")
                    members.add(sym)
            for _, old, new in reversed(back):
                if new in members:
                    members.discard(new)
                    members.add(old)

        open_since = {s: replay_from for s in members}
        windows: list[tuple[str, date, date]] = []

        def add(sym: str, when: date, why: str) -> None:
            if sym in open_since:
                warnings.append(f"{when} add {sym}: already a member ({why})")
                return
            open_since[sym] = when

        def remove(sym: str, when: date, why: str) -> None:
            since = open_since.pop(sym, None)
            if since is None:
                warnings.append(f"{when} remove {sym}: not a member ({why})")
                return
            if when > since:
                windows.append((sym, since, when - timedelta(days=1)))

        later = changes[changes["effective_date"] > replay_from] if not changes.empty else changes
        renamed: dict[date, list[tuple[str, str]]] = {}
        for d, old, new in renames:
            if d > replay_from:
                renamed.setdefault(d, []).append((old, new))
        points = sorted(set(later["effective_date"]) | {d for d in snaps if d > replay_from} | set(renamed))
        for when in points:
            if when > end:
                break
            for old, new in renamed.get(when, []):
                if old in open_since:
                    remove(old, when, "renamed")
                    add(new, when, "renamed")
            for _, ch in later[later["effective_date"] == when].iterrows():
                (add if ch["action"] == "add" else remove)(ch["symbol"], when, f"logged: {ch['source']}")
            if when in snaps:
                snap = snaps[when]
                current = set(open_since)
                for sym in sorted(snap - current):
                    inferred.append({"symbol": sym, "action": "add", "between": [_prev(snaps, when, replay_from), when]})
                    add(sym, when, "inferred")
                for sym in sorted(current - snap):
                    inferred.append({"symbol": sym, "action": "remove", "between": [_prev(snaps, when, replay_from), when]})
                    remove(sym, when, "inferred")

        windows += [(s, since, end) for s, since in open_since.items() if since <= end]
        frame = pd.DataFrame(windows, columns=["symbol", "valid_from", "valid_to"])
        frame = frame.sort_values(["symbol", "valid_from"]).reset_index(drop=True)
        return UniverseBuild(frame, replay_from, inferred, warnings)


def _prev(snaps: dict[date, set[str]], when: date, default: date) -> date:
    return max((d for d in snaps if d < when), default=default)


def _normalise_changes(changes: pd.DataFrame) -> pd.DataFrame:
    missing = set(CHANGE_COLUMNS) - set(changes.columns)
    if missing:
        raise ValueError(f"change log needs columns {CHANGE_COLUMNS}; missing {sorted(missing)}")
    frame = changes[CHANGE_COLUMNS].copy()
    frame["effective_date"] = [
        d if isinstance(d, date) else date.fromisoformat(str(d).strip()) for d in frame["effective_date"]
    ]
    frame["symbol"] = frame["symbol"].astype(str).str.strip().str.upper()
    frame["action"] = frame["action"].astype(str).str.strip().str.lower()
    bad = frame[~frame["action"].isin(["add", "remove"])]
    if not bad.empty:
        raise ValueError(f"change log action must be add|remove, got {sorted(set(bad['action']))}")
    # Removes before adds on the same date, so a same-day rename never double-counts.
    frame["_order"] = (frame["action"] == "add").astype(int)
    return frame.sort_values(["effective_date", "_order", "symbol"]).drop(columns="_order").reset_index(drop=True)


def missing_history(universe: pd.DataFrame, bars: BarStore, timeframe: str = "daily") -> list[str]:
    """Universe members with no stored bars — the survivorship gap to measure (QS-DATA-02)."""
    have = set(bars.symbols(timeframe))
    return sorted(set(universe["symbol"]) - have)


# --- NSE Indices press releases -> change-log candidates -----------------------------------------------------------

# "2) Nifty 500", "b) Nifty 500", "(5) CNX 500 Index" (2005-2013), "1. S&P CNX 500 Index:" (2011-2015)
_SECTION = re.compile(r"^\s*(?:\(\d{1,2}\)|\d{1,2}[.)]|[a-z]{1,2}\))\s*(?P<title>\S.*?)\s*$")
_PART = re.compile(r"^\s*[A-Z]\.\s+[A-Z][a-z]")  # "A. Replacements in indices:" (a lettered part of a release)
# A symbol has at least one letter: a page number ("14") is never one.
_ROW = re.compile(r"^\s*\d+\s+(.+?)\s+((?=[A-Z0-9&\-]*[A-Z])[A-Z0-9][A-Z0-9&\-]*)\s*$")
_DATE = r"([A-Z][a-z]+\.?\s+\d{1,2}\s*,?\s*\d{4})"  # "March 27, 2014", "December 7 , 2011", "Apr 15,2025"
_EFFECTIVE = re.compile(rf"(?:effective(?:\s+from)?|(?:with\s+)?effect\s+from|w\.e\.f\.?)\s+{_DATE}", re.IGNORECASE)
_CLOSE_OF = re.compile(rf"close\s+of\s+{_DATE}", re.IGNORECASE)  # "(close of March 27, 2014)"


def _section_name(title: str) -> str:
    """'S&P CNX 500 Index:' -> 's&p cnx 500' (headings add 'Index' and a colon in older releases)."""
    return re.sub(r"\s+index$", "", " ".join(title.lower().rstrip(":").split()))


@dataclass
class PressReleaseExtract:
    changes: list[dict]  # effective_date, symbol, action, source, company
    review: str | None  # set when the release concerns the index but needs a human (demergers, spin-off exclusions)


def _effective_dates(text: str) -> list[date]:
    flat = " ".join(text.split())
    out = _dates_in(_EFFECTIVE, flat)
    if not out:
        # Some text layers lose the date after "effective from" and keep only "(close of <day before>)".
        out = []
        for d in _dates_in(_CLOSE_OF, flat):
            nxt = d + timedelta(days=1)
            while nxt.weekday() >= 5:
                nxt += timedelta(days=1)
            if nxt not in out:
                out.append(nxt)
    return out


def _dates_in(pattern: re.Pattern, flat: str) -> list[date]:
    out: list[date] = []
    for m in pattern.finditer(flat):
        raw = " ".join(re.sub(r"\s*,\s*", ", ", m.group(1).replace(".", "")).split())
        for fmt in ("%B %d, %Y", "%b %d, %Y"):
            try:
                d = datetime.strptime(raw, fmt).date()
            except ValueError:
                continue
            if d not in out:
                out.append(d)
            break
    return out


_TABLE_HEADER = re.compile(r"(company|scrip|security)\s+name")
_NOT_A_ROW = ("place:", "date:", "press release", "sr. no", "india index services", "the following")


def _table_rows(lines: list[str]) -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    mode = None
    pending = ""  # a row whose company name wrapped: "15" / "Johnson Controls ... India" / "Ltd. JCHAC"
    wrapped = 0  # lines joined to the pending row; real wraps take at most 2
    queued: list[str] = []  # headings ("being excluded"/"being included") whose table has not started yet
    for line in lines:
        low = line.strip().lower()
        if pending and ("being excluded" in low or "being included" in low or low.startswith(_NOT_A_ROW)):
            pending = ""  # a page number alone on a line ("12") is not the start of a wrapped row
        if pending and line.strip():
            pending = f"{pending} {line.strip()}"
            wrapped += 1
            if m := _ROW.match(pending):
                out.append((mode, m.group(2), m.group(1)))
                pending = ""
            elif pending.count(" ") > 12 or wrapped >= 3:
                pending = ""
            continue
        low = line.lower()
        if "being excluded" in low or "being included" in low:
            mode = "remove" if "being excluded" in low else "add"
            queued.append(mode)
        elif _TABLE_HEADER.search(low):
            # Each table takes the next heading not yet used: older releases print both headings first and both
            # tables after the page footer (ind_prs04022011).
            if queued:
                mode = queued.pop(0)
        elif low.strip().startswith(("note", "the above", "no exclusion", "no inclusion")):
            mode = None
            queued.clear()
        elif mode and (m := _ROW.match(line)):
            out.append((mode, m.group(2), m.group(1)))
        elif mode and re.match(r"^\s*\d+\b(?!\))", line):
            pending, wrapped = line.strip(), 0
    return out


# Releases NSE Indices later declared void, by file stem: (voiding release, index names the voiding does not cover).
# ind_prs13052020: replacements effective 27 Mar 2020 announced on 18 Feb, 12 Mar and 19 Mar 2020 "shall stand null
# and void" except in NIFTY 50 and NIFTY Bank (rebalanced on 19 Mar 2020); the review was redone for 26 Jun 2020.
VOIDED_RELEASES: dict[str, tuple[str, tuple[str, ...]]] = {
    stem: ("ind_prs13052020", ("nifty 50", "cnx nifty", "s&p cnx nifty", "nifty bank", "bank nifty", "cnx bank"))
    for stem in ("ind_prs18022020", "ind_prs12032020", "ind_prs19032020")
}


def extract_press_release_changes(text: str, index_names: tuple[str, ...], source: str) -> PressReleaseExtract:
    """Changes to one index (given by its names over time, e.g. 'Nifty 500', 'CNX 500') announced in one release.

    Reads the numbered section headed exactly by the index name (``2) Nifty 500``), or the whole release when it is
    about that index alone. Releases that list the index among those affected by a demerger or a spin-off exclusion
    return no changes but a ``review`` note: their symbols are placeholders or appear only in prose.
    """
    names = {n.lower() for n in index_names}
    voided = VOIDED_RELEASES.get(source.removesuffix(".pdf"))
    if voided and not names & set(voided[1]):
        return PressReleaseExtract([], f"null and void per {voided[0]}: no changes taken from this release")
    lines = [ln.rstrip() for ln in text.splitlines()]
    content = [ln.strip() for ln in lines if ln.strip()]
    after_dateline = next((i + 1 for i, ln in enumerate(content[:6]) if ln.startswith("Mumbai")), 0)
    headline = content[after_dateline] if after_dateline < len(content) else ""
    dates = _effective_dates(text)
    effective = dates[0] if dates else None
    sections = [(i, m.group("title")) for i, ln in enumerate(lines) if (m := _SECTION.match(ln))]
    # "B. Replacement in NIFTY50 Value 20 index" starts a new part even when no numbered heading follows it.
    bounds = sorted({i for i, _ in sections} | {i for i, ln in enumerate(lines) if _PART.match(ln)})
    rows: list[tuple[str, str, str]] = []
    names_only = False  # a matching section whose tables have no Symbol column (2008 and earlier)
    for i, title in sections:
        if _section_name(title) in names:
            end = next((b for b in bounds if b > i), len(lines))
            body = lines[i + 1 : end]
            if any("company name" in ln.lower() for ln in body) and not any("symbol" in ln.lower() for ln in body):
                names_only = True  # its last column is a name or an industry, never a symbol: do not guess
                continue
            rows += _table_rows(body)
    if not sections:
        intro = " ".join(" ".join(lines[:15]).split()).lower()
        if any(f"in {n} index" in intro for n in names):
            if any("company name" in ln.lower() for ln in lines) and not any("symbol" in ln.lower() for ln in lines):
                names_only = True
            else:
                rows = _table_rows(lines)
    changes = [
        {"effective_date": effective, "symbol": sym, "action": action, "source": source, "company": company}
        for action, sym, company in rows
    ]
    if names_only and not changes:
        return PressReleaseExtract([], f"{headline} [{index_names[0]} table has company names but no symbols: add by hand]")
    if changes and effective is None:
        return PressReleaseExtract([], f"{headline}: changes found but no effective date")
    review = None
    n_add = sum(c["action"] == "add" for c in changes)
    if n_add != len(changes) - n_add:
        review = f"{headline} [{n_add} adds vs {len(changes) - n_add} removes: check the other side]"
    if not changes:
        listed = any(re.fullmatch(rf"\s*\d+\s+{re.escape(n)}\s*", ln, re.IGNORECASE) for ln in lines for n in index_names)
        if listed and "launch" not in headline.lower():
            when = ", ".join(d.isoformat() for d in dates) or "unknown"
            review = f"{headline} [lists {index_names[0]}; dates in release: {when}]"
    return PressReleaseExtract(changes, review)


log = logging.getLogger(__name__)

PRESS_RELEASE_FINAL_AFTER_DAYS = 7  # D-6: "no PDF" counts as final only for dates at least this old
PRESS_RELEASE_URL = "https://www.niftyindices.com/Press_Release/ind_prs{ddmmyyyy}.pdf"
MAX_SAME_DAY_RELEASES = 9  # a day's later releases are ind_prsDDMMYYYY_1.pdf, _2, ... (seen up to _2)


def scan_press_releases(
    out_dir: str | Path,
    start: date,
    end: date,
    *,
    fetcher: Fetcher | None = None,
    clock=None,
    delay_s: float = 1.0,
    final_after_days: int = PRESS_RELEASE_FINAL_AFTER_DAYS,
    recheck: bool = False,
) -> dict:
    """Fetch NSE Indices press releases ``ind_prsDDMMYYYY.pdf`` for every calendar day in [start, end], newest first.

    The site answers missing dates with 200 and an HTML page, so only bodies starting ``%PDF`` are kept, with their
    extracted text next to them. A day with a release can have more: ``ind_prsDDMMYYYY_1.pdf``, ``_2``, ... (the
    February 2022 and 2023 NIFTY 500 reviews are ``_1`` files); they are fetched until the first one missing.
    ``scanned.txt`` records each day scanned (``DDMMYYYY``) and each day whose later releases were checked
    (``DDMMYYYY+``), so a re-run skips both; network errors are retried on the next run. A "no release" answer is
    recorded only for dates at least ``final_after_days`` old (a release can appear after the nightly run);
    ``recheck`` ignores ``scanned.txt`` for the range (stored PDFs are not downloaded again). One request per ``delay_s``
    seconds.
    """
    import pypdf
    import requests

    from ..clock import RealClock

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    fetcher = fetcher or HttpFetcher()
    clock = clock or RealClock()
    done_file = out / "scanned.txt"
    done = set(done_file.read_text().split()) if done_file.exists() and not recheck else set()
    # A "no release" answer for a recent day may only mean "not published yet": keep asking until it is old enough.
    final_before = clock.today_ist() - timedelta(days=final_after_days)
    counts = {"scanned": 0, "pdfs": 0, "errors": 0}

    def mark(entry: str) -> None:
        with done_file.open("a") as fh:
            fh.write(entry + "\n")

    def fetch(name: str, d: date) -> bool | None:
        """True: a PDF was saved as ``name``; False: no such release; None: network error."""
        try:
            _status, body = fetcher.get(PRESS_RELEASE_URL.replace("ind_prs{ddmmyyyy}", name))
        except (requests.RequestException, OSError) as exc:
            counts["errors"] += 1
            log.warning("press release %s (%s): error %s (retried next run)", d, name, type(exc).__name__)
            return None
        finally:
            if delay_s:
                clock.sleep(delay_s)
        if body[:4] != b"%PDF":
            return False
        try:
            text = "\n".join(p.extract_text() or "" for p in pypdf.PdfReader(io.BytesIO(body)).pages)
        except Exception as exc:  # noqa: BLE001 - keep the PDF; flag the text for a human
            text = f"<<text extraction failed: {exc}>>"
        atomic_write_text(out / f"{name}.txt", text)
        atomic_write_bytes(out / f"{name}.pdf", body)  # last: a stored PDF is what marks the release fetched
        counts["pdfs"] += 1
        log.info("press release %s: pdf%s", d, name[len("ind_prs") + 8 :])
        return True

    d = end
    while d >= start:
        key = d.strftime("%d%m%Y")
        have_pdf = (out / f"ind_prs{key}.pdf").exists()
        got = None if key in done or (recheck and have_pdf) else fetch(f"ind_prs{key}", d)
        if got or (got is False and d <= final_before):
            if key not in done:
                mark(key)
                done.add(key)
            counts["scanned"] += 1
            if d.day == 1:
                log.info("press releases: scanned back to %s (%d new PDFs this run)", d, counts["pdfs"])
        if (out / f"ind_prs{key}.pdf").exists() and f"{key}+" not in done:
            for n in range(1, MAX_SAME_DAY_RELEASES + 1):
                if (out / f"ind_prs{key}_{n}.pdf").exists():  # stored already (a --recheck run)
                    continue
                got = fetch(f"ind_prs{key}_{n}", d)
                if got is None:
                    break
                if not got:
                    if d <= final_before:
                        mark(f"{key}+")
                    break
        d -= timedelta(days=1)
    return counts


def dhan_security_ids(store: ConstituentStore, slug: str, master_csv: str | Path) -> tuple[list[str], list[str]]:
    """``SYMBOL:SECURITY_ID`` pairs for the latest snapshot, matched to the Dhan instrument master by ISIN (any
    series: REITs and BE-series stocks are index members too). Returns (pairs, symbols with no match)."""
    snaps = sorted((store._dir(slug) / "snapshots").glob("*.csv"))
    if not snaps:
        raise ValueError(f"no snapshots for {slug}; run `algod constituents-snapshot {slug}` first")
    members = parse_constituent_list(snaps[-1].read_bytes())
    master = pd.read_csv(master_csv, dtype=str, low_memory=False)
    master = master[master["instrument"] == "EQUITY"].drop_duplicates("isin")
    ids = dict(zip(master["isin"], master["security_id"], strict=True))
    pairs = sorted(f"{s}:{ids[i]}" for s, i in zip(members["symbol"], members["isin"], strict=True) if i in ids)
    missing = sorted(s for s, i in zip(members["symbol"], members["isin"], strict=True) if i not in ids)
    return pairs, missing


def parse_symbol_changes(raw: bytes) -> list[tuple[date, str, str]]:
    """NSE ``symbolchange.csv``: (effective date, old symbol, new symbol), oldest first."""
    df = pd.read_csv(io.BytesIO(raw), dtype=str, encoding="latin-1")
    df.columns = [col.strip().upper() for col in df.columns]
    out = [
        (datetime.strptime(d.strip(), "%d-%b-%Y").date(), old.strip(), new.strip())
        for d, old, new in zip(df["EFFECTIVE DATE"], df["OLD SYMBOL"], df["NEW SYMBOL"], strict=True)
        if isinstance(d, str) and isinstance(old, str) and isinstance(new, str)
    ]
    return sorted(out)


@dataclass
class ReplayCheck:
    conflicts: list[dict]
    members_at_start: set[str]
    earliest: date | None


def replay_check(members: set[str], changes: list[dict], renames: list[tuple[date, str, str]]) -> ReplayCheck:
    """Walk a change log backward from today's member list. An ``add`` whose symbol is not a member at that point, or
    a ``remove`` whose symbol still is, is a conflict: a wrong, missing, revoked or deferred change. Symbols are
    followed through NSE renames (a member called NEWCO today was OLDCO before the rename date)."""
    cur = set(members)
    by_day: dict[date, list[dict]] = {}
    for ch in changes:
        by_day.setdefault(ch["effective_date"], []).append(ch)
    renames_desc = sorted(renames, reverse=True)
    conflicts: list[dict] = []
    r = 0
    for day in sorted(by_day, reverse=True):
        while r < len(renames_desc) and renames_desc[r][0] > day:
            _, old, new = renames_desc[r]
            if new in cur:
                cur.discard(new)
                cur.add(old)
            r += 1
        todays = by_day[day]
        for ch in (x for x in todays if x["action"] == "add"):
            if ch["symbol"] not in cur:
                conflicts.append({**ch, "problem": "added but not a member after this date"})
            cur.discard(ch["symbol"])
        for ch in (x for x in todays if x["action"] == "remove"):
            if ch["symbol"] in cur:
                conflicts.append({**ch, "problem": "removed but still a member before this date"})
            cur.add(ch["symbol"])
    return ReplayCheck(conflicts, cur, min(by_day) if by_day else None)


def apply_corrections(base: Path) -> dict:
    """Fix plan P5-1: changes.csv = changes_draft.csv - corrections ``drop`` rows + corrections ``add`` rows.
    Corrections that no longer match the draft are listed as ``stale``. Raises ValueError on an unknown op."""
    key = ["effective_date", "symbol", "action"]
    draft = pd.read_csv(base / "changes_draft.csv", dtype=str).fillna("")
    fixes = pd.read_csv(base / "corrections.csv", dtype=str).fillna("")
    in_draft = set(map(tuple, draft[key].values))
    stale: list[str] = []
    drops: set = set()
    adds: list[dict] = []
    for fx in fixes.to_dict("records"):
        k = (fx["effective_date"], fx["symbol"], fx["action"])
        label = f"{fx['op']} {' '.join(k)}"
        if fx["op"] == "drop" and k in in_draft:
            drops.add(k)
        elif fx["op"] == "drop":
            stale.append(f"{label}: not in the draft")
        elif fx["op"] == "add" and k in in_draft:
            stale.append(f"{label}: already in the draft")
        elif fx["op"] == "add":
            adds.append(fx)
        else:
            raise ValueError(f"corrections.csv: unknown op {fx['op']!r} (use add or drop)")
    kept = draft[[tuple(r) not in drops for r in draft[key].values]][[*key, "source"]]
    out = pd.concat([kept, pd.DataFrame(adds, columns=fixes.columns)[[*key, "source"]]], ignore_index=True)
    out = out.drop_duplicates(key).sort_values(["effective_date", "action", "symbol"], ascending=[True, False, True])
    out.to_csv(base / "changes.csv", index=False)
    return {"changes": len(out), "dropped": len(drops), "added": len(adds), "stale": stale, "file": str(base / "changes.csv")}
