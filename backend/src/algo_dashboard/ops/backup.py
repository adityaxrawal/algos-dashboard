"""Nightly SQLite online backup, checksum verification, restore drill, and log rotation (Phase 0 Q12)."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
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


# --- fix plan P8-2 (ADR 0011): incremental, checksum-manifested backup of `data/` ---------------------------------------

_DATA_SNAPSHOT = "data-"
_SKIP_TOP = {"logs", "quarantine", "state", "__pycache__"}  # logs rotate, quarantine is scratch, live.db is in use
_SKIP_NAMES = {"algo.db", "algo.db-wal", "algo.db-shm"}      # SQLite has its own online backup (`algod backup`)
_SKIP_SUFFIXES = (".lock", ".tmp", ".part")


def _data_files(data_dir: Path):
    for p in sorted(data_dir.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        rel = p.relative_to(data_dir)
        if rel.parts[0] in _SKIP_TOP or p.name in _SKIP_NAMES or p.name.endswith(_SKIP_SUFFIXES) or p.name.startswith("."):
            continue
        yield rel.as_posix(), p


def _snapshots(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and p.name.startswith(_DATA_SNAPSHOT)) if root.exists() else []


def backup_data(data_dir: str | Path, root: str | Path, *, keep: int = 14, now: datetime | None = None) -> dict[str, Any]:
    """One dated snapshot of `data_dir` under `root`. A file unchanged since the previous snapshot (same size and mtime) is
    hard-linked to it and keeps its recorded hash, so a daily run reads and stores only what changed. `manifest.json` lists
    every file with size, mtime and sha256. Snapshots beyond `keep` are deleted (links keep the survivors whole)."""
    data_dir, root = Path(data_dir), Path(root)
    root.mkdir(parents=True, exist_ok=True)
    stamp = (now.astimezone(timezone.utc) if now else utc_now()).strftime("%Y%m%d-%H%M%S")
    snap = root / f"{_DATA_SNAPSHOT}{stamp}"
    if snap.exists():
        raise FileExistsError(f"snapshot {snap.name} already exists")
    prev_dirs = _snapshots(root)
    prev_dir = prev_dirs[-1] if prev_dirs else None
    prev: dict[str, Any] = {}
    if prev_dir and (prev_dir / "manifest.json").exists():
        prev = json.loads((prev_dir / "manifest.json").read_text())["files"]
    files: dict[str, dict[str, Any]] = {}
    copied = linked = nbytes = 0
    tmp = root / f".{snap.name}.partial"
    shutil.rmtree(tmp, ignore_errors=True)
    for rel, src in _data_files(data_dir):
        st = src.stat()
        dst = tmp / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        old = prev.get(rel)
        if old and prev_dir and old["size"] == st.st_size and old["mtime_ns"] == st.st_mtime_ns and (prev_dir / rel).exists():
            os.link(prev_dir / rel, dst)
            files[rel] = old
            linked += 1
            continue
        shutil.copy2(src, dst)
        files[rel] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": _sha256_file(dst)}
        copied += 1
        nbytes += st.st_size
    manifest = {"created_at": utc_iso(now or utc_now()), "source": str(data_dir), "files": files}
    (tmp / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True))
    tmp.rename(snap)  # a snapshot appears whole or not at all
    for old_snap in _snapshots(root)[:-keep] if keep > 0 else []:
        shutil.rmtree(old_snap)
    return {"snapshot_dir": str(snap), "files": len(files), "copied": copied, "linked": linked, "bytes_copied": nbytes}


def verify_data_backup(snapshot_dir: str | Path, *, sample: int = 25, seed: int | None = None) -> dict[str, Any]:
    """Re-hash a random sample of a snapshot's files against its manifest (`--restore-check`)."""
    import random

    snap = Path(snapshot_dir)
    files = json.loads((snap / "manifest.json").read_text())["files"]
    names = sorted(files)
    picked = random.Random(seed).sample(names, min(sample, len(names)))  # nosec B311 - sampling, not security
    bad = [n for n in picked if not (snap / n).exists() or _sha256_file(snap / n) != files[n]["sha256"]]
    return {"checked": len(picked), "bad": sorted(bad), "passed": not bad, "snapshot": snap.name}


def newest_data_backup(root: str | Path) -> Path | None:
    snaps = _snapshots(Path(root))
    return snaps[-1] if snaps else None
