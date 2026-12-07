"""`algod new-strategy` — generate a strategy plugin that already follows the plugin contract.

Files written (never overwritten; all-or-nothing):
  src/algo_dashboard/strategies/<mod>/__init__.py   registers the plugin
  src/algo_dashboard/strategies/<mod>/strategy.py   params model + strategy with a HYPOTHESIS block to fill in
  tests/test_plugin_<mod>.py                        golden-fixture test
  tests/fixtures/golden_<mod>_expected.json         a DRAFT fixture

The golden fixture is deliberately a draft: its test SKIPS (printing what the code actually did) until a human checks the trades by
hand against the closes and sets `hand_verified: true` — generating "expected" trades from the code's own output would be circular.
The generic plugin-contract tests (determinism, no lookahead, valid intents, a fixture exists) pick the new plugin up automatically;
`blank` fails the "produced intents" check on purpose until you write the logic.

Pairs / multi-leg templates are not offered: the generic contract runs every plugin on ONE synthetic symbol, so a two-leg strategy
cannot satisfy it with defaults.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .errors import AppError
from .paths import BACKEND_ROOT
from .strategies import registry

KINDS = ("blank", "mean-reversion", "momentum")
NAME_RE = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
ROOT = BACKEND_ROOT


def _bad(msg: str, code: str = "INVALID_PARAMS", status: int = 400) -> AppError:
    return AppError(msg, error_code=code, http_status=status)


def module_name(name: str) -> str:
    return name.replace("-", "_")


def _check(name: str, kind: str) -> None:
    if not (3 <= len(name) <= 40 and NAME_RE.match(name)):
        raise _bad("strategy id must be 3-40 chars: lowercase letters, digits and single hyphens, starting with a letter (e.g. vwap-fade)")
    if kind not in KINDS:
        raise _bad(f"kind must be one of {', '.join(KINDS)}")
    registry.discover()
    if registry.get(name) is not None:
        raise _bad(f"a strategy named {name!r} is already registered", "CONFLICT", 409)


def _class_name(name: str) -> str:
    return "".join(p.capitalize() for p in name.split("-"))


_HEADER = '''"""{title} — scaffolded by `algod new-strategy` ({kind}).

HYPOTHESIS (write this BEFORE you backtest — the M7 checklist asks for it)
  What behaviour does this exploit, and why should it persist after costs?
  TODO

EXPECTED FAILURE MODES
  When should this lose money? Which regime kills it?
  TODO

