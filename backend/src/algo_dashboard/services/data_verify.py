"""Fix plan P6-2: re-hash the stored raw files against what was recorded when they were written. NSE raw files against the
`nse_ingests` ledger; raw Dhan bar files against their manifest. Read-only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..data.layout import DataLayout
from ..data.raw_store import RawStore, _sha256
from ..db import Database


def verify_nse(root: Path, db: Database) -> dict[str, Any]:
    checked, bad, missing = 0, [], []
    with db.connection() as conn:
        rows = conn.execute("SELECT dataset, trade_date, sha256, raw_path FROM nse_ingests "
                            "WHERE status = 'ok' AND raw_path != '' AND sha256 != ''").fetchall()
    for r in rows:
        path = Path(r["raw_path"])
        label = f"{r['dataset']} {r['trade_date']}"
        if not path.exists():
            missing.append(label)
            continue
        checked += 1
        if _sha256(path) != r["sha256"]:
            bad.append(label)
    return {"checked": checked, "bad": bad, "missing": missing}


def verify_raw(root: Path) -> dict[str, Any]:
    checked, bad, missing = 0, [], []
    base = DataLayout(root).raw_root()
    for source_dir in sorted(p for p in base.iterdir() if p.is_dir()) if base.exists() else []:
        for ds in sorted(p for p in source_dir.iterdir() if p.is_dir() and p.name.startswith("bars_")):
            store, tf = RawStore(root, source_dir.name), ds.name.removeprefix("bars_")
            for e in store.manifest(tf):
                label = f"{source_dir.name}/{ds.name}/{e['file']}"
                path = ds / e["file"]
                if not path.exists():
                    missing.append(label)
                    continue
                checked += 1
                if _sha256(path) != e["sha256"]:
                    bad.append(label)
    return {"checked": checked, "bad": bad, "missing": missing}


def verify_all(root: str | Path, db: Database) -> dict[str, Any]:
    root = Path(root)
    nse, raw = verify_nse(root, db), verify_raw(root)
    ok = not (nse["bad"] or nse["missing"] or raw["bad"] or raw["missing"])
    return {"ok": ok, "nse": nse, "raw": raw}
