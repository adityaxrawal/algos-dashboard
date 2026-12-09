"""M32.24 — a listed company changing its NSE symbol keeps its history.

Dhan's security id stays; the symbol changes. On the daily refresh the curated files are renamed (every timeframe),
the rename is recorded in `data/reference/symbol_renames.jsonl`, and the catalog row (keyed by security id) follows
with its generation unchanged. Raw files and the legacy snapshot are immutable and stay under the old name, so the
curated build of a symbol also reads every earlier name (`aliases`)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ..clock import utc_iso
from .layout import DataLayout

TIMEFRAMES = ("daily", "5m", "1m", "15m", "25m", "60m")


def _path(data_dir: str | Path) -> Path:
    return DataLayout(data_dir).reference("symbol_renames.jsonl")


def renames(data_dir: str | Path) -> list[dict[str, Any]]:
    p = _path(data_dir)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def aliases(data_dir: str | Path, symbol: str) -> list[str]:
    """Every earlier name of `symbol`, newest first (A -> B -> C gives C: [B, A])."""
    back = {r["new"]: r["old"] for r in renames(data_dir)}
    out: list[str] = []
    cur = symbol
    while cur in back and back[cur] not in out and back[cur] != symbol:
        cur = back[cur]
        out.append(cur)
    return out


def detect(old_map: dict[str, tuple[str, str]], new_map: dict[str, tuple[str, str]]) -> list[tuple[str, str, str]]:
    """(security id, old symbol, new symbol) for NSE_EQ ids whose symbol changed between two security maps."""
    old_by_id = {sid: sym for sym, (sid, seg) in old_map.items() if seg == "NSE_EQ"}
    new_by_id = {sid: sym for sym, (sid, seg) in new_map.items() if seg == "NSE_EQ"}
    return sorted((sid, old_by_id[sid], new) for sid, new in new_by_id.items()
                  if sid in old_by_id and old_by_id[sid] != new)


def apply(data_dir: str | Path, db, security_id: str, old: str, new: str, *, on: str) -> dict[str, Any]:
    """Rename the curated files, record the rename, move the catalog row. Never overwrites a file under `new`."""
    lay = DataLayout(data_dir)
    moved = []
    for tf in TIMEFRAMES:
        folder = lay.bars_dir(tf)
        src, dst = folder / f"{old}.parquet", folder / f"{new}.parquet"
        if src.exists() and not dst.exists():
            os.replace(src, dst)
            (folder / f"{old}.parquet.lock").unlink(missing_ok=True)
            moved.append(tf)
    p = _path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"security_id": security_id, "old": old, "new": new, "on": on, "at": utc_iso()},
                            sort_keys=True) + "\n")
    if db is not None:
        from .catalog import refresh

        with db.transaction() as conn:
            conn.execute("UPDATE bar_series SET symbol = ? WHERE security_id = ?", (new, security_id))
        refresh(db, data_dir, symbols={new})
    return {"security_id": security_id, "old": old, "new": new, "moved": moved}
