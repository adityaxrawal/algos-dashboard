"""Fix plan P5-1: the `constituents-apply` rules live in `data/constituents.apply_corrections`, not in the handler."""

from __future__ import annotations

import pandas as pd
import pytest

from algo_dashboard.data.constituents import apply_corrections


def _write(base, fixes):
    draft = pd.DataFrame([("2020-03-01", "AAA", "add", "pr1"), ("2020-03-01", "BBB", "remove", "pr1")],
                         columns=["effective_date", "symbol", "action", "source"])
    draft.to_csv(base / "changes_draft.csv", index=False)
    pd.DataFrame(fixes, columns=["op", "effective_date", "symbol", "action", "source"]).to_csv(
        base / "corrections.csv", index=False)


def test_drop_add_and_stale(tmp_path):
    _write(tmp_path, [("drop", "2020-03-01", "BBB", "remove", ""), ("add", "2020-04-01", "CCC", "add", "fix"),
                      ("drop", "2019-01-01", "ZZZ", "add", ""), ("add", "2020-03-01", "AAA", "add", "")])
    res = apply_corrections(tmp_path)
    assert (res["changes"], res["dropped"], res["added"]) == (2, 1, 1)
    assert len(res["stale"]) == 2
    out = pd.read_csv(tmp_path / "changes.csv")
    assert set(out["symbol"]) == {"AAA", "CCC"}


def test_unknown_op_is_an_error(tmp_path):
    _write(tmp_path, [("zap", "2020-03-01", "AAA", "add", "")])
    with pytest.raises(ValueError, match="unknown op"):
        apply_corrections(tmp_path)
