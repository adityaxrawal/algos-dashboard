"""Frontend plan PRC-3 — a generated universe (algod constituents-build) cannot be replaced or deleted from the UI."""

from __future__ import annotations

import hashlib
import json

import pytest

from algo_dashboard.errors import AppError
from algo_dashboard.services import universes as uni

CSV = "symbol,valid_from,valid_to\nAAA,2020-01-01,2030-01-01\nBBB,2020-01-01,2021-01-01\n"


def test_user_universes_stay_editable(tmp_path):
    uni.save_universe(tmp_path, "mine", CSV)
    uni.save_universe(tmp_path, "mine", CSV)  # replace is fine
    row = next(u for u in uni.list_universes(tmp_path) if u["name"] == "mine")
    assert row["read_only"] is False and row["generated_by"] is None
    uni.delete_universe(tmp_path, "mine")


def test_generated_universe_writes_a_sidecar_with_a_content_hash(tmp_path):
    uni.save_universe(tmp_path, "gen", CSV, generated_by="algod constituents-build")
    meta = json.loads((tmp_path / "universes" / "gen.meta.json").read_text())
    assert meta["generated_by"] == "algod constituents-build"
    assert meta["content_hash"] == hashlib.sha256((tmp_path / "universes" / "gen.csv").read_bytes()).hexdigest()
    row = next(u for u in uni.list_universes(tmp_path) if u["name"] == "gen")
    assert row["read_only"] is True and row["content_hash"] == meta["content_hash"] and row["generated_by"]
    assert uni.get_universe(tmp_path, "gen")["read_only"] is True
    assert not any(u["name"] == "gen.meta" for u in uni.list_universes(tmp_path))  # the sidecar is not a universe


def test_api_replace_and_delete_of_a_generated_universe_are_refused(tmp_path):
    uni.save_universe(tmp_path, "gen", CSV, generated_by="algod constituents-build")
    before = (tmp_path / "universes" / "gen.csv").read_text()
    with pytest.raises(AppError) as e:
        uni.save_universe(tmp_path, "gen", "symbol,valid_from,valid_to\nZZZ,2020-01-01,2030-01-01\n")
    assert e.value.error_code == "UNIVERSE_READ_ONLY" and e.value.http_status == 409
    assert "constituents-build" in e.value.message
    with pytest.raises(AppError) as e2:
        uni.delete_universe(tmp_path, "gen")
    assert e2.value.error_code == "UNIVERSE_READ_ONLY"
    assert (tmp_path / "universes" / "gen.csv").read_text() == before


def test_the_builder_may_rebuild_its_own_universe_and_the_hash_follows(tmp_path):
    uni.save_universe(tmp_path, "gen", CSV, generated_by="algod constituents-build")
    h1 = json.loads((tmp_path / "universes" / "gen.meta.json").read_text())["content_hash"]
    uni.save_universe(tmp_path, "gen", CSV.replace("AAA", "CCC"), generated_by="algod constituents-build")
    h2 = json.loads((tmp_path / "universes" / "gen.meta.json").read_text())["content_hash"]
    assert h1 != h2


def test_lock_marks_an_existing_universe_without_changing_it(tmp_path):
    uni.save_universe(tmp_path, "old", CSV)
    csv_before = (tmp_path / "universes" / "old.csv").read_bytes()
    uni.lock_universe(tmp_path, "old", generated_by="adopted: built before read-only locking existed")
    assert (tmp_path / "universes" / "old.csv").read_bytes() == csv_before
    with pytest.raises(AppError):
        uni.delete_universe(tmp_path, "old")
    with pytest.raises(AppError):
        uni.lock_universe(tmp_path, "missing", generated_by="x")
