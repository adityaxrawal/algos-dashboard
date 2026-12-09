"""M32.4 — freeze today's curated bars as raw generation 0 before M32.5 starts building curated series from raw.

`data/<tf>/<SYM>.parquet` is copied byte for byte to `data/raw/legacy/bars_<tf>/<SYM>.parquet` (read-only) with a
manifest line per file (`source: legacy_snapshot`, sha256 of source and copy). The label is honest: these files are
an already-repaired mix of Dhan fetches and NSE rebuilds, not untouched Dhan responses. Curated files are only read.
A copy that already exists is checked, never overwritten."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ..clock import RealClock
from .layout import DataLayout


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def freeze_legacy(data_dir: str | Path, *, timeframes: Iterable[str] = ("daily", "5m"),
                  progress=lambda msg: None) -> dict[str, Any]:
    lay = DataLayout(data_dir)
    now = RealClock().now_utc()
    out: dict[str, Any] = {"started_at": now.isoformat(), "copied": 0, "already": 0, "mismatched": [], "bytes": 0,
                           "timeframes": {}}
    for tf in timeframes:
        src_dir = lay.bars_dir(tf)
        dst_dir = lay.raw("legacy", f"bars_{tf}")
        dst_dir.mkdir(parents=True, exist_ok=True)
        files = sorted(src_dir.glob("*.parquet")) if src_dir.exists() else []
        n = 0
        with (dst_dir / "manifest.jsonl").open("a", encoding="utf-8") as man:
            for i, src in enumerate(files, 1):
                dst = dst_dir / src.name
                sha = _sha(src)
                if dst.exists():
                    if _sha(dst) == sha:
                        out["already"] += 1
                    else:
                        out["mismatched"].append(f"{tf}/{src.name}")
                    continue
                tmp = dst_dir / f".{src.name}.tmp"
                shutil.copyfile(src, tmp)
                if _sha(tmp) != sha:  # the source changed under us (a running fetch): leave it for the next run
                    tmp.unlink(missing_ok=True)
                    out["mismatched"].append(f"{tf}/{src.name}")
                    continue
                os.link(tmp, dst)
                tmp.unlink()
                os.chmod(dst, 0o444)
                size = dst.stat().st_size
                man.write(json.dumps({"file": src.name, "symbol": src.stem, "timeframe": tf, "source": "legacy_snapshot",
                                      "sha256": sha, "bytes": size, "copied_at": now.isoformat()}, sort_keys=True) + "\n")
                out["copied"] += 1
                out["bytes"] += size
                n += 1
                if i % 200 == 0:
                    progress(f"{tf}: {i}/{len(files)}")
        out["timeframes"][tf] = {"files": len(files), "copied": n}
    out["finished_at"] = RealClock().now_utc().isoformat()
    report = lay.reports() / f"legacy-freeze-{now.date().isoformat()}.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(out, indent=2), encoding="utf-8")
    out["report"] = str(report)
    return out
