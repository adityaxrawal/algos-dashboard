"""Position sizing — one pure function shared by backtest, paper and live.

A run (or deployment) carries a `SizingConfig` chosen in the UI. Strategies ask the engine for a quantity with
`ctx.size(symbol, stop=...)` instead of hard-coding one; the platform keeps ownership of *how much*, the strategy
of *what and when*.

Modes (`value` meaning):
  fixed_qty       value = units (shares/contracts); floored to a lot multiple
  fixed_notional  value = ₹ per position
  pct_equity      value = % of current equity per position (0 < v <= 100)
  vol_target      value = annualised volatility contribution of the position as % of equity; needs the
                  instrument's daily-return volatility (`ctx` derives it from daily history)
  risk_per_trade  value = % of equity lost if `stop` is hit; needs a stop (long or short)

Always applied after the mode: `max_position_pct` cap on notional/equity, a free-cash/margin cap (1 % headroom for
entry costs), lot flooring. Money maths runs in Decimal (project rule); the result is an int >= 0. 0 means
"cannot size" — the strategy should skip the entry (and may `ctx.record_skip(...)`).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import ROUND_FLOOR, Decimal
from typing import Any

SIZING_MODES = ("fixed_qty", "fixed_notional", "pct_equity", "vol_target", "risk_per_trade")
TRADING_DAYS_PER_YEAR = 252
_CASH_HEADROOM = Decimal("0.99")


class SizingError(ValueError):
    """Raised for an invalid sizing configuration."""


@dataclass(frozen=True)
class SizingConfig:
    mode: str = "fixed_qty"
    value: float = 1.0
    max_position_pct: float = 100.0  # cap: position notional as % of equity
    vol_lookback: int = 20  # daily returns used by vol_target

    def __post_init__(self) -> None:
        if self.mode not in SIZING_MODES:
            raise SizingError(f"unknown sizing mode {self.mode!r}; allowed: {', '.join(SIZING_MODES)}")
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)) or self.value < 0:
            raise SizingError("sizing value must be a number >= 0")
        if self.mode != "fixed_qty" and self.value <= 0:
            raise SizingError(f"sizing value must be > 0 for mode {self.mode!r}")
        if self.mode in ("pct_equity", "risk_per_trade") and self.value > 100:
            raise SizingError(f"{self.mode} value is a percentage and must be <= 100")
        if not (0 < self.max_position_pct <= 100):
            raise SizingError("max_position_pct must be in (0, 100]")
        if int(self.vol_lookback) < 2 or int(self.vol_lookback) > 500:
            raise SizingError("vol_lookback must be between 2 and 500")

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> SizingConfig:
        if not raw:
            return cls()
        if not isinstance(raw, dict):
            raise SizingError("sizing must be an object")
        unknown = set(raw) - {"mode", "value", "max_position_pct", "vol_lookback"}
        if unknown:
            raise SizingError(f"unknown sizing field {min(unknown)!r}")
        try:
            return cls(
                mode=str(raw.get("mode", "fixed_qty")),
                value=float(raw.get("value", 1.0)),
                max_position_pct=float(raw.get("max_position_pct", 100.0)),
                vol_lookback=int(raw.get("vol_lookback", 20)),
            )
        except (TypeError, ValueError) as exc:
            if isinstance(exc, SizingError):
                raise
            raise SizingError(f"invalid sizing value: {exc}") from exc

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _d(x: float | str | Decimal) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(str(x))


def _floor_to_lot(qty: Decimal, lot: int) -> int:
    lot = max(int(lot or 1), 1)
    units = int(qty.to_integral_value(rounding=ROUND_FLOOR))
    return max(units // lot, 0) * lot


def compute_qty(
    cfg: SizingConfig,
    *,
    price: float,
    equity: float,
    cash: float,
    lot_size: int = 1,
    margin_rate: float = 1.0,
    stop: float | None = None,
    daily_vol: float | None = None,
) -> int:
    """Whole units to trade for one entry, lot-floored; 0 when it cannot be sized safely."""
    if price <= 0 or equity <= 0 or cash <= 0:
        return 0
    p, eq = _d(price), _d(equity)
    lot = max(int(lot_size or 1), 1)

    if cfg.mode == "fixed_qty":
        raw = _d(cfg.value)
    elif cfg.mode == "fixed_notional":
        raw = _d(cfg.value) / p
    elif cfg.mode == "pct_equity":
        raw = eq * _d(cfg.value) / Decimal(100) / p
    elif cfg.mode == "risk_per_trade":
        if stop is None:
            return 0
        distance = abs(p - _d(stop))
        if distance <= 0:
            return 0
        raw = eq * _d(cfg.value) / Decimal(100) / distance
    else:  # vol_target
        if daily_vol is None or daily_vol <= 0:
            return 0
        annual = _d(daily_vol) * _d(TRADING_DAYS_PER_YEAR).sqrt()
        raw = eq * _d(cfg.value) / Decimal(100) / annual / p

    # caps: max position share of equity, then free cash / margin (1 % headroom for entry costs)
    cap_pct = eq * _d(cfg.max_position_pct) / Decimal(100) / p
    margin = max(_d(margin_rate), Decimal("0.000000001"))
    cap_cash = _d(cash) * _CASH_HEADROOM / (p * margin)
    return _floor_to_lot(min(raw, cap_pct, cap_cash), lot)