Rules (completed bars only; `ctx.history` already ends at "now"):
{rules}
"""

from __future__ import annotations

from pydantic import BaseModel, Field{validator_import}

from ...types import OrderIntent, OrderType, ProductType, Side
from ..base import Strategy
'''

_PRODUCT = '    product: ProductType = Field(ProductType.INTRADAY, description="INTRADAY flattens at square-off; CNC may be held overnight")\n'

_TEMPLATES: dict[str, dict[str, str]] = {
    "blank": {
        "rules": "  TODO: describe entries and exits here.",
        "validator_import": "",
        "body": '''
class {cls}Params(BaseModel):
    qty: int = Field(1, gt=0, le=100_000, description="Shares per entry (replace with ctx.size() to use the UI's sizing mode)")
''' + _PRODUCT + '''

class {cls}(Strategy):
    name = "{name}"
    version = "0.1.0"
    summary = "TODO: one-line hypothesis"
    params_model = {cls}Params
    segments = ("NSE_EQ",)
    timeframes = ("5m", "15m", "daily")
    allows_overnight = False

    def __init__(self, qty: int = 1, product: ProductType | str = ProductType.INTRADAY) -> None:
        p = {cls}Params(qty=qty, product=ProductType(product))
        self.qty, self.product = p.qty, p.product

    @property
    def warmup_bars(self) -> int:
        return 1

    def on_bar(self, ctx) -> list[OrderIntent]:
        out: list[OrderIntent] = []
        for sym, frame in ctx.history.items():
            if frame.empty or ctx.has_pending(sym):
                continue
            # TODO: decide from `frame` (bars up to and including now) and ctx.position(sym); append OrderIntent(...) to `out`.
            # Helpers: ctx.size(sym, stop=...), strategies.toolkit (TrailingStop, target_position_intent, cancel_pending_intent).
        return out
''',
        "closes": [100.0] * 30,
    },
    "mean-reversion": {
        "rules": "  - flat and the close is `entry_z` standard deviations BELOW its `lookback`-bar mean  -> BUY `qty`\n  - long and the z-score has recovered to -`exit_z` or above  -> SELL the position (long-only; NSE cash shorts are intraday only)",
        "validator_import": ", model_validator",
        "body": '''
class {cls}Params(BaseModel):
    lookback: int = Field(20, ge=5, le=500, description="Bars in the rolling mean / standard deviation")
    entry_z: float = Field(1.5, gt=0.5, le=6.0, description="Buy when the close is this many std-devs below the mean")
    exit_z: float = Field(0.0, ge=-1.0, le=3.0, description="Sell when z rises back above -exit_z (0 = back at the mean)")
    qty: int = Field(1, gt=0, le=100_000, description="Shares per entry (replace with ctx.size() to use the UI's sizing mode)")
''' + _PRODUCT + '''
    @model_validator(mode="after")
    def _exit_inside_entry(self) -> {cls}Params:
        if -self.exit_z <= -self.entry_z:
            raise ValueError("exit_z must be smaller than entry_z, or the strategy would exit the moment it enters")
        return self


class {cls}(Strategy):
    name = "{name}"
    version = "0.1.0"
    summary = "Long-only z-score mean reversion (TODO: state your hypothesis in the module docstring)"
    params_model = {cls}Params
    segments = ("NSE_EQ",)
    timeframes = ("5m", "15m", "daily")
    allows_overnight = True  # only when product=CNC

    def __init__(self, lookback: int = 20, entry_z: float = 1.5, exit_z: float = 0.0, qty: int = 1,
                 product: ProductType | str = ProductType.INTRADAY) -> None:
        p = {cls}Params(lookback=lookback, entry_z=entry_z, exit_z=exit_z, qty=qty, product=ProductType(product))
        self.lookback, self.entry_z, self.exit_z, self.qty, self.product = p.lookback, p.entry_z, p.exit_z, p.qty, p.product

    @property
    def warmup_bars(self) -> int:
        return self.lookback + 1

    def on_bar(self, ctx) -> list[OrderIntent]:
        out: list[OrderIntent] = []
        for sym, frame in ctx.history.items():
            if len(frame) < self.lookback + 1 or ctx.has_pending(sym):
                continue
            close = frame["close"].astype(float)
            window = close.iloc[-self.lookback:]
            sd = float(window.std(ddof=1))
            if sd <= 0:
                continue
            z = (float(close.iloc[-1]) - float(window.mean())) / sd
            held = ctx.position(sym).quantity
            if held == 0 and z <= -self.entry_z:
                out.append(self._intent(sym, Side.BUY, self.qty, f"z={{z:.2f}} below -{{self.entry_z:g}}"))
            elif held > 0 and z >= -self.exit_z:
                out.append(self._intent(sym, Side.SELL, held, f"z={{z:.2f}} back to the mean"))
        return out

    def _intent(self, sym: str, side: Side, qty: int, reason: str) -> OrderIntent:
        return OrderIntent(symbol=sym, side=side, quantity=qty, order_type=OrderType.MARKET,
                           product=self.product, tag=f"{{self.name}}:{{sym}}", reason=reason)
''',
        # flat noise, a sharp dip (entry), then a recovery (exit)
        "closes": [100.0 + (1.0 if i % 2 else 0.0) for i in range(25)] + [92.0, 91.0] + [96.0, 100.0, 101.0, 100.0, 101.0, 100.0],
    },
    "momentum": {
        "rules": "  - flat and the close breaks above the highest close of the previous `lookback` bars  -> BUY `qty`\n  - long and the close falls below the lowest close of the previous `exit_lookback` bars  -> SELL the position",
        "validator_import": "",
        "body": '''
class {cls}Params(BaseModel):
    lookback: int = Field(10, ge=3, le=500, description="Breakout window: buy above the highest close of the previous N bars")
    exit_lookback: int = Field(5, ge=2, le=500, description="Exit below the lowest close of the previous N bars")
    qty: int = Field(1, gt=0, le=100_000, description="Shares per entry (replace with ctx.size() to use the UI's sizing mode)")
''' + _PRODUCT + '''

class {cls}(Strategy):
    name = "{name}"
    version = "0.1.0"
    summary = "Long-only channel breakout (TODO: state your hypothesis in the module docstring)"
    params_model = {cls}Params
    segments = ("NSE_EQ",)
    timeframes = ("5m", "15m", "daily")
    allows_overnight = True  # only when product=CNC

    def __init__(self, lookback: int = 10, exit_lookback: int = 5, qty: int = 1, product: ProductType | str = ProductType.INTRADAY) -> None:
        p = {cls}Params(lookback=lookback, exit_lookback=exit_lookback, qty=qty, product=ProductType(product))
        self.lookback, self.exit_lookback, self.qty, self.product = p.lookback, p.exit_lookback, p.qty, p.product

    @property
    def warmup_bars(self) -> int:
        return max(self.lookback, self.exit_lookback) + 1

    def on_bar(self, ctx) -> list[OrderIntent]:
        out: list[OrderIntent] = []
        for sym, frame in ctx.history.items():
            if len(frame) < max(self.lookback, self.exit_lookback) + 1 or ctx.has_pending(sym):
                continue
            close = frame["close"].astype(float)
            last = float(close.iloc[-1])
            high = float(close.iloc[-self.lookback - 1:-1].max())
            low = float(close.iloc[-self.exit_lookback - 1:-1].min())
            held = ctx.position(sym).quantity
            if held == 0 and last > high:
                out.append(self._intent(sym, Side.BUY, self.qty, f"close {{last:g}} above {{self.lookback}}-bar high {{high:g}}"))
            elif held > 0 and last < low:
                out.append(self._intent(sym, Side.SELL, held, f"close {{last:g}} below {{self.exit_lookback}}-bar low {{low:g}}"))
        return out

    def _intent(self, sym: str, side: Side, qty: int, reason: str) -> OrderIntent:
        return OrderIntent(symbol=sym, side=side, quantity=qty, order_type=OrderType.MARKET,
                           product=self.product, tag=f"{{self.name}}:{{sym}}", reason=reason)
''',
        "closes": [100.0] * 12 + [101.0, 102.5, 104.0, 105.0, 106.5, 106.0, 104.0, 100.0, 98.0, 97.0, 97.5, 98.0],
    },
}

_TEST = '''"""Golden-fixture test for `{name}` (scaffolded). The fixture is a DRAFT until you verify it by hand."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies import registry
from algo_dashboard.types import Instrument, Segment

