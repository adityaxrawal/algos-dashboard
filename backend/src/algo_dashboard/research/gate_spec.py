"""Machine-readable prereg spec (M27.5): each strategy prereg carries one fenced ```gate-spec JSON block that the §6.2 gate
runs from, so a run cannot drift from what was registered (no grid or window on the command line).

`parse_prereg(text)` -> validated `GateSpec`; errors name the field. `prereg_hash(text)` = sha256 of the canonical spec
JSON plus the prose around it (line endings and JSON layout do not change it; any change of meaning does).
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

_BLOCK = re.compile(r"^```gate-spec[ \t]*\n(.*?)^```[ \t]*$", re.MULTILINE | re.DOTALL)


class GateSpecError(ValueError):
    """The prereg has no usable gate-spec; the message names the field."""


class GateSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, frozen=True)

    strategy: str = Field(min_length=1)
    version: str = Field(min_length=1)
    sleeve: Literal["equity", "fno"]
    universe: str | None = None
    fno: dict[str, Any] | None = None
    signal_symbol: str | None = None
    timeframe: str = Field(min_length=1)
    from_: date = Field(alias="from")
    to: date
    holdout_start: date
    fixed_params: dict[str, Any] = Field(default_factory=dict)
    grid: dict[str, list[Any]]
    folds: int = Field(ge=2, le=20)
    train_ratio: float = Field(gt=0.0, lt=1.0)
    purge_bars: int = Field(ge=0)
    min_bets: int | None = Field(default=None, ge=1)
    min_trades: int | None = Field(default=None, ge=1)
    bet_days: int = Field(default=21, ge=1)
    capital_source: Literal["sleeve"]
    benchmark: str | None = None
    slippage_bps: float = Field(default=5.0, ge=0.0, le=100.0)
    # M28: an F&O spec over several underlyings runs each as its own gate (owner Q3); per underlying it may override
    # fixed_params and min_trades. `underlying` is set by `for_underlying`, never written in a prereg.
    per_underlying: dict[str, dict[str, Any]] | None = None
    underlying: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _default_signal(cls, raw: Any) -> Any:
        """A single-underlying F&O spec's signal is that underlying unless it names another index."""
        if isinstance(raw, dict) and raw.get("sleeve") == "fno" and not raw.get("signal_symbol"):
            uls = (raw.get("fno") or {}).get("underlyings") or []
            if len(uls) == 1 and isinstance(uls[0], dict) and uls[0].get("symbol"):
                raw = {**raw, "signal_symbol": str(uls[0]["symbol"]).strip().upper()}
        return raw

    @field_validator("grid")
    @classmethod
    def _grid(cls, v: dict[str, list[Any]]) -> dict[str, list[Any]]:
        if not v:
            raise ValueError("needs at least one parameter")
        empty = sorted(k for k, vals in v.items() if not vals)
        if empty:
            raise ValueError(f"{empty[0]!r} has no values")
        return v

    @field_validator("fno")
    @classmethod
    def _fno(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is None:
            return None
        from ..errors import AppError
        from ..services.backtest import normalise_fno

        try:
            return normalise_fno(v)
        except AppError as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="after")
    def _consistent(self) -> GateSpec:
        if self.underlying is not None:
            raise _field("underlying", "is chosen per run (algod strategy-test --underlying), not written in the prereg")
        if not self.from_ < self.to:
            raise _field("from", f"{self.from_} must be before to {self.to}")
        if not self.to < self.holdout_start:
            raise _field("holdout_start", f"research window ends {self.to}, reaching the locked hold-out from {self.holdout_start}")
        both = sorted(set(self.grid) & set(self.fixed_params))
        if both:
            raise _field("grid", f"{both[0]!r} is also in fixed_params")
        if self.sleeve == "equity":
            self._check_equity()
        else:
            self._check_fno()
        return self

    def _check_equity(self) -> None:
        if not self.universe:
            raise _field("universe", "an equity spec needs a point-in-time universe")
        if self.fno is not None:
            raise _field("fno", "an equity spec has no fno block")
        if self.min_bets is None:
            raise _field("min_bets", "an equity spec needs min_bets")
        if self.per_underlying:
            raise _field("per_underlying", "only an fno spec has underlyings")

    def _check_fno(self) -> None:
        if self.fno is None:
            raise _field("fno", "an fno spec needs an fno block")
        if self.universe is not None:
            raise _field("universe", "an fno spec trades its fno underlyings, not a stock universe")
        if self.min_trades is None:
            raise _field("min_trades", "an fno spec needs min_trades")
        uls = [u["symbol"] for u in self.fno.get("underlyings", [])]
        if len(uls) > 1 and self.signal_symbol:
            raise _field("signal_symbol", "with several underlyings each run's signal is its own underlying; leave it out")
        for u, over in (self.per_underlying or {}).items():
            self._check_override(u, over, uls)

    def _check_override(self, u: str, over: dict[str, Any], uls: list[str]) -> None:
        if u.upper() not in uls:
            raise _field("per_underlying", f"{u!r} is not one of the fno underlyings {', '.join(uls)}")
        extra = sorted(set(over) - {"fixed_params", "min_trades"})
        if extra:
            raise _field("per_underlying", f"{u}: only fixed_params and min_trades may differ, not {extra[0]!r}")
        clash = sorted(set(over.get("fixed_params") or {}) & set(self.grid))
        if clash:
            raise _field("per_underlying", f"{u}: {clash[0]!r} is a grid parameter")

    def underlyings(self) -> list[str]:
        return [u["symbol"] for u in (self.fno or {}).get("underlyings", [])]

    def for_underlying(self, underlying: str | None) -> GateSpec:
        """The spec of one gate run: one underlying, its signal, its overrides. A spec with a single underlying needs no
        choice; one with several refuses to run them together (owner Q3: separate gate runs)."""
        if self.sleeve != "fno":
            if underlying:
                raise GateSpecError("an equity spec has no underlyings to choose from")
            return self
        uls = self.underlyings()
        if underlying is None:
            if len(uls) == 1:
                return self
            raise GateSpecError(f"the spec covers {', '.join(uls)}: run one at a time with --underlying")
        u = underlying.upper()
        if u not in uls:
            raise GateSpecError(f"{u} is not in the spec's underlyings {', '.join(uls)}")
        over = {k.upper(): v for k, v in (self.per_underlying or {}).items()}.get(u, {})
        fno = {**self.fno, "underlyings": [x for x in self.fno["underlyings"] if x["symbol"] == u]}
        return self.model_copy(update={
            "fno": fno, "signal_symbol": self.signal_symbol or u, "underlying": u, "per_underlying": None,
            "fixed_params": {**self.fixed_params, **(over.get("fixed_params") or {})},
            "min_trades": over.get("min_trades", self.min_trades)})


