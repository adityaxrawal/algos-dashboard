"""M32.1 — one owner of data paths. Curated paths stay where they are on disk; the new zones are data/raw and data/state.
The lint below forbids building a data-zone path by hand outside `data/layout.py` (an allow-list that only shrinks)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from algo_dashboard.data.layout import DataLayout

SRC = Path(__file__).resolve().parents[1] / "src" / "algo_dashboard"


def test_curated_paths_are_unchanged_on_disk(tmp_path):
    lay = DataLayout(tmp_path)
    assert lay.bars("RELIANCE", "daily") == tmp_path / "daily" / "RELIANCE.parquet"
    assert lay.bars("NIFTY", "5m") == tmp_path / "5m" / "NIFTY.parquet"
    assert lay.fno() == tmp_path / "fno" and lay.reports() == tmp_path / "reports"
    assert lay.reports("x.json") == tmp_path / "reports" / "x.json"
    assert lay.instruments() == tmp_path / "instruments" and lay.universes() == tmp_path / "universes"
    assert lay.logs() == tmp_path / "logs" and lay.futures() == tmp_path / "futures"


def test_new_zones_raw_and_state(tmp_path):
    lay = DataLayout(tmp_path)
    assert lay.raw("dhan", "bars_1m") == tmp_path / "raw" / "dhan" / "bars_1m"
    assert lay.state("dhan_budget.db") == tmp_path / "state" / "dhan_budget.db"
    assert lay.live_db() == tmp_path / "state" / "live.db"
    assert lay.server_lock() == tmp_path / "state" / "server.lock"


@pytest.mark.parametrize("bad", ["../etc", "a/b", ""])
def test_names_cannot_escape_the_root(tmp_path, bad):
    lay = DataLayout(tmp_path)
    with pytest.raises(ValueError):
        lay.state(bad)
    with pytest.raises(ValueError):
        lay.bars(bad or "x/y", "daily")


def test_bar_store_and_layout_agree(tmp_path):
    from algo_dashboard.data.store import BarStore

    assert BarStore(tmp_path)._path("TCS", "5m") == DataLayout(tmp_path).bars("TCS", "5m")


# data-dir zones that must come from DataLayout: `<data dir> / "<zone>"` built by hand elsewhere is refused.
ZONES = ("fno", "raw", "state", "reports", "futures", "logs")
DATA_ROOT = r"(data_dir\(\)|data_dir|settings\.data_dir|self\.data_dir|root|ddir|base_dir)"
PATTERN = re.compile(DATA_ROOT + r"\)?\s*/\s*\"(" + "|".join(ZONES) + r")\"")
ALLOWED: dict[str, int] = {}  # legacy sites still to move (file -> count); may only shrink


def test_no_hand_built_zone_paths_outside_the_layout():
    found: dict[str, int] = {}
    for path in SRC.rglob("*.py"):
        rel = path.relative_to(SRC).as_posix()
        if rel == "data/layout.py":
            continue
        n = len(PATTERN.findall(path.read_text(encoding="utf-8")))
        if n:
            found[rel] = n
    over = {f: n for f, n in found.items() if n > ALLOWED.get(f, 0)}
    assert not over, f"build these paths with DataLayout (data/layout.py): {over}"
