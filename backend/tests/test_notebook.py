"""M15 — notebook helper: same engine/costs as the UI, no private copy of the logic, no persistence unless asked."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.data.store import BarStore
from algo_dashboard.errors import AppError
from algo_dashboard.research import notebook


@pytest.fixture()
def seeded(tmp_path, monkeypatch):
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    rng = np.random.default_rng(11)
    n = 260
    close = 100 + np.cumsum(rng.normal(0, 1.5, n))
    open_ = np.concatenate([[close[0]], close[:-1]])
    idx = pd.bdate_range("2025-01-01", periods=n, tz="Asia/Kolkata")
    df = pd.DataFrame({"open": open_, "high": np.maximum(open_, close) + 1, "low": np.minimum(open_, close) - 1, "close": close, "volume": 1_000_000.0}, index=idx)
    df.index.name = "timestamp"
    BarStore(tmp_path).save("SYN", df, "daily")
    return tmp_path, str(idx[0].date()), str(idx[-1].date())


def test_bars_reads_the_platform_store(seeded):
    _, lo, hi = seeded
    data = notebook.bars(["syn"], "daily", lo, hi)
    assert list(data) == ["SYN"] and len(data["SYN"]) > 200 and {"open", "close", "volume"} <= set(data["SYN"].columns)


def test_backtest_matches_a_second_identical_run_and_does_not_persist(seeded):
    tmp, lo, hi = seeded
    kw = {"strategy_id": "reference-sma", "symbols": ["SYN"], "start": lo, "end": hi, "params": {"fast": 5, "slow": 20, "qty": 10, "product": "CNC"}}
    a, b = notebook.backtest(**kw), notebook.backtest(**kw)
    pd.testing.assert_frame_equal(a.result.trades, b.result.trades)
    assert len(a.result.trades) > 0 and a.config["strategy_id"] == "reference-sma"
    assert isinstance(a.metrics, dict) and a.metrics
    before = {p.relative_to(tmp) for p in tmp.rglob("*") if p.is_file() and "bars" not in p.parts and p.suffix != ".parquet"}
    notebook.backtest(**kw)
    after = {p.relative_to(tmp) for p in tmp.rglob("*") if p.is_file() and "bars" not in p.parts and p.suffix != ".parquet"}
    assert after - before == set()  # exploratory: no run artifacts, manifests or hashes written; F4 stays the system of record


def test_costs_are_the_platform_costs_not_zero(seeded):
    _, lo, hi = seeded
    base = {"strategy_id": "reference-sma", "symbols": ["SYN"], "start": lo, "end": hi, "params": {"qty": 10, "product": "CNC"}}
    with_costs = notebook.backtest(**base)
    assert float(with_costs.result.trades["costs"].sum()) > 0


def test_bad_inputs_raise_the_platform_errors(seeded):
    _, lo, hi = seeded
    with pytest.raises(AppError) as e:
        notebook.backtest("reference-sma", ["SYN"], hi, lo)
    assert e.value.error_code == "INVALID_PARAMS"
    with pytest.raises(AppError):
        notebook.backtest("no-such-strategy", ["SYN"], lo, hi)


def test_summary_is_a_plain_dataframe_and_plots_need_matplotlib_or_say_so(seeded):
    _, lo, hi = seeded
    run = notebook.backtest("reference-sma", ["SYN"], lo, hi, params={"qty": 10, "product": "CNC"})
    s = run.summary()
    assert isinstance(s, pd.Series) and "sharpe" in {k.lower() for k in s.index}
    try:
        import matplotlib
    except ImportError:
        with pytest.raises(ImportError, match="matplotlib"):
            notebook.plot_equity(run)
    else:

        matplotlib.use("Agg")
        assert notebook.plot_equity(run) is not None


def test_research_wrapper_runs_an_optimisation_with_the_documented_keys(seeded):
    _, lo, hi = seeded
    res = notebook.research(
        "optimize", "reference-sma", ["SYN"], lo, hi, objective="sharpe", method="grid",
        param_ranges={"fast": {"min": 3, "max": 7, "step": 2}, "slow": {"values": [20, 30]}}, params={"qty": 10, "product": "CNC"}, holdout_pct=20,
    )
    assert res["kind"] == "optimize" and res["run_id"].startswith("rs-")
    assert "trials" in res or "best" in res


def test_example_notebooks_are_valid_and_their_code_compiles():
    import json

    from algo_dashboard.paths import BACKEND_ROOT

    for path in sorted((BACKEND_ROOT / "notebooks").glob("*.ipynb")):
        nbk = json.loads(path.read_text())
        assert nbk["nbformat"] == 4
        for cell in nbk["cells"]:
            if cell["cell_type"] == "code":
                compile("".join(cell["source"]), str(path), "exec")