class _FieldError(ValueError):
    def __init__(self, field: str, msg: str) -> None:
        super().__init__(f"{field}: {msg}")
        self.field = field


def _field(field: str, msg: str) -> _FieldError:
    return _FieldError(field, msg)


def _normalise(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _block(text: str) -> tuple[dict[str, Any], str]:
    text = _normalise(text)
    blocks = list(_BLOCK.finditer(text))
    if not blocks:
        raise GateSpecError("no ```gate-spec block in the prereg (see docs/research/prereg/README.md)")
    if len(blocks) > 1:
        raise GateSpecError(f"{len(blocks)} ```gate-spec blocks in the prereg; exactly one is allowed")
    m = blocks[0]
    try:
        raw = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        raise GateSpecError(f"gate-spec is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise GateSpecError("gate-spec must be a JSON object")
    prose = text[: m.start()] + text[m.end():]
    return raw, prose


def parse_prereg(text: str) -> GateSpec:
    raw, _ = _block(text)
    try:
        return GateSpec.model_validate(raw)
    except ValidationError as exc:
        err = exc.errors()[0]
        loc = ".".join(str(p) for p in err.get("loc", ()) if p != "__root__")
        msg = str(err.get("msg", "invalid")).removeprefix("Value error, ")
        ctx_err = (err.get("ctx") or {}).get("error")
        if isinstance(ctx_err, _FieldError):
            loc, msg = ctx_err.field, str(ctx_err).split(": ", 1)[1]
        raise GateSpecError(f"gate-spec {loc or 'spec'}: {msg}") from exc


def prereg_hash(text: str) -> str:
    raw, prose = _block(text)
    canon = json.dumps(raw, sort_keys=True, separators=(",", ":"))
    prose = "\n".join(line.rstrip() for line in prose.strip().split("\n"))
    return hashlib.sha256(f"{canon}\n{prose}".encode()).hexdigest()


def load_prereg(research_dir: Path | str, prereg_id: str) -> tuple[GateSpec, str]:
    path = Path(research_dir) / "prereg" / f"{prereg_id}.md"
    if not path.exists():
        raise GateSpecError(f"no pre-registration {path}: write and commit it first")
    text = path.read_text(encoding="utf-8")
    return parse_prereg(text), prereg_hash(text)
