"""M15 — `algod new-strategy` generator: templates compile, load, and satisfy the plugin contract; files are never overwritten."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from algo_dashboard import scaffold
from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.errors import AppError
from algo_dashboard.strategies import registry
from algo_dashboard.types import Instrument, Segment

KINDS = ("blank", "mean-reversion", "momentum")


def test_names_are_validated_and_mapped_to_a_module():
    assert scaffold.module_name("vwap-fade") == "vwap_fade"
    for bad in ("", "Has Caps", "a", "9start", "x" * 60, "../up", "ends-", "double--dash"):
        with pytest.raises(AppError) as e:
            scaffold.render(bad, "blank")
        assert e.value.error_code == "INVALID_PARAMS", bad
    with pytest.raises(AppError):
        scaffold.render("ok-name", "no-such-kind")
    with pytest.raises(AppError):
        scaffold.render("reference-sma", "blank")  # collides with a registered plugin


@pytest.mark.parametrize("kind", KINDS)
def test_every_template_renders_valid_python_with_the_expected_files(kind):
    files = scaffold.render("demo-strat", kind)
    assert set(files) == {
        "src/algo_dashboard/strategies/demo_strat/__init__.py",
        "src/algo_dashboard/strategies/demo_strat/strategy.py",
        "tests/test_plugin_demo_strat.py",
        "tests/fixtures/golden_demo_strat_expected.json",
    }
    for path, text in files.items():
        if path.endswith(".py"):
            compile(text, path, "exec")
    assert "HYPOTHESIS" in files["src/algo_dashboard/strategies/demo_strat/strategy.py"]  # the roadmap requires a written hypothesis


def _load(files: dict[str, str], tmp_path: Path, mod: str):
    pkg = tmp_path / mod
    pkg.mkdir()
    for rel, text in files.items():
        if rel.startswith("src/algo_dashboard/strategies/"):
            (pkg / Path(rel).name).write_text(text)
    spec = importlib.util.spec_from_file_location(f"algo_dashboard.strategies.{mod}", pkg / "__init__.py", submodule_search_locations=[str(pkg)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _bars(seed, n=300):
    out = {}
    for k, s in enumerate(("SYN",)):
        rng = np.random.default_rng(seed + k)
        close = 100 + np.cumsum(rng.normal(0, 1.5, n))
        open_ = np.concatenate([[close[0]], close[:-1]])
        df = pd.DataFrame({"open": open_, "high": np.maximum(open_, close) + 1, "low": np.minimum(open_, close) - 1, "close": close, "volume": 1000.0},
                          index=pd.bdate_range("2025-01-01", periods=n, tz="UTC"))
        out[s] = df
    return out


@pytest.mark.parametrize("kind", KINDS)
def test_generated_plugins_register_construct_run_and_are_deterministic(kind, tmp_path):
    mod = f"scaf_{kind.replace('-', '_')}"
    module = _load(scaffold.render(f"scaf-{kind}", kind), tmp_path, mod)
    cls = registry.get(f"scaf-{kind}")
    try:
        assert cls is not None and cls.name == f"scaf-{kind}" and cls.params_model.model_json_schema()["properties"]
        insts = {"SYN": Instrument("1", "SYN", Segment.NSE_EQ, "EQUITY")}
        params = cls.params_model().model_dump()
        zero = CostModel(**{f: 0.0 for f in CostModel.__dataclass_fields__})

        def run(seed: int, n: int):
            return BacktestEngine(insts, cost_model=zero, starting_capital=1_000_000.0, allow_overnight=True).run(cls(**params), _bars(seed, n))

        pd.testing.assert_frame_equal(run(5, 300).trades, run(5, 300).trades)
        if kind != "blank":
            # the plugin-contract test feeds every plugin 140 bars of seed 3 and insists on at least one intent
            assert len(run(3, 140).fills) > 0, f"the {kind} template must trade on the contract data or it fails the quality bar"
    finally:
        registry.unregister(f"scaf-{kind}")
        sys.modules.pop(f"algo_dashboard.strategies.scaf_{kind.replace('-', '_')}", None)
    assert module is not None


def test_the_golden_fixture_is_a_draft_that_the_generated_test_will_not_pass_off_as_verified():
    import json

    files = scaffold.render("demo-strat", "mean-reversion")
    fx = json.loads(files["tests/fixtures/golden_demo_strat_expected.json"])
    assert fx["hand_verified"] is False and fx["expected_trades"] is None and len(fx["closes"]) >= 20
    test_src = files["tests/test_plugin_demo_strat.py"]
    assert "hand_verified" in test_src and "pytest.skip" in test_src


def test_write_refuses_to_overwrite_and_dry_run_touches_nothing(tmp_path):
    (tmp_path / "src/algo_dashboard/strategies").mkdir(parents=True)
    (tmp_path / "tests/fixtures").mkdir(parents=True)
    preview = scaffold.write_files("demo-strat", "blank", root=tmp_path, dry_run=True)
    assert sorted(preview) and not (tmp_path / "src/algo_dashboard/strategies/demo_strat").exists()
    written = scaffold.write_files("demo-strat", "blank", root=tmp_path)
    assert all((tmp_path / p).exists() for p in written)
    with pytest.raises(AppError) as e:
        scaffold.write_files("demo-strat", "blank", root=tmp_path)
    assert e.value.error_code == "CONFLICT" and "already exists" in str(e.value)
    # a partial collision writes nothing at all
    (tmp_path / "src/algo_dashboard/strategies/other_one").mkdir()
    (tmp_path / "tests/fixtures/golden_other_one_expected.json").write_text("{}")
    with pytest.raises(AppError):
        scaffold.write_files("other-one", "blank", root=tmp_path)
    assert not (tmp_path / "tests/test_plugin_other_one.py").exists()


def test_cli_new_strategy(tmp_path, capsys):
    from algo_dashboard import cli

    (tmp_path / "src/algo_dashboard/strategies").mkdir(parents=True)
    (tmp_path / "tests/fixtures").mkdir(parents=True)
    args = cli.build_parser().parse_args(["new-strategy", "cli-made", "--kind", "momentum", "--root", str(tmp_path)])
    args.func(args, None)
    out = capsys.readouterr().out
    assert "tests/test_plugin_cli_made.py" in out and (tmp_path / "src/algo_dashboard/strategies/cli_made/strategy.py").exists()
    dry = cli.build_parser().parse_args(["new-strategy", "dry-one", "--root", str(tmp_path), "--dry-run"])
    dry.func(dry, None)
    assert not (tmp_path / "src/algo_dashboard/strategies/dry_one").exists()
