"""Nightly SQLite online backup, checksum verification, restore drill, and log rotation (Phase 0 Q12)."""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..clock import utc_iso, utc_now


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def default_backup_root() -> Path:
    return Path.home() / "Backups" / "algo-dashboard"


def create_backup(
    data_dir: Path,
    config_dir: Path,
    *,
    backup_root: Path | None = None,
    retention: int = 30,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Create a timestamped online SQLite + config + journal backup with SHA256 manifest."""
    root = Path(backup_root) if backup_root is not None else default_backup_root()
    root.mkdir(parents=True, exist_ok=True)
    ts = (now.astimezone(timezone.utc) if now else utc_now()).strftime("%Y%m%d-%H%M%S") + "Z"
    snap_dir = root / f"snapshot-{ts}"
    snap_dir.mkdir(parents=True, exist_ok=True)

    checksums: dict[str, str] = {}

    # 1) SQLite online backup (safe alongside live WAL connections)
    db_src = Path(data_dir) / "algo.db"
    if db_src.exists():
        db_dst = snap_dir / "algo.db"
        with sqlite3.connect(str(db_src)) as src_conn, sqlite3.connect(str(db_dst)) as dst_conn:
            src_conn.backup(dst_conn)
        checksums["algo.db"] = _sha256_file(db_dst)

    # 2) Configs (`config/*.json`, `events.csv`)
    if Path(config_dir).exists():
        cfg_dst = snap_dir / "config"
        cfg_dst.mkdir(exist_ok=True)
        for p in sorted(Path(config_dir).iterdir()):
            if p.is_file() and p.suffix in (".json", ".csv"):
                target = cfg_dst / p.name
                shutil.copy2(p, target)
                checksums[f"config/{p.name}"] = _sha256_file(target)

    # 3) Journals & strategy recovery state (`data/journal/*.{csv,json}`)
    j_src = Path(data_dir) / "journal"
    if j_src.exists():
        j_dst = snap_dir / "journal"
        j_dst.mkdir(exist_ok=True)
        for p in sorted(j_src.iterdir()):
            if p.is_file() and p.suffix in (".csv", ".json", ".jsonl"):
                target = j_dst / p.name
                shutil.copy2(p, target)
                checksums[f"journal/{p.name}"] = _sha256_file(target)

    # 4) M32.10: immutable raw files, copied once into a mirror beside the snapshots (never pruned with them)
    raw = backup_raw(data_dir, root / "raw-mirror")

    manifest = {
        "created_at_utc": utc_iso(),
        "snapshot_dir": str(snap_dir),
        "file_count": len(checksums),
        "checksums": checksums,
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))

    # Retention pruning (keep newest `retention` snapshots)
    snapshots = sorted(p for p in root.iterdir() if p.is_dir() and p.name.startswith("snapshot-"))
    pruned: list[str] = []
    if retention > 0 and len(snapshots) > retention:
        for old in snapshots[: len(snapshots) - retention]:
            shutil.rmtree(old)
            pruned.append(old.name)

    return {**manifest, "pruned": pruned, "raw": raw}


def backup_raw(data_dir: Path, mirror: Path) -> dict[str, Any]:
    """Copy `data/raw/**` into `mirror` incrementally. Raw parquet files are immutable: one already mirrored with the
    same size is skipped, one whose size differs is reported (`mismatched`) and the first copy kept. A `.jsonl` manifest
    is append-only: re-copied when it grew. Only bytes not yet backed up are read."""
    from ..data.layout import DataLayout

    src_root = DataLayout(data_dir).raw_root()
    rep: dict[str, Any] = {"copied": 0, "skipped": 0, "bytes": 0, "mismatched": []}
    if not src_root.exists():
        return rep
    for src in sorted(p for p in src_root.rglob("*") if p.is_file()):
        rel = src.relative_to(src_root).as_posix()
        dst = mirror / rel
        size = src.stat().st_size
        if dst.exists():
            have = dst.stat().st_size
            if have == size:
                rep["skipped"] += 1
                continue
            if not (src.suffix == ".jsonl" and size > have):
                rep["mismatched"].append(rel)
                continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".part")
        shutil.copyfile(src, tmp)
        tmp.replace(dst)
        rep["copied"] += 1
        rep["bytes"] += size
    return rep


def verify_backup_restore(
    snapshot_dir: Path,
    *,
    restore_target: Path | None = None,
) -> dict[str, Any]:
    """Restore snapshot into an isolated target dir and verify checksums + SQLite integrity."""
    snap = Path(snapshot_dir)
    manifest_path = snap / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Missing manifest.json in {snap}")
    manifest = json.loads(manifest_path.read_text())
    expected: dict[str, str] = manifest.get("checksums") or {}

    mismatches: list[str] = []
    verified_files = 0

    def _run(target: Path) -> dict[str, Any]:
        nonlocal verified_files
        for rel, exp_hash in expected.items():
            src_f = snap / rel
            if not src_f.exists():
                mismatches.append(f"missing:{rel}")
                continue
            dst_f = target / rel
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_f, dst_f)
            actual = _sha256_file(dst_f)
            if actual != exp_hash:
                mismatches.append(f"checksum_mismatch:{rel}")
            else:
                verified_files += 1

        db_ok = True
        integrity_msg = "no_db"
        db_restored = target / "algo.db"
        if db_restored.exists():
            with sqlite3.connect(str(db_restored)) as conn:
                row = conn.execute("PRAGMA integrity_check").fetchone()
                integrity_msg = str(row[0]) if row else "unknown"
                db_ok = integrity_msg.lower() == "ok"

        return {
            "passed": db_ok and len(mismatches) == 0,
            "verified_files": verified_files,
            "expected_files": len(expected),
            "mismatches": mismatches,
            "sqlite_integrity": integrity_msg,
        }

    if restore_target is not None:
        Path(restore_target).mkdir(parents=True, exist_ok=True)
        return _run(Path(restore_target))
    with tempfile.TemporaryDirectory(prefix="algod-restore-drill-") as tmp:
        return _run(Path(tmp))


def rotate_old_logs(logs_dir: Path, *, max_age_days: int = 90, now: datetime | None = None) -> dict[str, int]:
    """Compress log files older than 1 day and delete archives older than `max_age_days`."""
    root = Path(logs_dir)
    if not root.exists():
        return {"compressed": 0, "deleted": 0}
    ref = now.astimezone(timezone.utc) if now else utc_now()
    compress_before = (ref - timedelta(days=1)).timestamp()
    delete_before = (ref - timedelta(days=max_age_days)).timestamp()

    compressed = deleted = 0
    for p in sorted(root.iterdir()):
        if not p.is_file():
            continue
        mtime = p.stat().st_mtime
        if p.suffix in (".log", ".jsonl") and mtime < compress_before:
            gz_path = Path(f"{p}.gz")
            with p.open("rb") as src, gzip.open(gz_path, "wb") as dst:
                shutil.copyfileobj(src, dst)
            p.unlink()
            compressed += 1
        elif p.suffix == ".gz" and mtime < delete_before:
            p.unlink()
            deleted += 1
    return {"compressed": compressed, "deleted": deleted}
