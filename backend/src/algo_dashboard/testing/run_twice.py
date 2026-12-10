"""Run-twice contract (data-commands fix plan P0-2, audit E1): a fetcher run a second time over the same range must send
no request and change no data file. Each fake source counts its requests; this helper compares two runs."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

# Bookkeeping that may change on any run: SQLite files, logs and the shared request budget.
_IGNORED_DIRS = frozenset({"logs", "state"})
_IGNORED_SUFFIXES = (".db", ".db-wal", ".db-shm", ".db-journal", ".lock")


def snapshot(root: Path) -> dict[str, str]:
    """sha256 of every data file under `root`, keyed by relative path (bookkeeping files left out)."""
    out: dict[str, str] = {}
    for path in sorted(Path(root).rglob("*")):
        rel = path.relative_to(root)
        if not path.is_file() or _IGNORED_DIRS & set(rel.parts) or path.name.endswith(_IGNORED_SUFFIXES):
            continue
        out[str(rel)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


@dataclass(frozen=True)
class RunTwice:
    first_requests: int
    second_requests: int
    changed_files: list[str]


def run_twice(run: Callable[[], None], requests: Callable[[], int], data_dir: Path) -> RunTwice:
    """Run `run` twice; `requests` returns the fake source's running request count."""
    run()
    first = requests()
    before = snapshot(data_dir)
    run()
    second = requests() - first
    after = snapshot(data_dir)
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    return RunTwice(first, second, changed)


def assert_second_run_is_free(run: Callable[[], None], requests: Callable[[], int], data_dir: Path) -> RunTwice:
    result = run_twice(run, requests, data_dir)
    assert result.first_requests > 0, "the first run sent no request: the test does not exercise the fetcher"
    assert result.second_requests == 0, f"second run sent {result.second_requests} request(s)"
    assert result.changed_files == [], f"second run changed {result.changed_files}"
    return result