registry.discover()
FIXTURE = Path(__file__).parent / "fixtures" / "golden_{mod}_expected.json"
INST = {{"SYN": Instrument(security_id="1", symbol="SYN", segment=Segment.NSE_EQ, instrument_type="EQUITY")}}
ZERO = CostModel(**{{f: 0.0 for f in CostModel.__dataclass_fields__}})


def _bars(closes: list[float]) -> pd.DataFrame:
    opens = [closes[0]] + closes[:-1]
    df = pd.DataFrame(
        {{"open": opens, "high": [max(o, c) + 0.5 for o, c in zip(opens, closes, strict=True)],
          "low": [min(o, c) - 0.5 for o, c in zip(opens, closes, strict=True)], "close": closes, "volume": 1000.0}},
        index=pd.bdate_range("2025-01-01", periods=len(closes), tz="UTC"),
    )
    df.index.name = "timestamp"
    return df


def _actual(closes: list[float]) -> list[dict]:
    cls = registry.get("{name}")
    result = BacktestEngine(INST, cost_model=ZERO, starting_capital=1_000_000.0, allow_overnight=True).run(
        cls(**cls.params_model().model_dump()), {{"SYN": _bars(closes)}})
    return [{{"quantity": int(t.quantity), "entry_price": float(t.entry_price), "exit_price": float(t.exit_price), "net_pnl": float(t.net_pnl)}}
            for t in result.trades.itertuples()]


def test_golden_run():
    fx = json.loads(FIXTURE.read_text())
    actual = _actual(fx["closes"])
    if not fx.get("hand_verified"):
        pytest.skip(
            "golden fixture is a DRAFT. Check these trades by hand against the closes in "
            f"tests/fixtures/golden_{mod}_expected.json, then set expected_trades and hand_verified=true. Actual: {{actual}}"
        )
    assert actual == fx["expected_trades"]
'''


def render(name: str, kind: str) -> dict[str, str]:
    """Relative path -> file text for a new plugin. Raises AppError for a bad name/kind or a registered id."""
    _check(name, kind)
    mod, cls, tpl = module_name(name), _class_name(name), _TEMPLATES[kind]
    title = name.replace("-", " ").title()
    header = _HEADER.format(title=title, kind=kind, rules=tpl["rules"], validator_import=tpl["validator_import"])
    strategy = header + tpl["body"].format(cls=cls, name=name)
    base = f"src/algo_dashboard/strategies/{mod}"
    fixture = {
        "hand_verified": False,
        "note": ("DRAFT closes that should trigger an entry and an exit. Work out by hand what the strategy must do on this path, put the "
                 "trades in expected_trades (quantity, entry_price, exit_price, net_pnl; zero costs) and set hand_verified to true."),
        "closes": tpl["closes"],
        "expected_trades": None,
    }
    return {
        f"{base}/__init__.py": f'"""Registers the {name} plugin (discovered on app start)."""\n\nfrom ..registry import register\nfrom .strategy import {cls}\n\nregister("{name}", {cls})\n\n__all__ = ["{cls}"]\n',
        f"{base}/strategy.py": strategy,
        f"tests/test_plugin_{mod}.py": _TEST.format(name=name, mod=mod),
        f"tests/fixtures/golden_{mod}_expected.json": json.dumps(fixture, indent=2) + "\n",
    }


def write_files(name: str, kind: str, *, root: Path | None = None, dry_run: bool = False) -> list[str]:
    """Write the plugin under `root` (the repo). All-or-nothing: if any target exists nothing is written."""
    files = render(name, kind)
    base = Path(root) if root is not None else ROOT
    clash = [p for p in files if (base / p).exists()] + ([f"src/algo_dashboard/strategies/{module_name(name)}"] if (base / "src/algo_dashboard/strategies" / module_name(name)).exists() else [])
    if clash:
        raise _bad(f"already exists, refusing to overwrite: {', '.join(sorted(set(clash)))}", "CONFLICT", 409)
    if not dry_run:
        for rel, text in files.items():
            target = base / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
    return sorted(files)


def preview(name: str, kind: str) -> dict[str, Any]:
    """What the CLI would write — for the UI. The API never writes code to disk."""
    files = render(name, kind)
    return {"name": name, "kind": kind, "command": f"algod new-strategy {name} --kind {kind}", "files": [{"path": p, "content": t} for p, t in sorted(files.items())]}
