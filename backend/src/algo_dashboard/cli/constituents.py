"""Index constituent and universe commands. (fix plan P5-1: moved from the single-file cli.py unchanged.)

Shared helpers (`_client`, `_clock`, ...) are read from the package at call time, so tests can patch `cli._client`."""

from __future__ import annotations

import io
import json
import re
import sys

from .. import cli as _cli
from ..config import Settings
from ..data.store import BarStore
from ..exit_codes import PARTIAL


def cmd_constituents_snapshot(args, settings: Settings) -> None:
    from ..data.constituents import ConstituentStore

    today = _cli._today()  # a snapshot is today's live list: no --as-of (it cannot be fetched for another day)
    frame = ConstituentStore(settings.data_dir).fetch_snapshot(args.index, today)
    print(json.dumps({"index": args.index, "as_of": today.isoformat(), "members": len(frame)}))


def cmd_constituents_build(args, settings: Settings) -> None:
    from ..data.constituents import ConstituentStore, missing_history
    from ..services.universes import save_universe

    start, end = _cli._date_range(args)
    build = ConstituentStore(settings.data_dir).build_universe(args.index, start, end, _cli._symbol_changes(settings))
    name = args.name or f"{args.index}-pit"
    out = io.StringIO()
    build.write_to(out)
    save_universe(settings.data_dir, name, out.getvalue(), generated_by="algod constituents-build")
    print(
        json.dumps(
            {
                "universe": name,
                "windows": len(build.frame),
                "symbols": int(build.frame["symbol"].nunique()),
                "coverage_from": build.coverage_from.isoformat(),
                "inferred": build.inferred,
                "warnings": build.warnings,
                "missing_daily_history": missing_history(build.frame, BarStore(settings.data_dir)),
            },
            indent=2,
            default=str,
        )
    )


def cmd_universe_lock(args, settings: Settings) -> None:
    from ..services.universes import lock_universe

    print(json.dumps(lock_universe(settings.data_dir, args.name, generated_by=args.generated_by), indent=2))


def cmd_constituents_scan(args, settings: Settings) -> None:
    from ..data.constituents import scan_press_releases

    start, end = _cli._date_range(args)
    out = settings.data_dir / "nse" / "constituents" / "press_releases"
    counts = scan_press_releases(out, start, end, clock=_cli._clock(), recheck=args.recheck)
    print(json.dumps(counts, indent=2))
    if counts["errors"]:
        sys.exit(PARTIAL)


def cmd_constituents_apply(args, settings: Settings) -> None:
    """changes.csv = changes_draft.csv - corrections ``drop`` rows + corrections ``add`` rows. Corrections that no
    longer match the draft (a re-extract now reads them) are listed as ``stale`` so the owner can retire them."""
    import pandas as pd

    base = settings.data_dir / "nse" / "constituents" / args.index
    key = ["effective_date", "symbol", "action"]
    draft = pd.read_csv(base / "changes_draft.csv", dtype=str).fillna("")
    fixes = pd.read_csv(base / "corrections.csv", dtype=str).fillna("")
    in_draft = set(map(tuple, draft[key].values))
    stale: list[str] = []
    drops, adds = set(), []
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
            raise SystemExit(f"corrections.csv: unknown op {fx['op']!r} (use add or drop)")
    kept = draft[[tuple(r) not in drops for r in draft[key].values]][[*key, "source"]]
    out = pd.concat([kept, pd.DataFrame(adds, columns=fixes.columns)[[*key, "source"]]], ignore_index=True)
    out = out.drop_duplicates(key).sort_values(["effective_date", "action", "symbol"], ascending=[True, False, True])
    out.to_csv(base / "changes.csv", index=False)
    print(json.dumps({"index": args.index, "changes": len(out), "dropped": len(drops), "added": len(adds),
                      "stale": stale, "file": str(base / "changes.csv")}, indent=2))


def cmd_constituents_check(args, settings: Settings) -> None:
    import csv as _csv

    import pandas as pd

    from ..data.constituents import (
        ConstituentStore,
        _normalise_changes,
        replay_check,
    )

    store = ConstituentStore(settings.data_dir)
    snaps = store.snapshots(args.index)
    if not snaps:
        raise SystemExit(f"no snapshots for {args.index}; run `algod constituents-snapshot {args.index}` first")
    as_of = max(snaps)
    base = settings.data_dir / "nse" / "constituents" / args.index
    frame = _normalise_changes(pd.read_csv(base / args.file, dtype=str).fillna(""))
    changes = [c for c in frame.to_dict("records") if c["effective_date"] <= as_of]
    res = replay_check(snaps[as_of], changes, _cli._symbol_changes(settings))
    with (base / "conflicts.csv").open("w", newline="") as fh:
        w = _csv.DictWriter(fh, fieldnames=["effective_date", "symbol", "action", "problem", "source", "company"],
                            extrasaction="ignore")
        w.writeheader()
        w.writerows({**c, "effective_date": c["effective_date"].isoformat()} for c in res.conflicts)
    print(json.dumps({"index": args.index, "file": args.file, "snapshot": as_of.isoformat(),
                      "changes": len(changes), "conflicts": len(res.conflicts),
                      "earliest": res.earliest.isoformat() if res.earliest else None,
                      "members_at_start": len(res.members_at_start),
                      "conflicts_file": str(base / "conflicts.csv")}, indent=2))


def cmd_constituents_extract(args, settings: Settings) -> None:
    import csv as _csv

    from ..data.constituents import extract_press_release_changes

    src = settings.data_dir / "nse" / "constituents" / "press_releases"
    changes, review = [], []
    for path in sorted(src.glob("ind_prs*.txt")):
        res = extract_press_release_changes(path.read_text(), tuple(args.names), source=f"{path.stem}.pdf")
        changes += res.changes
        if res.review:
            review.append({"source": f"{path.stem}.pdf", "note": res.review})
    def _release_order(r: dict) -> tuple:  # ind_prsDDMMYYYY[_N].pdf -> (YYYY, MM, DD, N)
        m = re.search(r"(\d{2})(\d{2})(\d{4})(?:_(\d+))?", r["source"])
        return (m.group(3), m.group(2), m.group(1), int(m.group(4) or 0)) if m else ("", "", "", 0)

    # NSE sometimes repeats a review in a later release: keep each change once, from its first announcement.
    changes.sort(key=_release_order)
    seen: set[tuple] = set()
    changes = [c for c in changes if (k := (c["effective_date"], c["symbol"], c["action"])) not in seen and not seen.add(k)]
    changes.sort(key=lambda c: (c["effective_date"], c["action"] != "remove", _release_order(c)))
    base = settings.data_dir / "nse" / "constituents" / args.index
    base.mkdir(parents=True, exist_ok=True)
    with (base / "changes_draft.csv").open("w", newline="") as fh:
        w = _csv.DictWriter(fh, fieldnames=["effective_date", "symbol", "action", "source", "company"])
        w.writeheader()
        w.writerows({**c, "effective_date": c["effective_date"].isoformat()} for c in changes)
    review.sort(key=_release_order)
    with (base / "review.csv").open("w", newline="") as fh:
        w = _csv.DictWriter(fh, fieldnames=["source", "note"])
        w.writeheader()
        w.writerows(review)
    print(json.dumps({"index": args.index, "releases_read": len(list(src.glob("ind_prs*.txt"))),
                      "changes": len(changes), "review": len(review),
                      "draft": str(base / "changes_draft.csv"), "review_file": str(base / "review.csv")}, indent=2))
